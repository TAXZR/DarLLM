"""Editing a sent message, its versions, and renaming a conversation."""
import json
import threading
from contextlib import nullcontext
from pathlib import Path

import pytest
from PIL import Image

from app.core.conversations import ConversationManager
from app.core.errors import ConversationChanged, TooManyEdits
from app.core.file_answers import PICTURE_ANSWER
from test_review_critical_high import _history, _protected_api, _tool_call
from test_turns_and_approvals import client, error_of


def _edit(number, text):
    return {"question": number, "text": text}


def _chat(send):
    return send("current_chat")[1]["conversation"]


def _words(send):
    return [message["content"] for message in _chat(send)["messages"]]


def test_an_edited_message_is_answered_as_if_the_rest_was_never_said(tmp_path):
    api, provider, _ = _protected_api(tmp_path, "A1", "A2", "A3", "A4", "A5")
    with client(api) as send:
        for message in ("Q1", "Q2", "Q3"):
            send("chat_stream", message=message)
        assert send("chat_stream", message="Q2 edited", edit=_edit(1, "Q2"))[1][-1] == {"done": True}
        sent = json.dumps(provider.requests[-1].metadata["chat_messages"])
        assert "A1" in sent and "Q2 edited" in sent and "A2" not in sent and "Q3" not in sent
        assert _words(send) == ["Q1", "A1", "Q2 edited", "A4"]
        assert _chat(send)["messages"][2]["versions"] == {"at": 1, "count": 2}
        # What came after it is not lost, and each version goes on by itself.
        assert send("show_version", conversation_id=_chat(send)["id"], version=0, **_edit(1, "Q2 edited"))[0] == 200
        assert _words(send) == ["Q1", "A1", "Q2", "A2", "Q3", "A3"]
        assert _chat(send)["messages"][2]["versions"] == {"at": 0, "count": 2}
        send("chat_stream", message="Q4")
        assert _words(send)[-2:] == ["Q4", "A5"]
        send("show_version", conversation_id=_chat(send)["id"], version=1, **_edit(1, "Q2"))
        assert _words(send) == ["Q1", "A1", "Q2 edited", "A4"]


def test_an_edit_that_was_not_answered_changes_nothing(tmp_path, monkeypatch):
    api, _, _ = _protected_api(tmp_path, "A1")
    with client(api) as send:
        send("chat_stream", message="Q1")
        stored = api.app.conversations.store_path.read_bytes()
        for wrong in (_edit(0, "Q2"), _edit(1, "Q1")):
            status, body = send("chat_stream", message="x", edit=wrong)
            assert (status, body["code"]) == (409, "chat_changed")
        for bad in ({"question": -1, "text": "Q1"}, {"question": 0}, [], {"question": True, "text": "Q1"}):
            assert send("chat_stream", message="x", edit=bad)[1]["code"] == "invalid_request"
        monkeypatch.setattr(api.app, "_fit_prompt", lambda *_: 1 / 0)
        assert send("chat_stream", message="x", edit=_edit(0, "Q1"))[1][-1]["error"]["code"] == "core_error"
        assert api.app.conversations.store_path.read_bytes() == stored
        monkeypatch.undo()
        # The place is forgotten, so an ordinary message goes to the end again.
        api.app.conversations.add_message("user", "Q2", _chat(send)["id"])
        assert _words(send) == ["Q1", "A1", "Q2"]


def test_an_approval_after_an_edit_goes_on_with_the_same_message(tmp_path):
    api, provider, ran = _protected_api(tmp_path, "A1", _tool_call("a"), _tool_call("a"), "done")
    file = api.app.path_policy.workspace / "a.txt"
    file.write_text("the file body", encoding="utf-8")
    with client(api) as send:
        send("chat_stream", message="Q1", attachments=[str(file)])
        edit = _edit(0, "Q1")
        _, asked = error_of("chat_stream", send("chat_stream", message="do it", edit=edit))
        assert asked["code"] == "confirmation_required"
        send("chat_stream", message="do it", edit=edit, confirmation_ids=[asked["confirmation_id"]])
        chat = _chat(send)
        assert [message["content"] for message in chat["messages"]] == ["do it", "done"]
        assert chat["messages"][0]["versions"] == {"at": 1, "count": 2}
        assert [item["name"] for item in chat["messages"][0]["files"]] == ["a.txt"]
    assert ran == ["a"]
    # The files stay with the message, though the screen only sends its words.
    assert "the file body" in provider.requests[2].metadata["chat_messages"][-1]["content"]


def test_the_files_of_hidden_versions_live_as_long_as_the_conversation(tmp_path):
    api, _, _ = _protected_api(tmp_path)
    home = api.app.file_answers.folder / "0123456789abcdef"
    home.mkdir(parents=True)
    Image.new("RGB", (4, 4)).save(home / "image.png")
    picture = api.app.file_answers.stored(home / "image.png")
    store = api.app.conversations
    with client(api) as send:
        first = send("new_chat")[1]["conversation_id"]
        store.add_message("user", "ارسم", first)
        store.add_message("assistant", PICTURE_ANSWER, first, files=[picture])
        # 1.0.0 did not store that a picture was asked for, but the answer shows it.
        assert api.app.file_answers.sent_with(*store.asked(first, 0, "ارسم"))["mode"] == "image:square"
        with store.replacing(first, 0, "ارسم"):
            store.add_message("user", "هلا", first)
        assert store.last_files(first) == []
        assert store.files() == [picture]
        other = send("new_chat")[1]["conversation_id"]
        send("delete_chat", conversation_id=other)
        assert (home / "image.png").is_file()
        send("delete_chat", conversation_id=first)
        assert not home.exists()


