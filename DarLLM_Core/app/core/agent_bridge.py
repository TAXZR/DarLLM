from __future__ import annotations

from typing import Any, Callable

from app.core.agent_service import AgentService
from app.core.models import AIRequest, ExecutionResult
from app.core.agent_plan import AgentPlan


class BrainAgentBoundary:
    """Application boundary between MainAI and deterministic Agent execution."""

    def __init__(
        self,
        service: AgentService,
        handlers: dict[str, Callable[..., Any]],
        *,
        validate_plan: Callable[[AgentPlan], None] | None = None,
        max_result_chars: int = 50_000,
    ) -> None:
        self.service = service
        self.handlers = dict(handlers)
        self.validate_plan = validate_plan
        self.max_result_chars = max(1_000, int(max_result_chars))

    def prepare(self, payload: str | dict[str, Any], goal: str = "") -> AgentPlan:
        return self.service.prepare_plan(payload, goal=goal)

    def execute(self, plan: AgentPlan, on_change: Callable[[AgentPlan], None] | None = None) -> AgentPlan:
        if self.validate_plan is not None:
            self.validate_plan(plan)
        return self.service.execute(plan, self.handlers, on_change)

    def summarize(self, plan: AgentPlan) -> ExecutionResult:
        incomplete = [
            step for step in plan.steps
            if step.status.value != "succeeded"
        ]
        step_results = {step.id: step.result_contract() for step in plan.steps}
        results = {
            step.id: step.result for step in plan.steps
            if step.status.value == "succeeded"
        }
        metadata = {"goal": plan.goal, "steps": step_results}
        if any(step.metadata.get("deadline_exceeded") for step in plan.steps):
            metadata["no_automatic_replay"] = True
        if incomplete:
            text = "Agent execution incomplete: " + "; ".join(
                f"{step.id} ({step.status.value}): {step.error}" for step in incomplete
            )
            return ExecutionResult(
                status="error",
                text=text[: self.max_result_chars],
                data=results,
                error_type="agent_execution",
                metadata=metadata,
            )
        return ExecutionResult(
            status="ok",
            text="Agent plan completed.",
            data=results,
            metadata=metadata,
        )

    @staticmethod
    def request_context(request: AIRequest) -> dict[str, Any]:
        return {
            "message": request.message,
            "attachments": list(request.attachments),
            "metadata": dict(request.metadata),
        }
