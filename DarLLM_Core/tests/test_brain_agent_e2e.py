import json
from pathlib import Path

import pytest

from app.core.capabilities.catalog import CapabilitySpec
from app.core.models import AIRequest, AIResponse, ModelInfo
from app.core.orchestrator import Orchestrator


class AgentPlanProvider:
    def __init__(self):
        self.calls = []
        self.plan = {
            "goal": "double a produced value",
            "steps": [
                {"id": "produce", "action": "tool", "target": "test:produce", "arguments": {}},
                {
                    "id": "double",
                    "action": "tool",
                    "target": "test:double",
                    "depends_on": ["produce"],
                    "arguments": {"value": "$step:produce.result"},
                },
            ],
        }

    def generate(self, request, model_id):
        self.calls.append(request)
        result = request.metadata.get("agent_result")
        if result is not None:
            if result["status"] != "ok":
                raise AssertionError(f"Agent run did not succeed: {result}")
            value = result["data"]["double"]["value"]
            return AIResponse(f"The doubled value is {value}.", model_id, "fixture")
        envelope = {
            "kind": "agent",
            "target": "plan",
            "arguments": self.plan,
            "reason": "This needs two dependent operations.",
        }
        return AIResponse(json.dumps(envelope), model_id, "fixture")

    def generate_stream(self, request, model_id):
        response = self.generate(request, model_id)
        for offset in range(0, len(response.text), 17):
            yield response.text[offset:offset + 17]


def test_brain_agent_tools_results_and_final_synthesis_are_end_to_end(tmp_path):
    project_root = Path(__file__).resolve().parents[1]
    prompt_dir = tmp_path / "data" / "prompts"
    prompt_dir.mkdir(parents=True)
    (prompt_dir / "base_prompt.md").write_text("Test base prompt.", encoding="utf-8")
    orchestrator = Orchestrator(project_root, data_dir=tmp_path)
    provider = AgentPlanProvider()
    model = ModelInfo(
        "model:test-brain",
        "Test Brain",
        "fixture",
        "local",
        capabilities=["chat", "reasoning"],
        status="idle",
    )
    orchestrator.model_manager.models[model.id] = model
    orchestrator.model_manager.providers["fixture"] = provider
    orchestrator.model_manager.set_main_model(model.id)
    calls = []
    orchestrator.capabilities.register(
        CapabilitySpec(
            id="test:produce",
            kind="tool",
            name="Produce",
            description="Return a fixed test value.",
            input_schema={"type": "object", "properties": {}},
            permission="safe",
        ),
        lambda **_: (calls.append("produce") or {"number": 21}),
    )
    orchestrator.capabilities.register(
        CapabilitySpec(
            id="test:double",
            kind="tool",
            name="Double",
            description="Double the number in an earlier result.",
            input_schema={
                "type": "object",
                "required": ["value"],
                "properties": {"value": {"type": "object"}},
            },
            permission="safe",
        ),
        lambda value, **_: (calls.append("double") or {"value": value["number"] * 2}),
    )
    response = orchestrator.brain.run(AIRequest("Use the available tools to calculate the result."))

    assert response.text == "The doubled value is 42."
    assert calls == ["produce", "double"]
    assert len(provider.calls) == 2
    execution = response.metadata["delegations"][0]["execution"]
    assert execution["status"] == "ok"
    assert execution["data"]["double"] == {"value": 42}
    assert provider.calls[1].metadata["agent_result"]["data"]["double"] == {"value": 42}
    prompt = provider.calls[0].metadata["system_context"]
    assert "test:produce" in prompt
    assert "test:double" in prompt
    assert "$step:ID.result" in prompt

    streamed = "".join(
        orchestrator.brain.stream(AIRequest("Use the available tools to calculate the result."))
    )
    assert streamed == "The doubled value is 42."
    assert "test:produce" not in streamed
    assert "steps" not in streamed
    assert calls == ["produce", "double", "produce", "double"]


def test_agent_preflight_rejects_unknown_target_before_running_any_step(tmp_path):
    orchestrator = Orchestrator(tmp_path)
    calls = []
    orchestrator.capabilities.register(
        CapabilitySpec(
            id="test:side-effect",
            kind="tool",
            name="Side effect",
            description="Record if execution occurred.",
            input_schema={"type": "object", "properties": {}},
            permission="safe",
        ),
        lambda **_: calls.append("ran"),
    )
    with pytest.raises(ValueError, match="not registered"):
        orchestrator.agent_mode.prepare({
            "steps": [
                {"id": "first", "action": "tool", "target": "test:side-effect"},
                {"id": "missing", "action": "tool", "target": "tool:not-installed"},
            ]
        })
    assert calls == []


def test_agent_preflight_blocks_confirmation_capability_before_running_any_step(tmp_path):
    orchestrator = Orchestrator(tmp_path)
    calls = []
    orchestrator.capabilities.register(
        CapabilitySpec(
            id="test:confirm",
            kind="tool",
            name="Confirmation tool",
            description="Requires explicit approval.",
            input_schema={"type": "object", "properties": {}},
            permission="confirm",
        ),
        lambda **_: calls.append("ran"),
    )
    with pytest.raises(PermissionError, match="permission 'confirm'"):
        orchestrator.agent_mode.prepare({
            "steps": [{"id": "confirm", "action": "tool", "target": "test:confirm"}]
        })
    assert calls == []

