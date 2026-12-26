from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from dataclasses import dataclass
import logging
from typing import Any, Callable

logger = logging.getLogger(__name__)


class AgentStuckError(RuntimeError):
    """Raised when an agent plan exceeds its bounded execution budget."""


class AgentReplayUnsafeError(RuntimeError):
    """Preserve the no-replay decision when checkpoint persistence fails."""

    no_automatic_replay = True


from app.core.agent_plan import AgentPlan, PlanStep, StepStatus
from app.core.models import ExecutionResult


@dataclass(slots=True)
class StepExecution:
    status: str
    result: Any = None
    error: str = ""
    retryable: bool = False
    error_type: str | None = None
    metadata: dict[str, Any] | None = None


class AgentExecutor:
    """Deterministic plan executor; it never chooses a model or permission."""

    def __init__(
        self,
        handlers: dict[str, Callable[..., Any]],
        max_attempts: int = 2,
        max_step_seconds: float = 60.0,
        max_steps: int = 12,
        max_iterations: int | None = None,
        checkpoint: Callable[[AgentPlan], None] | None = None,
        on_change: Callable[[AgentPlan], None] | None = None,
    ) -> None:
        self.handlers = dict(handlers)
        self.max_attempts = max(1, int(max_attempts))
        self.max_step_seconds = max(0.1, float(max_step_seconds))
        self.max_steps = max(1, int(max_steps))
        self.max_iterations = max(1, int(max_iterations if max_iterations is not None else max_steps))
        self.checkpoint = checkpoint
        # Told of every change in a step. It may raise to end the plan between two steps.
        self.on_change = on_change

    def execute(self, plan: AgentPlan) -> AgentPlan:
        results: dict[str, Any] = {
            step.id: step.result for step in plan.steps
            if step.status == StepStatus.SUCCEEDED
        }
        completed: set[str] = {
            step.id for step in plan.steps
            if step.status in {StepStatus.SUCCEEDED, StepStatus.BLOCKED, StepStatus.SKIPPED}
        }
        iterations = 0
        self._checkpoint(plan)
        while not plan.finished():
            self._changed(plan)
            iterations += 1
            if iterations > self.max_iterations:
                logger.error("Agent plan exceeded max iterations=%s for goal=%r", self.max_iterations, plan.goal)
                self._mark_blocked(plan)
                self._checkpoint(plan)
                raise AgentStuckError(
                    f"Agent plan exceeded the maximum of {self.max_iterations} iterations."
                )
            step = plan.next_ready(completed)
            if step is None:
                self._mark_blocked(plan)
                self._checkpoint(plan)
                break
            execution = self._execute_step(plan, step, results)
            if execution.status == "succeeded":
                completed.add(step.id)
                results[step.id] = step.result
                self._checkpoint(plan)
                continue
            if step.metadata.get("deadline_exceeded"):
                self._mark_blocked(plan)
                self._checkpoint(plan)
                break
            self._propagate_failure(plan, step.id)
            self._checkpoint(plan)
            continue
        self._changed(plan)
        return plan

    def _changed(self, plan: AgentPlan) -> None:
        if self.on_change is not None:
            self.on_change(plan)

    def _checkpoint(self, plan: AgentPlan) -> None:
        if self.checkpoint is None:
            return
        try:
            self.checkpoint(plan)
        except Exception as exc:
            logger.exception("Agent checkpoint failed for goal=%r: %s", plan.goal, exc)
            if any(step.metadata.get("deadline_exceeded") for step in plan.steps):
                raise AgentReplayUnsafeError(
                    "Agent checkpoint persistence failed after deadline; automatic replay is disabled."
                ) from exc
            raise RuntimeError("Agent checkpoint persistence failed; execution stopped safely.") from exc

    def _execute_step(self, plan: AgentPlan, step: PlanStep, results: dict[str, Any]) -> StepExecution:
        handler = self.handlers.get(step.action)
        if handler is None:
            step.status = StepStatus.FAILED
            step.error = f"Unknown plan action: {step.action}"
            step.error_type = "unknown_action"
            step.retryable = False
            return StepExecution("failed", error=step.error, error_type=step.error_type)
        last_error = ""
        for _ in range(self.max_attempts):
            step.attempts += 1
            step.status = StepStatus.RUNNING
            step.result = None
            step.metadata = {}
            self._changed(plan)
            try:
                resolved = step.resolved_arguments(results)
                def invoke_handler():
                    # Return handler exceptions as data so TimeoutError from the
                    # Future wait has unambiguous provenance.
                    try:
                        return handler(step.target, **resolved), None
                    except Exception as exc:
                        return None, exc
                pool = ThreadPoolExecutor(max_workers=1)
                deadline_exceeded = False
                try:
                    future = pool.submit(invoke_handler)
                    try:
                        outcome, handler_error = future.result(timeout=self.max_step_seconds)
                    except FutureTimeoutError:
                        deadline_exceeded = True
                        step.metadata = {"deadline_exceeded": True, "handler_stopped": False}
                        logger.error("Agent deadline exceeded; draining uncancellable handler: %s", step.id)
                        future.cancel()
                finally:
                    # A thread cannot be killed safely. Never detach it or claim
                    # termination before join; this can wait indefinitely.
                    pool.shutdown(wait=True, cancel_futures=True)
                if deadline_exceeded:
                    step.status = StepStatus.FAILED
                    step.error = (
                        f"TimeoutError: Step '{step.id}' exceeded {self.max_step_seconds:.1f}s timeout; "
                        "handler has now stopped. Effects may have occurred; automatic replay is disabled."
                    )
                    step.error_type = "TimeoutError"
                    step.retryable = False
                    step.metadata["handler_stopped"] = True
                    return StepExecution("failed", error=step.error, error_type=step.error_type, metadata=step.metadata)
                if handler_error is not None:
                    raise handler_error
                if isinstance(outcome, ExecutionResult):
                    step.metadata = dict(outcome.metadata)
                    if outcome.status != "ok":
                        last_error = outcome.text or f"Handler returned status '{outcome.status}'."
                        step.result = outcome.data
                        step.error = last_error
                        step.error_type = outcome.error_type or outcome.status
                        step.retryable = outcome.retryable and step.attempts < self.max_attempts
                        if step.retryable:
                            continue
                        step.status = StepStatus.FAILED
                        return StepExecution(
                            "failed", error=last_error, retryable=False,
                            error_type=step.error_type, metadata=step.metadata,
                        )
                    step.result = outcome.data if outcome.data is not None else outcome.text
                else:
                    step.result = outcome
                step.status = StepStatus.SUCCEEDED
                step.error = ""
                step.error_type = None
                step.retryable = False
                return StepExecution(
                    "succeeded", result=step.result, metadata=step.metadata
                )
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                step.error = last_error
                step.error_type = type(exc).__name__
                step.retryable = self._is_retryable_exception(exc) and step.attempts < self.max_attempts
                if not step.retryable:
                    step.status = StepStatus.FAILED
                    return StepExecution(
                        "failed", error=last_error, retryable=False,
                        error_type=step.error_type, metadata=step.metadata,
                    )
        step.status = StepStatus.FAILED
        return StepExecution(
            "failed", error=last_error, retryable=False,
            error_type=step.error_type, metadata=step.metadata,
        )

    @staticmethod
    def _is_retryable_exception(exc: Exception) -> bool:
        return isinstance(exc, (RuntimeError, TimeoutError, ConnectionError))

    @staticmethod
    def _propagate_failure(plan: AgentPlan, failed_id: str) -> None:
        queue = [failed_id]
        seen = {failed_id}
        while queue:
            dependency_id = queue.pop(0)
            for pending in plan.steps:
                if pending.status != StepStatus.PENDING or dependency_id not in pending.depends_on:
                    continue
                pending.status = StepStatus.BLOCKED
                pending.error = f"Dependency '{dependency_id}' failed or was blocked."
                pending.error_type = "dependency_blocked"
                pending.retryable = False
                if pending.id not in seen:
                    seen.add(pending.id)
                    queue.append(pending.id)

    @staticmethod
    def _mark_blocked(plan: AgentPlan) -> None:
        for step in plan.steps:
            if step.status == StepStatus.PENDING:
                step.status = StepStatus.BLOCKED
                step.error = "Step is blocked by an unresolved dependency."
                step.error_type = "dependency_blocked"
                step.retryable = False
