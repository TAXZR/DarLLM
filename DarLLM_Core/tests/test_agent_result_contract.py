from app.core.agent_bridge import BrainAgentBoundary
from app.core.agent_plan import AgentPlan, PlanStep, StepStatus
from app.core.agent_executor import AgentExecutor
from app.core.agent_service import AgentService
from app.core.models import ExecutionResult


def test_executor_retries_structured_temporary_result_and_preserves_contract():
    calls = []

    def handler(target):
        calls.append(target)
        if len(calls) == 1:
            return ExecutionResult(
                status="temporary_error",
                text="Provider timed out.",
                error_type="timeout",
                retryable=True,
                metadata={"provider": "fixture"},
            )
        return ExecutionResult(
            status="ok",
            data={"answer": 42},
            metadata={"provider": "fixture"},
        )

    plan = AgentPlan("produce an answer", [PlanStep("answer", "tool")])
    result = AgentExecutor({"tool": handler}, max_attempts=2).execute(plan)
    step = result.steps[0]
    contract = step.result_contract()

    assert calls == ["", ""]
    assert step.status == StepStatus.SUCCEEDED
    assert step.attempts == 2
    assert contract == {
        "status": "succeeded",
        "data": {"answer": 42},
        "error_type": None,
        "retryable": False,
        "metadata": {"provider": "fixture", "attempts": 2},
        "error": "",
    }


def test_summary_reports_partial_success_failure_and_blocked_step():
    plan = AgentPlan(
        "mixed outcomes",
        [
            PlanStep("good", "ok"),
            PlanStep("bad", "fail"),
            PlanStep("downstream", "never", depends_on=["bad"]),
        ],
    )
    executor = AgentExecutor({
        "ok": lambda target: {"value": 8},
        "fail": lambda target: (_ for _ in ()).throw(ValueError("invalid input")),
    }, max_attempts=1)
    executed = executor.execute(plan)
    boundary = BrainAgentBoundary(AgentService(), {})
    result = boundary.summarize(executed)

    assert result.status == "error"
    assert result.data == {"good": {"value": 8}}
    assert result.metadata["steps"]["good"]["status"] == "succeeded"
    assert result.metadata["steps"]["bad"]["error_type"] == "ValueError"
    assert result.metadata["steps"]["downstream"]["status"] == "blocked"
    assert result.metadata["steps"]["downstream"]["data"] is None
