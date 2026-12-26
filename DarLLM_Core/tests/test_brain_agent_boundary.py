from app.core.agent_bridge import BrainAgentBoundary
from app.core.agent_service import AgentService
from app.core.models import AIRequest


def test_boundary_prepares_and_executes_valid_plan():
    def tool(target, value=None, **_):
        if target == "produce":
            return {"value": value}
        return value["value"] * 2

    boundary = BrainAgentBoundary(AgentService(), {"tool": tool})
    plan = boundary.prepare(
        {
            "steps": [
                {"id": "a", "action": "tool", "target": "produce", "arguments": {"value": 7}},
                {
                    "id": "b",
                    "action": "tool",
                    "target": "consume",
                    "depends_on": ["a"],
                    "arguments": {"value": "$step:a.result"},
                },
            ]
        },
        goal="calculate",
    )
    result = boundary.execute(plan)
    assert result.steps[0].result == {"value": 7}
    assert result.steps[1].result == 14
    summary = boundary.summarize(result)
    assert summary.ok
    assert summary.data == {"a": {"value": 7}, "b": 14}


def test_boundary_rejects_invalid_reference_before_execution():
    boundary = BrainAgentBoundary(AgentService(), {})
    try:
        boundary.prepare(
            {
                "steps": [
                    {
                        "id": "b",
                        "action": "tool",
                        "arguments": {"value": "$step:a.result"},
                    },
                    {"id": "a", "action": "tool"},
                ]
            }
        )
    except ValueError as exc:
        assert "does not declare it in depends_on" in str(exc)
    else:
        raise AssertionError("expected invalid dependency/reference rejection")


def test_boundary_preserves_request_context():
    request = AIRequest("hello", attachments=["image.png"], metadata={"main_ai": True})
    context = BrainAgentBoundary.request_context(request)
    assert context == {
        "message": "hello",
        "attachments": ["image.png"],
        "metadata": {"main_ai": True},
    }
