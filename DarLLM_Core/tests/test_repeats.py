import json
from pathlib import Path

import pytest

from app.core.orchestrator import Orchestrator
from app.core.repeats import hint

CORE = Path(__file__).resolve().parents[1]
# The phone's core is tested with the same conversations: DarLLM_App/src-tauri/src/phone/repeats.rs.
TALKS = json.loads((CORE / "tests" / "data" / "repeats.json").read_text(encoding="utf-8"))


def _talk(before):
    for question, answer, *cut in before:
        yield {"role": "user", "content": question}
        if answer:
            yield {"role": "assistant", "content": answer, **({"cut": True} if cut else {})}


@pytest.mark.parametrize("talk", TALKS, ids=lambda talk: f"{talk['message']}-{talk['kind'] or 'ordinary'}")
def test_a_message_that_repeats_is_noticed(talk):
    found = hint(talk["message"], list(_talk(talk["before"])))
    assert found.kind == talk["kind"]
    assert bool(found.note) == bool(talk["kind"])
    assert bool(found.sampling) == (talk["kind"] not in {"", "order"})


@pytest.fixture
def app(tmp_path, monkeypatch):
    prompt = tmp_path / "data" / "prompts" / "base_prompt.md"
    prompt.parent.mkdir(parents=True)
    prompt.write_text("Answer.", encoding="utf-8")
    app = Orchestrator(CORE, data_dir=tmp_path)
    monkeypatch.setattr(app, "ensure_chat_model", lambda: "m")
    monkeypatch.setattr(app.brain, "resolve_main_model", lambda: "m")
    app.asked = []
    return app


def _answer(app, monkeypatch, text, *, stop=False, cut=False):
    def stream(request):
        app.asked.append(request)
        yield text
        if stop:
            request.metadata["turn"].stop()
        request.metadata["turn"].cut = cut

    monkeypatch.setattr(app.brain, "stream", stream)


def test_the_note_reaches_the_model_and_not_the_conversation(app, monkeypatch):
    chat = app.new_chat()
    _answer(app, monkeypatch, "DarLLM")
    for _ in range(2):
        list(app.chat_stream("وش اسمك", conversation_id=chat))
    first, second = (request.metadata for request in app.asked)
    assert first["chat_messages"][-1]["content"] == "وش اسمك" and not first["sampling"]
    assert "Note from DarLLM" in second["chat_messages"][-1]["content"] and second["sampling"]
    assert [item["content"] for item in app.conversations.history(chat)] == ["وش اسمك", "DarLLM"] * 2


@pytest.mark.parametrize("how", ["stop", "cut"])
def test_a_question_whose_answer_was_cut_gets_a_whole_answer(app, monkeypatch, how):
    chat = app.new_chat()
    _answer(app, monkeypatch, "اس", **{how: True})
    list(app.chat_stream("وش اسمك", conversation_id=chat))
    _answer(app, monkeypatch, "DarLLM")
    list(app.chat_stream("وش اسمك", conversation_id=chat))
    assert app.asked[1].metadata["chat_messages"][-1]["content"] == "وش اسمك"
