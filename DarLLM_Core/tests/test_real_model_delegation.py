"""Delegation in the shapes that a real model (qwen3.5:9b) produced on 2026-12-23."""
import json

import pytest

from app.core.delegation_protocol import DelegationProtocol
from app.core.path_policy import PathPolicy
from test_review_critical_high import (
    PROTECTED_SCHEMA, ScriptedProvider, _agent_plan, _history, _needs_confirmation,
    _orchestrator, _protected_api, _register, _send, _tool_call,
)

CALL = json.dumps({"kind": "tool", "target": "test:add", "arguments": {"value": "2+2"}}, indent=2)
SHAPES = {
    "bare": CALL,
    "fenced": f"```json\n{CALL}\n```",
    "prose and fence": f"I will use the tool.\n\n```json\n{CALL}\n```\n",
    "prose and bare": f"I will use the tool.\n{CALL}",
}


def _app(tmp_path, *replies):
    provider = ScriptedProvider(*replies)
    app = _orchestrator(tmp_path, provider)
    ran = []
    _register(app, "test:add", lambda value, **_: ran.append(value) or "FOUR", schema=PROTECTED_SCHEMA)
    return app, provider, ran


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("stream", [True, False])
def test_every_shape_runs_and_stays_hidden(tmp_path, shape, stream):
    first = list(SHAPES[shape]) if stream else SHAPES[shape]
    app, provider, ran = _app(tmp_path, first, "The answer is 4.")
    chat = app.new_chat()
    if stream:
        text = "".join(app.chat_stream("add", conversation_id=chat))
    else:
        text = app.chat("add", conversation_id=chat).text
    assert ran == ["2+2"]
    assert text.endswith("The answer is 4.")
    assert "kind" not in text and "`" not in text
    turns = provider.requests[1].metadata["chat_messages"]
    assert [item["role"] for item in turns] == ["user", "assistant", "user"]
    assert "FOUR" in turns[-1]["content"]


@pytest.mark.parametrize("answer", [
    f"Example:\n```json\n{CALL}\n```\nThat is how a call looks.",
    "Example:\n```json\n" + CALL.replace("test:add", "not:registered") + "\n```",
    "Data:\n```json\n{\"name\": \"x\", \"kind\": \"tool\"}\n```\n",
    "Code:\n```c\nint main()\n{\n  return 0;\n}\n```\nDone.",
    "Inline `code` and\n```python\nd = {\n    \"kind\": 1\n}\n```",
    "Unfinished:\n```json\n{\"kind\": \"tool\", ",
])
@pytest.mark.parametrize("split", [True, False])
def test_quoted_json_and_code_are_shown_unchanged(tmp_path, answer, split):
    app, _, ran = _app(tmp_path, list(answer) if split else answer)
    assert "".join(app.chat_stream("show", conversation_id=app.new_chat())) == answer
    assert ran == []


def test_ordinary_code_streams_without_waiting_for_the_end():
    seen = []

    def parts():
        for chunk in ("Hi\n```python\n", "x = 1\n", "y = 2\n"):
            yield "visible", chunk
            seen.append(chunk)

    stream = DelegationProtocol.split_trailing(parts())
    assert next(stream) == ("visible", "Hi\n```python\n")
    assert seen == []


def test_repeated_call_is_not_run_twice(tmp_path):
    app, provider, ran = _app(tmp_path, CALL, CALL, "It is 4.")
    assert "".join(app.chat_stream("add", conversation_id=app.new_chat())) == "It is 4."
    assert ran == ["2+2"]
    assert len(provider.requests) == 3


def test_agent_result_is_shown_as_a_turn(tmp_path):
    provider = ScriptedProvider("Planning.\n```json\n" + _agent_plan("test:look") + "\n```", "Found it.")
    app = _orchestrator(tmp_path, provider)
    _register(app, "test:look", lambda **_: {"size": 7431})
    text = "".join(app.chat_stream("look", conversation_id=app.new_chat()))
    assert text == "Planning.\n\n\nFound it."
    assert "7431" in provider.requests[1].metadata["chat_messages"][-1]["content"]


def test_introduction_before_a_confirmation_is_not_stored_as_an_answer(tmp_path):
    call = "I will do it.\n```json\n" + _tool_call("a") + "\n```"
    api, _, ran = _protected_api(tmp_path, call, call, "finished")
    asked = _needs_confirmation(api, "chat_stream")
    assert _history(api) == [("user", "do it")]
    assert _send(api, "chat_stream", [asked.confirmation_id]).endswith("finished")
    assert ran == ["a"]
    assert [role for role, _ in _history(api)] == ["user", "assistant"]


def test_file_ingest_skill_asks_like_the_tool(tmp_path):
    api, _, _ = _protected_api(tmp_path)
    api.app.skill_registry.discover()
    assert api.app.skill_registry.get("file_ingest").permission == "confirm"
    assert api.app.capabilities.get("file:ingest").permission == "confirm"


def test_plan_missing_its_last_brace_still_runs_but_a_cut_off_plan_does_not():
    plan = _agent_plan("test:look")
    assert DelegationProtocol.parse(plan[:-1]) == DelegationProtocol.parse(plan)
    assert DelegationProtocol.parse(plan[:plan.rindex("]")]) is None


def test_prompt_shows_how_to_link_agent_steps(tmp_path):
    app, _, _ = _app(tmp_path)
    app.skill_registry.discover()
    prompt = app.brain.system_prompt()
    example = next(line for line in prompt.splitlines() if line.startswith("Example: "))
    plan = DelegationProtocol.parse(example.removeprefix("Example: "))
    assert plan is not None and plan.arguments["steps"][1]["depends_on"] == ["search"]
    assert "Omit to search the whole workspace" in prompt


@pytest.mark.parametrize("root", [None, "", "  "])
def test_empty_search_root_means_the_workspace(tmp_path, root):
    policy = PathPolicy(tmp_path)
    policy.workspace.mkdir(parents=True, exist_ok=True)
    assert policy.resolve_search_root(root) == policy.workspace
    with pytest.raises(PermissionError):
        policy.resolve_search_root("/")
