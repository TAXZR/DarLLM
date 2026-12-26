from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import re
from typing import Any


_STEP_RESULT_REFERENCE = re.compile(
    r"^\$step:([^\.\[\]]+)\.result((?:\.[A-Za-z_][A-Za-z0-9_]*|\[\d+\])*)$"
)


class StepStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    BLOCKED = "blocked"
    SKIPPED = "skipped"


@dataclass(slots=True)
class PlanStep:
    id: str
    action: str
    target: str = ""
    arguments: dict[str, Any] = field(default_factory=dict)
    depends_on: list[str] = field(default_factory=list)
    status: StepStatus = StepStatus.PENDING
    attempts: int = 0
    result: Any = None
    error: str = ""
    retryable: bool = False
    error_type: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def can_run(self, completed: set[str]) -> bool:
        return self.status == StepStatus.PENDING and all(
            dependency in completed for dependency in self.depends_on
        )

    @staticmethod
    def parse_result_reference(value: str) -> tuple[str, list[str | int]] | None:
        """Parse a constrained $step:<id>.result selector without evaluating text."""
        if not value.startswith("$step:"):
            return None
        match = _STEP_RESULT_REFERENCE.fullmatch(value)
        if match is None:
            raise ValueError(f"Invalid step result reference: {value}")
        step_id, selector_text = match.groups()
        selectors: list[str | int] = []
        for token in re.findall(r"\.[A-Za-z_][A-Za-z0-9_]*|\[\d+\]", selector_text):
            selectors.append(int(token[1:-1]) if token.startswith("[") else token[1:])
        return step_id, selectors

    def resolved_arguments(self, results: dict[str, Any]) -> dict[str, Any]:
        def resolve(value: Any) -> Any:
            if isinstance(value, str):
                reference = self.parse_result_reference(value)
                if reference is not None:
                    step_id, selectors = reference
                    if step_id not in results:
                        raise ValueError(f"Result for step '{step_id}' is not available.")
                    selected = results[step_id]
                    for selector in selectors:
                        if isinstance(selector, int):
                            if not isinstance(selected, list) or selector >= len(selected):
                                raise ValueError(
                                    f"Result selector [{selector}] is unavailable for step '{step_id}'."
                                )
                            selected = selected[selector]
                        else:
                            if not isinstance(selected, dict) or selector not in selected:
                                raise ValueError(
                                    f"Result selector '.{selector}' is unavailable for step '{step_id}'."
                                )
                            selected = selected[selector]
                    return selected
            if isinstance(value, list):
                return [resolve(item) for item in value]
            if isinstance(value, dict):
                return {key: resolve(item) for key, item in value.items()}
            return value
        return {key: resolve(value) for key, value in self.arguments.items()}

    def detail(self) -> str:
        """Return the words that tell this step from another: its file, question or task."""
        for name in ("path", "query", "task", "expression", "text"):
            value = self.arguments.get(name)
            if isinstance(value, str) and value.strip() and not value.startswith("$step:"):
                shown = re.split(r"[\\/]", value.strip())[-1] if name == "path" else value.strip()
                return shown[:200]
        return ""

    def result_contract(self) -> dict[str, Any]:
        metadata = dict(self.metadata)
        metadata.setdefault("attempts", self.attempts)
        return {
            "status": self.status.value,
            "data": self.result,
            "error_type": self.error_type,
            "retryable": self.retryable,
            "metadata": metadata,
            "error": self.error,
        }


@dataclass(slots=True)
class AgentPlan:
    goal: str
    steps: list[PlanStep]
    metadata: dict[str, Any] = field(default_factory=dict)

    def next_ready(self, completed: set[str]) -> PlanStep | None:
        for step in self.steps:
            if step.can_run(completed):
                return step
        return None

    def finished(self) -> bool:
        return all(
            step.status in {StepStatus.SUCCEEDED, StepStatus.BLOCKED, StepStatus.SKIPPED}
            for step in self.steps
        )

    def has_failed(self) -> bool:
        return any(step.status in {StepStatus.FAILED, StepStatus.BLOCKED} for step in self.steps)

    def outline(self) -> list[dict[str, str]]:
        """Return what a user may follow: each step and how it stands, without its results."""
        return [
            {
                "id": step.id,
                "target": f"{step.action}:{step.target}" if step.action != "tool" else step.target,
                "detail": step.detail(),
                "status": step.status.value,
            }
            for step in self.steps
        ]

    def validate(self) -> None:
        known = {step.id for step in self.steps}
        if len(known) != len(self.steps):
            raise ValueError("Plan step ids must be unique.")
        graph = {step.id: set(step.depends_on) for step in self.steps}
        for step in self.steps:
            unknown = [item for item in step.depends_on if item not in known]
            if unknown:
                raise ValueError(f"Step '{step.id}' has unknown dependencies: {unknown}")
            if step.id in step.depends_on:
                raise ValueError(f"Step '{step.id}' cannot depend on itself.")
        visiting: set[str] = set()
        visited: set[str] = set()
        def visit(node: str) -> None:
            if node in visiting:
                raise ValueError("Plan contains a dependency cycle.")
            if node in visited:
                return
            visiting.add(node)
            for dependency in graph[node]:
                visit(dependency)
            visiting.remove(node)
            visited.add(node)
        for node in graph:
            visit(node)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "AgentPlan":
        if not isinstance(payload, dict):
            raise ValueError("Agent plan checkpoint must be an object.")
        raw_steps = payload.get("steps")
        if not isinstance(raw_steps, list) or not raw_steps:
            raise ValueError("Agent plan checkpoint has no steps.")
        steps: list[PlanStep] = []
        for item in raw_steps:
            if not isinstance(item, dict):
                raise ValueError("Invalid checkpoint step.")
            try:
                status = StepStatus(str(item.get("status") or StepStatus.PENDING.value))
                attempts = max(0, int(item.get("attempts", 0)))
            except (TypeError, ValueError) as exc:
                raise ValueError("Invalid checkpoint step state.") from exc
            steps.append(PlanStep(
                id=str(item.get("id") or ""),
                action=str(item.get("action") or ""),
                target=str(item.get("target") or ""),
                arguments=dict(item.get("arguments") or {}),
                depends_on=[str(x) for x in item.get("depends_on", [])],
                status=status,
                attempts=attempts,
                result=item.get("result"),
                error=str(item.get("error") or ""),
                retryable=bool(item.get("retryable", False)),
                error_type=str(item.get("error_type")) if item.get("error_type") else None,
                metadata=dict(item.get("metadata") or {}),
            ))
        plan = cls(str(payload.get("goal") or ""), steps, dict(payload.get("metadata") or {}))
        plan.validate()
        return plan

    def as_dict(self) -> dict[str, Any]:
        return {
            "goal": self.goal,
            "steps": [
                {
                    "id": step.id,
                    "action": step.action,
                    "target": step.target,
                    "arguments": step.arguments,
                    "depends_on": step.depends_on,
                    "status": step.status.value,
                    "attempts": step.attempts,
                    "result": step.result,
                    "error": step.error,
                    "error_type": step.error_type,
                    "retryable": step.retryable,
                    "metadata": dict(step.metadata),
                    "result_contract": step.result_contract(),
                }
                for step in self.steps
            ],
            "metadata": self.metadata,
        }
