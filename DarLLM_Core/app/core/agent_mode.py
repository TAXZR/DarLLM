from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from app.core.agent_bridge import BrainAgentBoundary
from app.core.agent_plan import AgentPlan
from app.core.models import AIRequest, ExecutionResult


@dataclass(slots=True)
class AgentRun:
    """Result of an Agent handoff, kept separate from model generation."""

    execution: ExecutionResult
    plan: Any


class BrainAgentMode:
    """Small coordinator for Agent handoff without owning model selection."""

    def __init__(self, boundary: BrainAgentBoundary) -> None:
        self.boundary = boundary

    def prepare(
        self,
        payload: str | dict[str, Any],
        goal: str = "",
        on_change: Callable[[AgentPlan], None] | None = None,
        conversation_id: str | None = None,
    ) -> AgentRun:
        plan = self.boundary.prepare(payload, goal=goal)
        # What the steps brought is stored, and goes with the conversation.
        plan.metadata["conversation_id"] = conversation_id
        executed = self.boundary.execute(plan, on_change)
        return AgentRun(self.boundary.summarize(executed), executed)

    def execute_plan(self, plan) -> AgentRun:
        executed = self.boundary.execute(plan)
        return AgentRun(self.boundary.summarize(executed), executed)

    @staticmethod
    def is_agent_plan(payload: Any) -> bool:
        return isinstance(payload, dict) and isinstance(payload.get("steps"), list)

    @staticmethod
    def result_context(request: AIRequest, run: AgentRun) -> dict[str, Any]:
        return {
            "user_message": request.message,
            "agent_status": run.execution.status,
            "agent_result": run.execution.data,
            "agent_summary": run.execution.text,
        }
