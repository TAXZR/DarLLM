import json
from pathlib import Path

from app.core.capabilities.catalog import CapabilitySpec
from app.core.models import AIRequest, AIResponse, ExecutionResult, ModelInfo
from app.core.orchestrator import Orchestrator


class BoundedReplanProvider:
    def __init__(self):
        self.requests = []
        self.first_plan = {
            "kind": "agent",
            "target": "plan",
            "arguments": {
                "goal": "recover using another registered tool",
                "steps": [{"id": "first", "action": "tool", "target": "test:unavailable"}],
            },
        }
        self.corrected_plan = {
            "kind": "agent",
            "target": "plan",
            "arguments": {
                "goal": "recover using another registered tool",
                "steps": [{"id": "recovery", "action": "tool", "target": "test:recovery"}],
            },
        }

    def generate(self, request, model_id):
        self.requests.append(request)
        if "agent_result" not in request.metadata:
            return AIResponse(json.dumps(self.first_plan), model_id, "fixture")
        if request.metadata["agent_context"]["replan_allowed"]:
            return AIResponse(json.dumps(self.corrected_plan), model_id, "fixture")
        return AIResponse("Recovered with the registered fallback.", model_id, "fixture")


def _register_tool(orchestrator, capability_id, handler):
    orchestrator.capabilities.register(
        CapabilitySpec(
            id=capability_id,
            kind="tool",
            name=capability_id,
            description="Test-only recovery capability.",
            input_schema={"type": "object", "properties": {}},
            permission="safe",
        ),
        handler,
    )


def test_brain_allows_one_safe_replan_after_agent_failure(tmp_path):
    project_root = Path(__file__).resolve().parents[1]
    prompt_dir = tmp_path / "data" / "prompts"
    prompt_dir.mkdir(parents=True)
    (prompt_dir / "base_prompt.md").write_text("Test base prompt.", encoding="utf-8")
    orchestrator = Orchestrator(project_root, data_dir=tmp_path)
    provider = BoundedReplanProvider()
    model = ModelInfo(
        "model:test-replanner", "Test Replanner", "fixture", "local",
        capabilities=["chat", "reasoning"], status="idle",
    )
    orchestrator.model_manager.models[model.id] = model
    orchestrator.model_manager.providers["fixture"] = provider
    orchestrator.model_manager.set_main_model(model.id)
    calls = []
    _register_tool(
        orchestrator,
        "test:unavailable",
        lambda **_: ExecutionResult(
            status="error", text="Source unavailable.", error_type="source_unavailable"
        ),
    )
    _register_tool(
        orchestrator,
        "test:recovery",
        lambda **_: (calls.append("recovery") or {"answer": "recovered"}),
    )
    response = orchestrator.brain.run(AIRequest("Try the task and recover if necessary."))

    assert response.text == "Recovered with the registered fallback."
    assert calls == ["recovery"]
    assert len(provider.requests) == 3
    failed_context = provider.requests[1].metadata["agent_context"]
    assert failed_context["status"] == "error"
    assert failed_context["replan_allowed"] is True
    final_context = provider.requests[2].metadata["agent_context"]
    assert final_context["status"] == "ok"
    assert final_context["replan_allowed"] is False
    history = response.metadata["delegations"]
    assert [entry["status"] for entry in history] == ["error", "ok"]
    assert history[0]["execution"]["metadata"]["steps"]["first"]["error_type"] == (
        "source_unavailable"
    )
