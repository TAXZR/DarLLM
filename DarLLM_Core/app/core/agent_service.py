from __future__ import annotations

from collections.abc import Callable
from typing import Any
import threading

from app.core.agent_executor import AgentExecutor
from app.core.agent_plan import AgentPlan, PlanStep
from app.core.agent_planner import AgentPlanner
from app.core.task_checkpoint import TaskCheckpointStore


class AgentService:
    """Application-owned planning and deterministic execution boundary."""

    def __init__(
        self,
        planner: AgentPlanner | None = None,
        *,
        max_steps: int = 12,
        max_attempts: int = 2,
        max_step_seconds: float = 60.0,
        max_iterations: int | None = None,
    ) -> None:
        self.planner = planner or AgentPlanner({"skill", "specialist", "tool"})
        self.max_steps = max(1, int(max_steps))
        self.max_attempts = max(1, int(max_attempts))
        self.max_step_seconds = max(0.1, float(max_step_seconds))
        self.max_iterations = max_iterations  # None: as many as the plan may have steps.
        self.checkpoints: TaskCheckpointStore | None = None
        self._execution_lock = threading.Lock()
        self._shutdown_requested = threading.Event()

    def configure_checkpoints(self, data_dir):
        self.checkpoints = TaskCheckpointStore(data_dir)
        return self.checkpoints

    def save_checkpoint(self, plan: AgentPlan) -> str:
        if self.checkpoints is None:
            raise RuntimeError("Agent checkpoints are not configured.")
        payload = plan.as_dict()
        payload.setdefault("metadata", {})
        task_id = str(payload["metadata"].get("task_id") or "") or None
        payload["metadata"]["task_id"] = task_id
        task_id = self.checkpoints.save(payload)
        plan.metadata["task_id"] = task_id
        return task_id

    def resume(self, task_id: str) -> AgentPlan | None:
        if self.checkpoints is None:
            raise RuntimeError("Agent checkpoints are not configured.")
        payload = self.checkpoints.load(task_id)
        if not payload:
            return None
        if (payload.get("metadata") or {}).get("results_shortened"):
            raise ValueError("This checkpoint keeps only shortened results, so it cannot be resumed.")
        plan = AgentPlan.from_dict(payload)
        if len(plan.steps) > self.max_steps:
            raise ValueError(f"Checkpoint exceeds maximum step count ({self.max_steps}).")
        self.validate_references(plan)
        return plan

    def parse_plan(self, payload: str | dict[str, Any], goal: str = "") -> AgentPlan:
        plan = self.planner.from_json(payload, goal=goal)
        if len(plan.steps) > self.max_steps:
            raise ValueError(f"Plan exceeds maximum step count ({self.max_steps}).")
        return plan

    @staticmethod
    def referenced_steps(plan: AgentPlan) -> set[str]:
        references: set[str] = set()
        for step in plan.steps:
            AgentService._collect_references(step.arguments, references)
        return references

    @staticmethod
    def _collect_references(value: Any, output: set[str]) -> None:
        if isinstance(value, str):
            reference = PlanStep.parse_result_reference(value)
            if reference is not None:
                output.add(reference[0])
            return
        if isinstance(value, dict):
            for item in value.values():
                AgentService._collect_references(item, output)
        elif isinstance(value, list):
            for item in value:
                AgentService._collect_references(item, output)

    def validate_references(self, plan: AgentPlan) -> AgentPlan:
        steps_by_id = {step.id: step for step in plan.steps}
        for step in plan.steps:
            references: set[str] = set()
            self._collect_references(step.arguments, references)
            for ref in references:
                if ref not in steps_by_id:
                    raise ValueError(f"Unknown step result reference: {ref}")
                if ref == step.id:
                    raise ValueError(f"Step '{step.id}' cannot reference its own result.")
                if ref not in step.depends_on:
                    raise ValueError(
                        f"Step '{step.id}' references result from '{ref}' but does not declare it in depends_on."
                    )
        return plan

    def prepare_plan(self, payload: str | dict[str, Any], goal: str = "") -> AgentPlan:
        return self.validate_references(self.parse_plan(payload, goal=goal))

    def execute(
        self,
        plan: AgentPlan,
        handlers: dict[str, Callable[..., Any]],
        on_change: Callable[[AgentPlan], None] | None = None,
    ) -> AgentPlan:
        if self._shutdown_requested.is_set():
            raise RuntimeError("Agent service is shut down.")
        if not self._execution_lock.acquire(blocking=False):
            raise RuntimeError("Agent service is already executing; outcome is not yet settled.")
        try:
            if self._shutdown_requested.is_set():
                raise RuntimeError("Agent service is shut down.")
            callback = self.save_checkpoint if self.checkpoints is not None else None
            executor = AgentExecutor(
                handlers,
                max_attempts=self.max_attempts,
                max_step_seconds=self.max_step_seconds,
                max_steps=self.max_steps,
                max_iterations=self.max_iterations,
                checkpoint=callback,
                on_change=on_change,
            )
            return executor.execute(plan)
        finally:
            self._execution_lock.release()

    def shutdown(self) -> None:
        """Reject new work and wait for owned handlers; no forced thread kill."""
        self._shutdown_requested.set()
        with self._execution_lock:
            pass