class FileSearchSpecialistProvider:
    def __init__(self):
        self.calls = []
        self.envelope = {
            "kind": "agent",
            "target": "plan",
            "arguments": {
                "goal": "find and analyze a workspace note",
                "steps": [
                    {
                        "id": "search",
                        "action": "tool",
                        "target": "file:search",
                        "arguments": {"query": "case-token"},
                    },
                    {
                        "id": "analyze",
                        "action": "specialist",
                        "target": "analysis",
                        "depends_on": ["search"],
                        "arguments": {"task": "$step:search.result"},
                    },
                ],
            },
        }

    def generate(self, request, model_id):

        self.calls.append((request, model_id))
        if request.is_delegated:
            assert "case-token" in request.message
            assert "meeting-notes.txt" in request.message
            return AIResponse("The note contains the requested marker.", model_id, "fixture")
        agent_result = request.metadata.get("agent_result")
        if agent_result is not None:
            analysis = agent_result["data"]["analyze"]
            return AIResponse(f"Search and analysis complete: {analysis}", model_id, "fixture")
        return AIResponse(json.dumps(self.envelope), model_id, "fixture")


def test_brain_agent_searches_real_workspace_and_delegates_results_to_specialist(tmp_path):
    project_root = Path(__file__).resolve().parents[1]
    prompt_dir = tmp_path / "data" / "prompts"
    prompt_dir.mkdir(parents=True)
    (prompt_dir / "base_prompt.md").write_text("Test base prompt.", encoding="utf-8")

    orchestrator = Orchestrator(project_root, data_dir=tmp_path)
    provider = FileSearchSpecialistProvider()
    main = ModelInfo(
        "model:test-main", "Main", "fixture", "local",
        capabilities=["chat", "reasoning"], status="idle",
    )
    specialist = ModelInfo(
        "model:test-analysis", "Analysis", "fixture", "local",
        capabilities=["chat", "analysis"], status="idle",
    )
    orchestrator.model_manager.models.update({main.id: main, specialist.id: specialist})
    orchestrator.model_manager.providers["fixture"] = provider
    orchestrator.model_manager.set_main_model(main.id)
    workspace = tmp_path / "data" / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "meeting-notes.txt").write_text(
        "Project case-token status: review completed.", encoding="utf-8"
    )

    response = orchestrator.brain.run(AIRequest("Find the case-token note and analyze it."))

    assert response.text == (
        "Search and analysis complete: The note contains the requested marker."
    )
    assert len(provider.calls) == 3
    specialist_request, specialist_model_id = provider.calls[1]
    assert specialist_request.is_delegated
    assert specialist_model_id == specialist.id
    execution = response.metadata["delegations"][0]["execution"]
    assert execution["status"] == "ok"
    assert "meeting-notes.txt" in str(execution["data"]["search"])
    assert execution["data"]["analyze"] == "The note contains the requested marker."


class FilePdfSpecialistProvider:
    def __init__(self):
        self.calls = []
        self.envelope = {
            "kind": "agent", "target": "plan", "arguments": {
                "goal": "find a PDF and inspect it",
                "steps": [
                    {"id": "search", "action": "tool", "target": "file:search",
                     "arguments": {"query": "report.pdf"}},
                    {"id": "extract", "action": "tool", "target": "pdf:extract",
                     "depends_on": ["search"],
                     "arguments": {"path": "$step:search.result[0].path"}},
                    {"id": "analyze", "action": "specialist", "target": "analysis",
                     "depends_on": ["extract"],
                     "arguments": {"task": "$step:extract.result.path"}},
                ],
            }
        }

    def generate(self, request, model_id):
        self.calls.append((request, model_id))
        if request.is_delegated:
            assert "report.pdf" in request.message
            return AIResponse("PDF inspected successfully.", model_id, "fixture")
        result = request.metadata.get("agent_result")
        if result is not None:
            assert result["status"] == "ok"
            assert "report.pdf" in result["data"]["extract"]["path"]
            return AIResponse("PDF inspected successfully.", model_id, "fixture")
        return AIResponse(json.dumps(self.envelope), model_id, "fixture")


def test_agent_file_search_pdf_extract_specialist_and_brain(tmp_path):
    from pypdf import PdfWriter

    project_root = Path(__file__).resolve().parents[1]
    prompt_dir = tmp_path / "data" / "prompts"
    prompt_dir.mkdir(parents=True)
    (prompt_dir / "base_prompt.md").write_text("Test base prompt.", encoding="utf-8")
    workspace = tmp_path / "data" / "workspace"
    workspace.mkdir(parents=True)
    pdf_path = workspace / "report.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    with pdf_path.open("wb") as handle:
        writer.write(handle)

    orchestrator = Orchestrator(project_root, data_dir=tmp_path)
    provider = FilePdfSpecialistProvider()
    main = ModelInfo("model:pdf-main", "Main", "fixture", "local", capabilities=["chat", "reasoning"], status="idle")
    specialist = ModelInfo("model:pdf-analysis", "Analysis", "fixture", "local", capabilities=["chat", "analysis"], status="idle")
    orchestrator.model_manager.models.update({main.id: main, specialist.id: specialist})
    orchestrator.model_manager.providers["fixture"] = provider
    orchestrator.model_manager.set_main_model(main.id)

    response = orchestrator.brain.run(AIRequest("Find report.pdf, extract it, and analyze it."))

    assert response.text == "PDF inspected successfully."
    execution = response.metadata["delegations"][0]["execution"]
    assert execution["status"] == "ok"
    assert execution["data"]["extract"]["name"] == "report.pdf"
    assert len(provider.calls) == 3
