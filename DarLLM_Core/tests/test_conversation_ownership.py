import json
from pathlib import Path
import threading
import urllib.request
import urllib.error
import pytest
from app.core.errors import ChatBusy
from app.core_service.server import CoreAPI, CoreAPIRequestError, CoreHTTPServer, failure

ROOT = Path(__file__).resolve().parents[1]

def call(api, method, session, **params):
    return api.dispatch({"method": method, "params": {"session_id": session, **params}})

@pytest.fixture
def api(tmp_path):
    return CoreAPI(ROOT, data_dir=tmp_path)

@pytest.mark.parametrize("method", ["select_chat", "current_chat"])
@pytest.mark.parametrize("fresh", [False, True])
def test_foreign_conversation_denied_without_state_change(api, method, fresh):
    target = call(api, "new_chat", "a")["conversation_id"]
    if not fresh:
        call(api, "new_chat", "b")
    before = dict(api._session_conversations)
    persisted = (api.data_dir / "data/session_ownership.json").read_bytes()
    with pytest.raises(PermissionError):
        call(api, method, "b", conversation_id=target)
    assert api._session_conversations == before
    assert (api.data_dir / "data/session_ownership.json").read_bytes() == persisted

def test_listing_only_owned_and_no_default_claim(api):
    target = call(api, "new_chat", "a")["conversation_id"]
    api.app.session_id = target
    items = call(api, "conversations", "b")["conversations"]
    assert target not in {item["id"] for item in items}
    assert target not in api._session_owned_conversations.get("b", set())

@pytest.mark.parametrize("entry", ["current_chat", "conversations"])
def test_implicit_creation_persists_and_restart_recovers_owner(api, entry):
    call(api, entry, "a")
    target = call(api, "current_chat", "a")["conversation_id"]
    restored = CoreAPI(ROOT, data_dir=api.data_dir)
    assert call(restored, "current_chat", "a")["conversation_id"] == target
    assert target in {x["id"] for x in call(restored, "conversations", "a")["conversations"]}
    with pytest.raises(PermissionError):
        call(restored, "current_chat", "b", conversation_id=target)

def test_select_own_older_conversation_after_restart(api):
    first = call(api, "new_chat", "a")["conversation_id"]
    second = call(api, "new_chat", "a")["conversation_id"]
    restored = CoreAPI(ROOT, data_dir=api.data_dir)
    assert call(restored, "select_chat", "a", conversation_id=first)["conversation_id"] == first
    assert call(restored, "current_chat", "a", conversation_id=second)["conversation_id"] == second

@pytest.mark.parametrize("method", ["select_chat", "current_chat"])
def test_legacy_unowned_history_is_preserved_not_claimed(api, method):
    target = api.app.conversations.new_conversation()
    with pytest.raises(PermissionError):
        call(api, method, "new", conversation_id=target)
    assert api.app.conversations.get_conversation(target)["id"] == target

@pytest.mark.parametrize("raw", ["{bad", "[]", '{"a":"bad"}', '{"a":["same"],"b":["same"]}'])
@pytest.mark.parametrize("copy", ["whole", "damaged"])
def test_bad_ownership_is_kept_aside_and_the_user_keeps_the_conversations(api, raw, copy):
    target = call(api, "new_chat", "a")["conversation_id"]
    path = api.data_dir / "data/session_ownership.json"
    path.write_text(raw)
    if copy == "damaged":
        path.with_name("session_ownership.copy.json").write_text(raw)
    (api.data_dir / "ui_session.json").write_text('{"session_id": "a"}')
    for _ in range(2):  # Not only once.
        restored = CoreAPI(ROOT, data_dir=api.data_dir)
        assert [item["id"] for item in call(restored, "conversations", "a")["conversations"]] == [target]
        with pytest.raises(PermissionError):
            call(restored, "current_chat", "b", conversation_id=target)
    aside = path.parent.glob("session_ownership*corrupt-*.json")
    assert [item.read_text() for item in aside] == [raw] * (2 if copy == "damaged" else 1)