def test_a_conversation_of_1_0_0_opens_and_can_be_edited(tmp_path):
    old = {"current_id": "c", "conversations": [{
        "id": "c", "title": "قديمة", "created_at": "2026-12-26T00:00:00+00:00", "updated_at": "2026-12-26T00:00:00+00:00",
        "messages": [
            {"role": "user", "content": "س", "timestamp": "2026-12-26T00:00:00+00:00"},
            {"role": "assistant", "content": "ج", "timestamp": "2026-12-26T00:00:00+00:00", "cut": True},
        ],
    }]}
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "conversations.json").write_text(json.dumps(old), encoding="utf-8")
    store = ConversationManager(tmp_path)
    assert store.get_conversation("c") == old["conversations"][0]
    with store.replacing("c", 0, "س"):
        store.add_message("user", "س2", "c")
    again = ConversationManager(tmp_path)
    again.show_version("c", 0, "س2", 0)
    kept = again.get_conversation("c")["messages"]
    assert kept[0].pop("versions")["at"] == 0
    assert kept == old["conversations"][0]["messages"]
    with pytest.raises(ConversationChanged):
        again.show_version("c", 0, "س", 2)
    assert len(again.get_conversation("c")["messages"]) == 2


def test_versions_do_not_go_too_deep_to_be_read_again(tmp_path):
    store = ConversationManager(tmp_path)
    chat = store.new_conversation()
    for number in range(30):
        store.add_message("user", str(number), chat)
    refused = None
    for number in reversed(range(30)):
        try:
            with store.replacing(chat, number, str(number)):
                store.add_message("user", "x", chat)
        except TooManyEdits:
            refused = number
            break
    assert refused == 9
    assert len(ConversationManager(tmp_path).get_conversation(chat)["messages"]) == 11


def test_going_back_does_not_make_versions_too_deep(tmp_path):
    store = ConversationManager(tmp_path)
    chat = store.new_conversation()
    for number in range(31):
        store.add_message("user", str(number), chat)
        with store.replacing(chat, number, str(number)):
            store.add_message("user", "x", chat)
    for number in reversed(range(11, 31)):
        store.show_version(chat, number, "x", 0)
    before = store.get_conversation(chat)
    with pytest.raises(TooManyEdits):
        store.show_version(chat, 10, "x", 0)
    assert store.get_conversation(chat) == before == ConversationManager(tmp_path).get_conversation(chat)


def test_versions_are_kept_as_the_phone_keeps_them(tmp_path):
    """The phone reads the same file (phone/store.rs)."""
    def tree(messages):
        return [
            [m["content"], m["versions"]["at"], [tree(other) for other in m["versions"]["others"]]] if "versions" in m else m["content"]
            for m in messages
        ]
    store = ConversationManager(tmp_path)
    chat = store.new_conversation()
    for step in json.loads((Path(__file__).parent / "data" / "chat_versions.json").read_text(encoding="utf-8")):
        with pytest.raises(ConversationChanged) if "refused" in step else nullcontext():
            if "show" in step:
                store.show_version(chat, *step["at"], step["show"])
            elif "ask" in step:
                with store.replacing(chat, *step["at"]) if "at" in step else nullcontext():
                    store.add_message("user", step["ask"], chat)
            else:
                store.add_message("assistant", step["answer"], chat)
        if "after" in step:
            assert tree(store._find_conversation(chat)["messages"]) == step["after"], step


def test_an_edit_that_was_stopped_while_it_waited_is_still_stored(tmp_path):
    """The screen shows it in its place, so the next message must go behind it."""
    api, _, _ = _protected_api(tmp_path, "A1", "A2")
    def ask(**params):
        return api.dispatch({"method": "chat_stream", "params": {"session_id": "s", "conversation_id": chat, **params}})

    chat = api.dispatch({"method": "new_chat", "params": {"session_id": "s"}})["conversation_id"]
    for message in ("Q1", "Q2"):
        list(ask(message=message))
    stream = ask(message="Q1b", edit=_edit(0, "Q1"))
    lock = next(iter(api._session_chat_locks.values()))
    with lock:
        waiting = threading.Thread(target=lambda: list(stream))
        waiting.start()
        stream.turn.stop()
    waiting.join(10)
    kept = api.app.conversations.get_conversation(chat)["messages"]
    assert [message["content"] for message in kept] == ["Q1b"]
    assert kept[0]["versions"]["at"] == 1
    assert [message["content"] for message in kept[0]["versions"]["others"][0]] == ["Q1", "A1", "Q2", "A2"]


def test_a_conversation_gets_the_name_that_the_user_gives_it(tmp_path):
    api, _, _ = _protected_api(tmp_path, "A1", "A2")
    with client(api) as send:
        send("chat_stream", message="Q1")
        before = send("conversations")[1]["conversations"][0]
        assert send("rename_chat", conversation_id=before["id"], title="  خطة\n السفر ")[0] == 200
        send("chat_stream", message="Q2")
        assert send("conversations")[1]["conversations"][0]["title"] == "خطة السفر"
        for bad in ("  ", "س" * 101, 5):
            assert send("rename_chat", conversation_id=before["id"], title=bad)[1]["code"] == "invalid_request"
        assert send("rename_chat", conversation_id=before["id"], title="x", session_id="other")[0] == 403
        assert send("show_version", conversation_id=before["id"], version=0, session_id="other", **_edit(0, "Q1"))[0] == 403
    assert _history(api)[0] == ("user", "Q1")
