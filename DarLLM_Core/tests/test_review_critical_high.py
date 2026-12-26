"""Regression tests for the critical and high findings of the 2026-12-23 review."""
import json
from dataclasses import replace
from pathlib import Path

import pytest

from app.core.capabilities.catalog import CapabilitySpec
from app.core.model_manager import ModelManager
from app.core.models import AIResponse, ModelInfo
from app.core.orchestrator import Orchestrator
from app.core_service.server import CoreAPI, CoreAPIRequestError
from app.providers.local_runtime import LocalRuntimeProvider

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class ScriptedProvider:
    """Return one scripted reply per model call and record every request."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []

    def generate_stream(self, request, model_id):
        self.requests.append(request)
        reply = self.replies.pop(0)
        yield from ([reply] if isinstance(reply, str) else reply)

    def generate(self, request, model_id):
        return AIResponse("".join(self.generate_stream(request, model_id)), model_id, "fixture")


def _attach(app, provider):
    model = ModelInfo("model:brain", "Brain", "fixture", "local", capabilities=["chat"], status="idle")
    app.model_manager.models[model.id] = model
    app.model_manager.providers["fixture"] = provider
    app.model_manager.set_main_model(model.id)
    app._discovery_pending = False


def _orchestrator(tmp_path, provider):
    prompt = tmp_path / "data" / "prompts" / "base_prompt.md"
    prompt.parent.mkdir(parents=True, exist_ok=True)
    prompt.write_text("Test base prompt.", encoding="utf-8")
    app = Orchestrator(PROJECT_ROOT, data_dir=tmp_path)
    _attach(app, provider)
    return app


# C1: streamed chunks must reach the user and the history unchanged.

@pytest.mark.parametrize("chunks", [
    ["Hello", " Sara", ",\n\n", "  how", " are you?"],
    ["def f(x):", "\n", "    ", "return ", "{", '"a"', ": x", "}", "\n"],
    ["if a ", "<", " b", ":", "\n\t", "pass"],
    ["أهلًا", " يا", " طلال", "\n", "كيف الحال"],
])
def test_stream_keeps_whitespace_and_symbols(tmp_path, chunks):
    app = _orchestrator(tmp_path, ScriptedProvider(chunks))
    conversation_id = app.new_chat()
    streamed = "".join(app.chat_stream("hi", conversation_id=conversation_id))
    assert streamed == "".join(chunks)
    assert app.conversations.history(conversation_id)[-1] == {
        "role": "assistant", "content": "".join(chunks).strip(),
    }


def test_stream_still_hides_delegation_envelopes(tmp_path):
    app = _orchestrator(tmp_path, ScriptedProvider(["Hi <darllm-del", "egate>secret</darllm-delegate>", " there"]))
    streamed = "".join(app.chat_stream("hi", conversation_id=app.new_chat()))
    assert "secret" not in streamed
    assert streamed.split() == ["Hi", "there"]


# H1: conversations must never be dropped, and launching must not add empty ones.

def test_old_conversations_survive_past_two_hundred(tmp_path):
    app = Orchestrator(PROJECT_ROOT, data_dir=tmp_path)
    first = app.new_chat()
    app.conversations.add_message("user", "keep me", first)
    with app.conversations._update_store():
        for _ in range(200):
            app.conversations._new_unlocked("New Chat")
    app.new_chat()
    restored = Orchestrator(PROJECT_ROOT, data_dir=tmp_path)
    assert len(restored.list_conversations()) == 202
    assert restored.conversations.history(first)[0]["content"] == "keep me"


def test_launching_does_not_store_empty_conversations(tmp_path):
    for _ in range(3):
        app = Orchestrator(PROJECT_ROOT, data_dir=tmp_path)
        app.start()
        app.shutdown()
    assert app.list_conversations() == []


# H2: the text sent to the runtime must contain the Agent result.

def _agent_plan(target):
    return json.dumps({
        "kind": "agent", "target": "plan",
        "arguments": {"goal": "g", "steps": [{"id": "s1", "action": "tool", "target": target, "arguments": {}}]},
    })


def _register(app, tool_id, executor, permission="safe", schema=None):
    app.capabilities.register(
        CapabilitySpec(
            id=tool_id, kind="tool", name=tool_id, description="Fixture tool.",
            input_schema=schema or {"type": "object", "properties": {}}, permission=permission,
        ),
        executor,
    )


def test_agent_result_reaches_the_runtime_payload(tmp_path, monkeypatch):
    replies = [_agent_plan("test:lookup"), "done"]
    payloads = []

    class Response:
        def __init__(self, text):
            self.lines = [json.dumps({"message": {"content": text}, "done": True}).encode() + b"\n"]

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def __iter__(self):
            return iter(self.lines)

    def urlopen(request, timeout=None):
        payloads.append(json.loads(request.data))
        return Response(replies.pop(0))

    runtime = LocalRuntimeProvider()
    monkeypatch.setattr(runtime, "ensure_server", lambda: True)
    monkeypatch.setattr("app.providers.local_runtime.open_url", lambda request, timeout, turn: urlopen(request))
    app = _orchestrator(tmp_path, runtime)
    _register(app, "test:lookup", lambda **_: {"answer": "UNIQUE-RESULT-7431"})

    assert "".join(app.chat_stream("look it up", conversation_id=app.new_chat())) == "done"
    assert "UNIQUE-RESULT-7431" not in json.dumps(payloads[0])
    assert "UNIQUE-RESULT-7431" in payloads[1]["messages"][-1]["content"]


def test_large_agent_result_is_bounded_in_the_prompt(tmp_path):
    provider = ScriptedProvider(_agent_plan("test:big"), "done")
    app = _orchestrator(tmp_path, provider)
    _register(app, "test:big", lambda **_: {"text": "Z" * 40_000})
    list(app.chat_stream("go", conversation_id=app.new_chat()))
    context = provider.requests[1].metadata["chat_messages"][-1]["content"]
    assert 5_000 < context.count("Z") <= 8_000
    assert "… [result truncated]" in context


# H3: a protected tool must ask the user, for these arguments, exactly once.

PROTECTED_SCHEMA = {"type": "object", "required": ["value"], "properties": {"value": {"type": "string"}}}


def _tool_call(value):
    return json.dumps({"kind": "tool", "target": "test:protected", "arguments": {"value": value}})


def _protected_api(tmp_path, *replies):
    provider = ScriptedProvider(*replies)
    api = CoreAPI(PROJECT_ROOT, data_dir=tmp_path)
    _attach(api.app, provider)
    ran = []
    _register(api.app, "test:protected", lambda value, **_: ran.append(value) or "ok", "confirm", PROTECTED_SCHEMA)
    return api, provider, ran


def _send(api, method, confirmed=()):
    result = api.dispatch({"method": method, "params": {
        "session_id": "s", "message": "do it", "confirmation_ids": list(confirmed),
    }})
    return "".join(result) if method == "chat_stream" else result["response"]["text"]


def _history(api):
    conversation = api.dispatch({"method": "current_chat", "params": {"session_id": "s"}})["conversation"]
    return [(item["role"], item["content"]) for item in conversation["messages"]]


def _needs_confirmation(api, method, confirmed=()):
    with pytest.raises(RuntimeError) as caught:
        _send(api, method, confirmed)
    assert type(caught.value).__name__ == "ConfirmationRequired"
    return caught.value


@pytest.mark.parametrize("method", ["chat", "chat_stream"])
def test_protected_tool_asks_then_runs_once(tmp_path, method):
    api, provider, ran = _protected_api(tmp_path, _tool_call("a"), _tool_call("a"), "finished")
    asked = _needs_confirmation(api, method)
    assert (asked.capability_id, asked.arguments, ran) == ("test:protected", {"value": "a"}, [])

    assert _send(api, method, [asked.confirmation_id]) == "finished"
    assert ran == ["a"]
    # The retry continues the stored message instead of sending it twice.
    assert _history(api) == [("user", "do it"), ("assistant", "finished")]
    sent = provider.requests[1].metadata["chat_messages"]
    assert [item["content"] for item in sent] == ["do it"]


def test_approval_does_not_cover_other_arguments(tmp_path):
    api, _, ran = _protected_api(tmp_path, _tool_call("a"), _tool_call("b"))
    asked = _needs_confirmation(api, "chat_stream")
    again = _needs_confirmation(api, "chat_stream", [asked.confirmation_id])
    assert again.arguments == {"value": "b"}
    assert ran == []


def test_capability_name_alone_is_not_an_approval(tmp_path):
    api, _, ran = _protected_api(tmp_path, _tool_call("a"))
    with pytest.raises(CoreAPIRequestError, match="ids from confirmation_required"):
        _send(api, "chat_stream", ["test:protected"])
    _needs_confirmation(api, "chat_stream", ["0" * 64])
    assert ran == []


def test_automation_cannot_run_a_protected_tool(tmp_path):
    api, provider, ran = _protected_api(tmp_path, _tool_call("a"), "not allowed")
    response = api.app._run_automation({"id": "x", "prompt": "do it"})
    assert response.text == "not allowed"
    assert "confirmation_denied" in provider.requests[1].metadata["system_context"]
    assert ran == []


def test_protected_skill_asks_before_running(tmp_path, monkeypatch):
    call = json.dumps({"kind": "skill", "target": "calculator", "arguments": {"expression": "2+2"}})
    api, _, _ = _protected_api(tmp_path, call, call, "four")
    ran = []
    skills = api.app.skill_registry
    skills.discover()
    skills.skills["calculator"] = replace(skills.get("calculator"), permission="confirm")
    api.app.delegation.refresh_catalog()
    original = skills.execute
    monkeypatch.setattr(skills, "execute", lambda *a, **k: ran.append(k["confirmed"]) or original(*a, **k))
    asked = _needs_confirmation(api, "chat_stream")
    assert (asked.capability_id, ran) == ("skill:calculator", [])
    assert _send(api, "chat_stream", [asked.confirmation_id]) == "four"
    assert ran == [True]


# H4: the chosen Main AI must survive a refresh, a restart, and an offline runtime.

class Inventory:
    def __init__(self, provider_id="local-runtime"):
        self.provider_id = provider_id
        self.online = True
        self.names = ["alpha", "beta"]

    def list_models(self):
        if not self.online:
            raise RuntimeError("offline")
        return [
            ModelInfo(f"local:{name}", name, self.provider_id, "local", "idle", ["chat"],
                      metadata={"backend_model": name})
            for name in self.names
        ]


def _manager(tmp_path, inventory):
    manager = ModelManager(tmp_path)
    manager.register_provider("local-runtime", inventory, refresh=False)
    return manager


def test_main_model_survives_refresh_and_restart(tmp_path):
    inventory = Inventory()
    manager = _manager(tmp_path, inventory)
    manager.refresh()
    manager.set_main_model("local:beta", persist=True)
    manager.refresh()
    restarted = _manager(tmp_path, inventory)
    assert restarted.main_model_id == "local:beta"
    restarted.refresh()
    assert restarted.main_model_id == "local:beta"


def test_offline_runtime_keeps_models_and_choice(tmp_path):
    inventory = Inventory()
    manager = _manager(tmp_path, inventory)
    manager.refresh()
    manager.set_main_model("local:beta", persist=True)
    inventory.online = False
    manager.refresh()
    assert manager.main_model_id == "local:beta"
    assert {model.status for model in manager.installed()} == {"offline"}
    assert ModelManager(tmp_path).main_model_id == "local:beta"
    inventory.online = True
    manager.refresh()
    assert manager.main_model_id == "local:beta"
    assert manager.get("local:beta").status == "idle"


def test_model_removed_from_a_running_runtime_is_still_dropped(tmp_path):
    inventory = Inventory()
    manager = _manager(tmp_path, inventory)
    manager.refresh()
    manager.set_main_model("local:beta", persist=True)
    inventory.names = ["alpha"]
    manager.refresh()
    assert manager.main_model_id is None
    assert set(ModelManager(tmp_path).models) == {"local:alpha"}


def test_stopped_local_runtime_is_an_error_not_an_empty_list(monkeypatch):
    runtime = LocalRuntimeProvider()
    monkeypatch.setattr(runtime, "health", lambda: False)
    monkeypatch.setattr(runtime, "ensure_server", lambda: pytest.fail("Looking for models must not open Ollama."))
    with pytest.raises(RuntimeError):
        runtime.list_models()