def test_bad_ownership_without_a_known_window_gives_nobody_the_conversations(api):
    target = call(api, "new_chat", "a")["conversation_id"]
    for name in ("session_ownership.json", "session_ownership.copy.json"):
        (api.data_dir / "data" / name).write_text("{bad")
    restored = CoreAPI(ROOT, data_dir=api.data_dir)
    assert target not in {item["id"] for item in call(restored, "conversations", "a")["conversations"]}
    assert restored.app.conversations.get_conversation(target)["id"] == target

def test_http_foreign_read_is_403(api):
    target = call(api, "new_chat", "a")["conversation_id"]
    server = CoreHTTPServer(("127.0.0.1", 0), api, "x"*48)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_port}/api",
            data=json.dumps({"method":"current_chat","params":{"session_id":"b","conversation_id":target}}).encode(),
            headers={"Authorization":"Bearer "+"x"*48},method="POST")
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(request, timeout=3)
        assert error.value.code == 403
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)

def test_ownership_save_failure_does_not_grant_access(api, monkeypatch):
    def fail():
        raise OSError("injected")
    monkeypatch.setattr(api, "_save_session_ownership", fail)
    with pytest.raises(OSError):
        call(api, "new_chat", "a")
    assert not api._session_owned_conversations.get("a")
    assert "a" not in api._session_conversations


@pytest.mark.parametrize("method", ["chat", "chat_stream"])
def test_chat_creation_owns_conversation_after_restart(api, monkeypatch, method):
    from app.core.models import AIResponse
    monkeypatch.setattr(api.app, "ensure_chat_model", lambda: "fake")
    monkeypatch.setattr(api.app, "chat", lambda *args, **kwargs: AIResponse(text="ok", model_id="fake", provider="fake"))
    monkeypatch.setattr(api.app, "chat_stream", lambda *args, **kwargs: iter(["ok"]))
    result = call(api, method, "a", message="hello")
    if method == "chat_stream":
        assert list(result) == ["ok"]
    target = call(api, "current_chat", "a")["conversation_id"]
    restored = CoreAPI(ROOT, data_dir=api.data_dir)
    assert call(restored, "current_chat", "a")["conversation_id"] == target

def test_message_goes_to_the_named_conversation_after_restart(api, monkeypatch):
    older = call(api, "new_chat", "a")["conversation_id"]
    call(api, "new_chat", "a")
    restarted = CoreAPI(ROOT, data_dir=api.data_dir)
    used = []
    monkeypatch.setattr(restarted.app, "ensure_chat_model", lambda: "fake")
    monkeypatch.setattr(restarted.app, "chat_stream", lambda *args, **kwargs: used.append(kwargs["conversation_id"]) or iter(["ok"]))
    call(restarted, "conversations", "a")  # The app lists them first, which selects the newest.
    assert list(call(restarted, "chat_stream", "a", message="hello", conversation_id=older)) == ["ok"]
    assert used == [older]
    assert call(restarted, "current_chat", "a")["conversation_id"] == older


def test_message_cannot_name_a_foreign_or_missing_conversation(api, monkeypatch):
    foreign = call(api, "new_chat", "a")["conversation_id"]
    monkeypatch.setattr(api.app, "ensure_chat_model", lambda: "fake")
    for wanted in (foreign, "missing"):
        with pytest.raises(PermissionError):
            call(api, "chat_stream", "b", message="hello", conversation_id=wanted)
    for wanted in ("", 5, "x" * 129):
        with pytest.raises(CoreAPIRequestError):
            call(api, "chat_stream", "a", message="hello", conversation_id=wanted)


def test_deleted_current_gets_owned_replacement(api):
    target = call(api, "new_chat", "a")["conversation_id"]
    api.app.conversations.select(target)
    api.app.conversations.delete(target)
    replacement = call(api, "current_chat", "a")["conversation_id"]
    assert replacement != target
    restored = CoreAPI(ROOT, data_dir=api.data_dir)
    assert call(restored, "current_chat", "a")["conversation_id"] == replacement

