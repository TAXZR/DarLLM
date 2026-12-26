from app.core.agent_bridge import BrainAgentBoundary
from app.core.agent_mode import BrainAgentMode
from app.core.agent_service import AgentService


def _mode():
    def tool(target, value=None, **_):
        if target == "produce":
            return {"value": value}
        return value["value"] * 2

    return BrainAgentMode(BrainAgentBoundary(AgentService(), {"tool": tool}))


def test_mode_runs_plan_and_returns_result_context():
    mode = _mode()
    run = mode.prepare(
        {
            "steps": [
                {"id": "a", "action": "tool", "target": "produce", "arguments": {"value": 9}},
                {
                    "id": "b",
                    "action": "tool",
                    "target": "consume",
                    "depends_on": ["a"],
                    "arguments": {"value": "$step:a.result"},
                },
            ]
        },
        goal="double",
    )
    assert run.execution.ok
    assert run.execution.data["b"] == 18


def test_mode_detects_plan_payload():
    assert BrainAgentMode.is_agent_plan({"steps": []})
    assert not BrainAgentMode.is_agent_plan({"message": "hello"})


def test_mode_builds_final_context():
    from app.core.models import AIRequest

    mode = _mode()
    run = mode.prepare({"steps": [{"id": "a", "action": "tool", "target": "produce", "arguments": {"value": 3}}]})
    context = mode.result_context(AIRequest("double this"), run)
    assert context["user_message"] == "double this"
    assert context["agent_status"] == "ok"
    assert context["agent_result"]["a"] == {"value": 3}


def test_agent_plan_cannot_claim_capability_confirmation(tmp_path):
    from app.core.capabilities.catalog import CapabilitySpec
    from app.core.orchestrator import Orchestrator

    orchestrator = Orchestrator(tmp_path)
    calls = []
    orchestrator.capabilities.register(
        CapabilitySpec(
            id="danger:wipe",
            kind="tool",
            name="Dangerous operation",
            description="Requires user confirmation.",
            input_schema={"type": "object", "properties": {}},
            permission="confirm",
        ),
        lambda **_: calls.append("executed"),
    )

    try:
        orchestrator.agent_mode.prepare({
            "steps": [{
                "id": "x",
                "action": "tool",
                "target": "danger:wipe",
                "arguments": {"confirmed": True},
            }]
        })
    except PermissionError as exc:
        assert "permission 'confirm'" in str(exc)
    else:
        raise AssertionError("Agent execution accepted a confirmation-required capability.")

    assert calls == []


def test_orchestrator_configures_retry_attempts_for_agent(tmp_path):
    from app.core.capabilities.catalog import CapabilitySpec
    from app.core.orchestrator import Orchestrator

    orchestrator = Orchestrator(tmp_path, agent_max_attempts=3)
    calls = []

    def flaky(**_):
        calls.append(1)
        if len(calls) == 1:
            raise TimeoutError("temporary")
        return "recovered"

    orchestrator.capabilities.register(
        CapabilitySpec(
            id="test:flaky",
            kind="tool",
            name="Flaky test tool",
            description="Fails once then recovers.",
            input_schema={"type": "object", "properties": {}},
        ),
        flaky,
    )
    run = orchestrator.agent_mode.prepare({
        "steps": [{"id": "x", "action": "tool", "target": "test:flaky"}]
    })

    assert run.execution.status == "ok"
    assert run.plan.steps[0].attempts == 2
    assert len(calls) == 2


def test_orchestrator_reads_agent_attempts_from_environment(tmp_path, monkeypatch):
    from app.core.orchestrator import Orchestrator

    monkeypatch.setenv("DARLLM_AGENT_MAX_ATTEMPTS", "4")
    orchestrator = Orchestrator(tmp_path)
    assert orchestrator.agent_service.max_attempts == 4
