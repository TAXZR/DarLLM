import pytest

from app.core.agent_executor import AgentExecutor
from app.core.agent_plan import AgentPlan, PlanStep, StepStatus
from app.core.agent_service import AgentService


def test_plan_runs_in_dependency_order():
    seen = []
    plan = AgentPlan(
        "goal",
        [
            PlanStep("read", "read", target="first", arguments={"value": 2}),
            PlanStep("summarize", "sum", target="second", depends_on=["read"], arguments={"value": 3}),
        ],
    )

    def read(target, value):
        seen.append(target)
        return value

    def add(target, value):
        seen.append(target)
        return value

    result = AgentExecutor({"read": read, "sum": add}).execute(plan)
    assert [s.status for s in result.steps] == [StepStatus.SUCCEEDED, StepStatus.SUCCEEDED]
    assert seen == ["first", "second"]


def test_plan_retries_failed_step_then_succeeds():
    calls = []
    plan = AgentPlan("goal", [PlanStep("one", "flaky")])

    def flaky(target):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("temporary")
        return "ok"

    result = AgentExecutor({"flaky": flaky}, max_attempts=2).execute(plan)
    assert result.steps[0].status == StepStatus.SUCCEEDED
    assert result.steps[0].attempts == 2


def test_failed_dependency_blocks_following_steps():
    plan = AgentPlan(
        "goal",
        [
            PlanStep("one", "fail"),
            PlanStep("two", "never", depends_on=["one"]),
        ],
    )

    def fail(target):
        raise ValueError("bad")

    result = AgentExecutor({"fail": fail}, max_attempts=1).execute(plan)
    assert result.steps[0].status == StepStatus.FAILED
    assert result.steps[0].error_type == "ValueError"
    assert result.steps[1].status == StepStatus.BLOCKED
    assert result.steps[1].error_type == "dependency_blocked"


def test_unknown_action_fails_without_execution():
    plan = AgentPlan("goal", [PlanStep("one", "missing")])
    result = AgentExecutor({}).execute(plan)
    assert result.steps[0].status == StepStatus.FAILED
    assert "Unknown plan action" in result.steps[0].error


def test_independent_steps_continue_after_failure_and_transitive_dependents_skip():
    calls = []
    plan = AgentPlan(
        "goal",
        [
            PlanStep("A", "fail"),
            PlanStep("B", "ok"),
            PlanStep("C", "ok", depends_on=["A"]),
            PlanStep("D", "ok", depends_on=["C"]),
        ],
    )

    def fail(target):
        raise ValueError("boom")

    def ok(target):
        calls.append(target)
        return "ok"

    plan.steps[1].target = "B"
    result = AgentExecutor({"fail": fail, "ok": ok}, max_attempts=1).execute(plan)
    states = {step.id: step.status for step in result.steps}
    assert states == {"A": StepStatus.FAILED, "B": StepStatus.SUCCEEDED, "C": StepStatus.BLOCKED, "D": StepStatus.BLOCKED}
    assert calls == ["B"]
    assert not result.finished()
    assert result.has_failed()


def test_non_retryable_exception_fails_without_retry():
    calls = []
    plan = AgentPlan("goal", [PlanStep("one", "bad")])

    def bad(target):
        calls.append(1)
        raise ValueError("permanent")

    result = AgentExecutor({"bad": bad}, max_attempts=3).execute(plan)
    step = result.steps[0]
    assert step.status == StepStatus.FAILED
    assert step.attempts == 1
    assert step.retryable is False
    assert len(calls) == 1


def test_retryable_exception_retries_then_fails():
    calls = []
    plan = AgentPlan("goal", [PlanStep("one", "flaky")])

    def flaky(target):
        calls.append(1)
        raise TimeoutError("temporary")

    result = AgentExecutor({"flaky": flaky}, max_attempts=3).execute(plan)
    step = result.steps[0]
    assert step.status == StepStatus.FAILED
    assert step.attempts == 3
    assert step.retryable is False
    assert len(calls) == 3


def test_step_result_is_passed_to_dependent_step():
    plan = AgentPlan(
        "goal",
        [
            PlanStep("first", "produce", target="x"),
            PlanStep("second", "consume", depends_on=["first"], arguments={"value": "$step:first.result"}),
        ],
    )

    def produce(target):
        return {"answer": 42}

    seen = []
    def consume(target, value):
        seen.append(value)
        return "done"

    result = AgentExecutor({"produce": produce, "consume": consume}).execute(plan)
    assert result.steps[1].status == StepStatus.SUCCEEDED
    assert seen == [{"answer": 42}]


def test_nested_step_result_references_are_resolved():
    plan = AgentPlan(
        "goal",
        [
            PlanStep("first", "produce"),
            PlanStep("second", "consume", depends_on=["first"], arguments={"payload": {"items": ["$step:first.result"]}}),
        ],
    )

    def produce(target):
        return 7

    def consume(target, payload):
        assert payload == {"items": [7]}
        return "ok"

    result = AgentExecutor({"produce": produce, "consume": consume}).execute(plan)
    assert result.steps[1].status == StepStatus.SUCCEEDED



def test_step_result_selectors_pass_only_the_requested_value():
    plan = AgentPlan(
        "extract a found file path",
        [
            PlanStep("search", "search"),
            PlanStep(
                "extract",
                "extract",
                depends_on=["search"],
                arguments={"path": "$step:search.result[0].path"},
            ),
        ],
    )
    paths = []

    def search(target):
        return [{"path": "workspace/report.pdf", "name": "report.pdf"}]

    def extract(target, path):
        paths.append(path)
        return {"text": "extracted"}

    result = AgentExecutor({"search": search, "extract": extract}).execute(plan)
    assert result.steps[1].status == StepStatus.SUCCEEDED
    assert paths == ["workspace/report.pdf"]


def test_invalid_step_result_selector_is_rejected_before_execution():
    with pytest.raises(ValueError, match="Invalid step result reference"):
        AgentService().prepare_plan({
            "steps": [
                {"id": "search", "action": "tool", "target": "file:search"},
                {
                    "id": "extract",
                    "action": "tool",
                    "target": "pdf:extract",
                    "depends_on": ["search"],
                    "arguments": {"path": "$step:search.result[-1].path"},
                },
            ]
        })



def test_step_timeout_is_enforced():
    import time

    plan = AgentPlan("timeout", [PlanStep("one", "slow")])

    def slow(target):
        time.sleep(0.2)
        return "late"

    result = AgentExecutor({"slow": slow}, max_attempts=1, max_step_seconds=0.05).execute(plan)
    step = result.steps[0]
    assert step.status == StepStatus.FAILED
    assert step.error_type == "TimeoutError"
    assert "exceeded 0.1s" in step.error
    assert "timeout" in step.error.lower()