def test_missing_ownership_does_not_claim_existing_history(api):
    target = call(api, "new_chat", "a")["conversation_id"]
    (api.data_dir / "data/session_ownership.json").unlink()
    (api.data_dir / "data/session_ownership.copy.json").unlink()
    restored = CoreAPI(ROOT, data_dir=api.data_dir)
    assert target not in {x["id"] for x in call(restored, "conversations", "a")["conversations"]}
    assert restored.app.conversations.get_conversation(target)["id"] == target

def test_concurrent_foreign_selections_never_grant_ownership(api):
    from concurrent.futures import ThreadPoolExecutor
    target = call(api, "new_chat", "a")["conversation_id"]
    def attempt(index):
        with pytest.raises(PermissionError):
            call(api, "select_chat", f"foreign-{index}", conversation_id=target)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(attempt, range(8)))
    assert set(api._session_owned_conversations) == {"a"}


@pytest.mark.parametrize("method", ["new_chat", "current_chat", "conversations", "select_chat"])
def test_session_limit_preserves_ownership_state(api, method):
    from app.core_service.server import CoreAPILimitError
    own = call(api, "new_chat", "a")["conversation_id"]
    call(api, "new_chat", "b")
    restored = CoreAPI(ROOT, data_dir=api.data_dir)
    restored.MAX_SESSIONS = 1
    call(restored, "current_chat", "b")
    before = (api.data_dir / "data/session_ownership.json").read_bytes()
    params = {"conversation_id": own} if method == "select_chat" else {}
    with pytest.raises(CoreAPILimitError):
        call(restored, method, "a", **params)
    assert "a" not in restored._session_conversations
    assert (api.data_dir / "data/session_ownership.json").read_bytes() == before


# Deleting a conversation


def sent_file(api, name):
    path = api.app.path_policy.workspace / "attachments" / name / f"{name}.txt"
    path.parent.mkdir(parents=True)
    path.write_text("x", encoding="utf-8")
    return path


def test_a_deleted_conversation_is_gone_with_the_files_that_only_it_had(api):
    first, second = (call(api, "new_chat", "a")["conversation_id"] for _ in range(2))
    own, shared = sent_file(api, "own"), sent_file(api, "shared")
    outside = api.data_dir / "outside.txt"
    outside.write_text("mine", encoding="utf-8")
    kept = [api.app.file_answers.stored(path) for path in (own, shared)]
    book = api.app.conversations
    book.add_message("user", "x", conversation_id=first, files=[*kept, {"name": "outside.txt", "path": str(outside)}])
    book.add_message("user", "y", conversation_id=second, files=[kept[1]])

    with pytest.raises(PermissionError):
        call(api, "delete_chat", "b", conversation_id=first)
    call(api, "delete_chat", "a", conversation_id=first)
    assert not own.parent.exists() and shared.is_file() and outside.is_file()
    assert [item["id"] for item in call(api, "conversations", "a")["conversations"]] == [second]
    with pytest.raises(PermissionError):
        call(api, "current_chat", "a", conversation_id=first)
    restored = CoreAPI(ROOT, data_dir=api.data_dir)
    assert first not in {item["id"] for item in call(restored, "conversations", "a")["conversations"]}
    call(api, "delete_chat", "a", conversation_id=second)
    assert not shared.exists()


def test_a_conversation_that_is_being_answered_is_not_deleted(api):
    target = call(api, "new_chat", "a")["conversation_id"]
    lock = api._session_chat_locks.setdefault("a", threading.Lock())
    with lock, pytest.raises(ChatBusy):
        call(api, "delete_chat", "a", conversation_id=target)
    assert failure(ChatBusy("x"))[1]["code"] == "chat_busy"
    call(api, "delete_chat", "a", conversation_id=target)


@pytest.mark.parametrize("wrong", [None, "", 7, "x" * 200])
def test_a_deletion_names_its_conversation(api, wrong):
    with pytest.raises(CoreAPIRequestError):
        call(api, "delete_chat", "a", conversation_id=wrong)
