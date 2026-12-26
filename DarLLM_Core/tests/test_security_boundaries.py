from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.brain import MainAI
from app.core.capabilities.catalog import CapabilityCatalog, CapabilitySpec
from app.core.confirmation import ConfirmationBroker
from app.core.models import AIRequest, ExecutionResult
from app.core.path_policy import PathPolicy


def _brain_with_tool(permission="confirm", confirmed=False):
    catalog = CapabilityCatalog()
    called = {"value": False}

    def executor(**kwargs):
        called["value"] = True
        return {"ok": True}

    catalog.register(
        CapabilitySpec(
            id="tool:danger",
            kind="tool",
            name="Danger Tool",
            description="Protected operation",
            input_schema={
                "type": "object",
                "required": ["value"],
                "properties": {"value": {"type": "string"}},
                "additionalProperties": False,
            },
            permission=permission,
        ),
        executor,
    )

    broker = ConfirmationBroker()
    broker.set_handler(lambda *args: (args[-1].update(confirmed=confirmed), args[-2].set()))

    brain = MainAI.__new__(MainAI)
    brain.delegation = SimpleNamespace(catalog=catalog)
    brain.confirmation_broker = broker
    return brain, called


def test_model_cannot_self_confirm_protected_tool():
    brain, called = _brain_with_tool(confirmed=False)
    directive = {
        "kind": "tool",
        "target": "tool:danger",
        "arguments": {
            "value": "run",
            "confirmed_capabilities": ["tool:danger"],
        },
    }
    result = brain._run_tool(AIRequest(message="x"), directive)
    assert result["status"] != "ok"
    assert called["value"] is False


def test_application_confirmation_is_required_and_can_authorize():
    brain, called = _brain_with_tool(confirmed=True)
    directive = {
        "kind": "tool",
        "target": "tool:danger",
        "arguments": {"value": "run"},
    }
    result = brain._run_tool(AIRequest(message="x"), directive)
    assert result["status"] == "ok"
    assert called["value"] is True


def test_tool_directive_does_not_promote_argument_fields():
    directive = MainAI.parse_delegate(
        '{"kind":"tool","target":"tool:danger","arguments":{"value":"run","confirmed_capabilities":["tool:danger"]}}'
    )
    assert directive is not None
    assert "confirmed_capabilities" not in directive
    assert directive["arguments"]["confirmed_capabilities"] == ["tool:danger"]


def test_managed_path_policy_blocks_traversal(tmp_path):
    base = tmp_path
    workspace = base / "data" / "workspace"
    workspace.mkdir(parents=True)
    outside = base / "secret.txt"
    outside.write_text("secret", encoding="utf-8")
    policy = PathPolicy(base)
    with pytest.raises(PermissionError):
        policy.resolve_managed(outside)


@pytest.mark.parametrize("value", [
    r"\\evil.example\share\x",
    "//evil.example/share/x",
    r"\/evil.example\share",
    r"\\?\UNC\evil.example\share\x",
    r"\??\UNC\evil.example\share\x",
    r"a\..\??\UNC\evil.example\share\x",
])
def test_network_path_is_refused_before_it_is_touched(tmp_path, monkeypatch, value):
    """On Windows, resolving such a path already connects to the server."""
    policy = PathPolicy(tmp_path)
    policy.workspace.mkdir(parents=True)

    touched = []
    refused = 0
    with monkeypatch.context() as patch:
        patch.setattr(Path, "resolve", lambda self, *args, **kwargs: touched.append(str(self)) or self)
        for check in (policy.resolve_managed, policy.resolve_search_root):
            try:
                check(value)
            except PermissionError:
                refused += 1
    assert refused == 2
    assert touched == []


def test_managed_path_policy_allows_workspace(tmp_path):
    base = tmp_path
    workspace = base / "data" / "workspace"
    workspace.mkdir(parents=True)
    inside = workspace / "note.txt"
    inside.write_text("ok", encoding="utf-8")
    assert PathPolicy(base).resolve_managed(inside) == inside.resolve()


def test_stream_delegation_path_no_hidden_parts_nameerror():
    class Router:
        def __init__(self):
            self.calls = 0
        def run_stream(self, request, model_id):
            self.calls += 1
            if self.calls == 1:
                yield '{"kind":"tool","target":"tool:danger","arguments":{"value":"run"}}'
            else:
                yield "done"
        def run(self, request, model_id):
            return SimpleNamespace(text="done", model_id=model_id, provider="test", metadata={})

    model = SimpleNamespace(capabilities=["chat"], status="running", provider="test")
    brain = MainAI.__new__(MainAI)
    brain.router = Router()
    brain.model_manager = SimpleNamespace(
        get=lambda _id: model,
    )
    brain.delegation = SimpleNamespace(
        resolve=lambda *args, **kwargs: [],
    )
    brain.confirmation_broker = None
    brain.MAX_DELEGATIONS = 2
    brain.resolve_main_model = lambda: "model"
    brain.prepare_request = lambda request: request
    brain._execute_delegation = lambda request, directive: ExecutionResult(
        status="ok", text="tool result", capability_id="tool:danger"
    )
    brain._with_delegation_result = lambda request, model_id, result, history: request
    chunks = list(brain.stream(AIRequest(message="hello")))
    assert "done" in "".join(chunks)


def test_builtin_file_info_blocks_outside_path(tmp_path):
    from app.skills.builtin.file_info import run
    outside = tmp_path / "secret.txt"
    outside.write_text("secret", encoding="utf-8")
    with pytest.raises(PermissionError):
        run({"base_dir": str(tmp_path)}, {"path": str(outside)})


def test_builtin_file_search_blocks_outside_root(tmp_path):
    from app.skills.builtin.file_search import run
    outside = tmp_path / "secret"
    outside.mkdir()
    with pytest.raises(PermissionError):
        run({"base_dir": str(tmp_path)}, {"query": "secret", "root": str(outside)})


def test_builtin_pdf_reader_blocks_outside_path(tmp_path):
    from app.skills.builtin.pdf_reader import run
    outside = tmp_path / "secret.pdf"
    outside.write_bytes(b"%PDF-1.4")
    with pytest.raises(PermissionError):
        run({"base_dir": str(tmp_path)}, {"path": str(outside)})


def test_orchestrator_ingest_file_blocks_outside_workspace(tmp_path):
    from app.core.orchestrator import Orchestrator
    outside = tmp_path / "secret.txt"
    outside.write_text("secret", encoding="utf-8")
    o = Orchestrator(tmp_path)
    with pytest.raises(PermissionError):
        o.ingest_file(str(outside))
