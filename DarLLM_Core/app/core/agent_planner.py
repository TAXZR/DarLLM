from __future__ import annotations

import json
from typing import Any

from app.core.agent_plan import AgentPlan, PlanStep


class AgentPlanner:
    """Validates model-produced plans before deterministic execution."""

    def __init__(self, action_allowlist: set[str]) -> None:
        self._action_allowlist = {
            str(item).strip().lower()
            for item in action_allowlist
            if str(item).strip()
        }

    def from_json(self, payload: str | dict[str, Any], goal: str = "") -> AgentPlan:
        raw = json.loads(payload) if isinstance(payload, str) else payload
        if not isinstance(raw, dict):
            raise ValueError("Plan must be a JSON object.")
        steps_raw = raw.get("steps")
        if not isinstance(steps_raw, list) or not steps_raw:
            raise ValueError("Plan must contain a non-empty steps array.")
        steps: list[PlanStep] = []
        for item in steps_raw:
            if not isinstance(item, dict):
                raise ValueError("Each plan step must be an object.")
            step_id = str(item.get("id") or "").strip()
            action = str(item.get("action") or "").strip().lower()
            if not step_id:
                raise ValueError("Plan step ids must be non-empty.")
            if action not in self._action_allowlist:
                raise ValueError(f"Unsupported plan action: {action}")
            args = item.get("arguments", {})
            deps = item.get("depends_on", [])
            if not isinstance(args, dict) or not isinstance(deps, list):
                raise ValueError(f"Invalid arguments/dependencies for step '{step_id}'.")
            steps.append(
                PlanStep(
                    id=step_id,
                    action=action,
                    target=str(item.get("target") or ""),
                    arguments=dict(args),
                    depends_on=[str(x) for x in deps],
                )
            )
        plan = AgentPlan(
            goal or str(raw.get("goal") or ""),
            steps,
            dict(raw.get("metadata") or {}),
        )
        plan.validate()
        return plan

    @property
    def action_allowlist(self) -> set[str]:
        return set(self._action_allowlist)

