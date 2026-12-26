from pathlib import Path
import json
import socket
import threading
import urllib.error
import urllib.request

import pytest

from app.core.errors import NoChatModel
from app.core.models import AIResponse
from app.core_service.server import CoreAPI, CoreHTTPServer
from app.main import main


def test_core_import_and_start_smoke():
    assert CoreAPI is not None
    assert main is not None


def _post_health(server: CoreHTTPServer, token: str | None):
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(
        f"http://127.0.0.1:{server.server_port}/api",
        data=json.dumps({"method": "health", "params": {}}).encode(),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=3) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            body = raw
        return exc.code, body


def test_core_http_auth_round_trip(tmp_path):
    api = CoreAPI(Path(__file__).resolve().parents[1], data_dir=tmp_path / "data")
    token = "x" * 48
    server = CoreHTTPServer(("127.0.0.1", 0), api, token)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        assert _post_health(server, None)[0] == 401
        status, body = _post_health(server, token)
        assert status == 200
        assert body == {"healthy": True}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert not thread.is_alive()


def test_core_api_search_files_uses_managed_workspace_and_limits(tmp_path):
    project_root = Path(__file__).resolve().parents[1]
    data_dir = tmp_path / "user-data"
    workspace = data_dir / "data" / "workspace"
    workspace.mkdir(parents=True)
    (workspace / "needle.txt").write_text("DarLLM search target", encoding="utf-8")
    api = CoreAPI(project_root, data_dir=data_dir)

    result = api.dispatch({
        "method": "search_files",
        "params": {"query": "search target", "max_results": 10},
    })["results"]
    assert len(result) == 1
    assert result[0]["name"] == "needle.txt"

    with pytest.raises(Exception):
        api.dispatch({
            "method": "search_files",
            "params": {"query": "needle", "root": str(tmp_path)},
        })
    with pytest.raises(Exception):
        api.dispatch({
            "method": "search_files",
            "params": {"query": "x" * 4097},
        })
    with pytest.raises(Exception):
        api.dispatch({
            "method": "search_files",
            "params": {"query": "needle", "max_results": 101},
        })


def test_core_api_initializes_base_prompt_for_custom_data_dir(tmp_path):
    project_root = Path(__file__).resolve().parents[1]
    api = CoreAPI(project_root, data_dir=tmp_path / "user-data")
    prompt = api.app.prompt_manager.path
    assert prompt.exists()
    assert prompt.read_text(encoding="utf-8").strip()


def test_core_api_conversation_crud_and_persistence(tmp_path):
    project_root = Path(__file__).resolve().parents[1]
    data_dir = tmp_path / "user-data"

    api = CoreAPI(project_root, data_dir=data_dir)
    first = api.dispatch({
        "method": "new_chat",
        "params": {"session_id": "test-session"},
    })["conversation_id"]
    second = api.dispatch({
        "method": "new_chat",
        "params": {"session_id": "test-session"},
    })["conversation_id"]

    assert first != second

    conversations = api.dispatch({
        "method": "conversations",
        "params": {"session_id": "test-session"},
    })["conversations"]
    assert len(conversations) >= 2
    assert any(item["id"] == second and item["current"] for item in conversations)

    # The start screen finds the user's subjects in the start of their last messages.
    for number in range(6):
        api.app.conversations.add_message("user", f"{number}" + "س" * 300, first)
        api.app.conversations.add_message("assistant", "رد", first)
    listed = api.dispatch({"method": "conversations", "params": {"session_id": "test-session"}})["conversations"]
    asked = {item["id"]: item["asked"] for item in listed}
    assert asked[second] == []
    assert [(text[0], len(text)) for text in asked[first]] == [(str(number), 200) for number in range(1, 6)]

    selected = api.dispatch({
        "method": "select_chat",
        "params": {"session_id": "test-session", "conversation_id": first},
    })["conversation_id"]
    assert selected == first

    current = api.dispatch({
        "method": "current_chat",
        "params": {"session_id": "test-session"},
    })
    assert current["conversation_id"] == first

    restored = CoreAPI(project_root, data_dir=data_dir)
    listed = restored.dispatch({
        "method": "conversations",
        "params": {"session_id": "test-session"},
    })["conversations"]
    assert {item["id"] for item in listed} >= {first, second}
    restored.dispatch({
        "method": "select_chat",
        "params": {"session_id": "test-session", "conversation_id": second},
    })
    current_restored = restored.dispatch({
        "method": "current_chat",
        "params": {"session_id": "test-session"},
    })
    assert current_restored["conversation_id"] == second


def test_chat_and_conversation_selection_are_isolated_between_sessions(tmp_path):
    project_root = Path(__file__).resolve().parents[1]
    api = CoreAPI(project_root, data_dir=tmp_path / "user-data")
    first = api.dispatch({"method": "new_chat", "params": {"session_id": "session-a"}})["conversation_id"]
    second = api.dispatch({"method": "new_chat", "params": {"session_id": "session-b"}})["conversation_id"]
    api.app.conversations.add_message("assistant", "CONVERSATION_A_MARKER", first)
    api.app.conversations.add_message("assistant", "CONVERSATION_B_MARKER", second)
    sentinel = api.app.conversations.new_conversation()
    first_entered = threading.Event()
    second_entered = threading.Event()
    release_first = threading.Event()
    release_second = threading.Event()
    observed = {}
    results = {}

    class BlockingBrain:
        def system_prompt(self):
            return "test system prompt"

        def clean_visible_text(self, text):
            return text

        def resolve_main_model(self):
            return "test"

        def run(self, request):
            messages = request.metadata["chat_messages"]
            marker = next(message["content"] for message in messages if "CONVERSATION_" in message["content"])
            observed[marker] = messages
            entered, release = (
                (first_entered, release_first) if marker == "CONVERSATION_A_MARKER"
                else (second_entered, release_second)
            )
            entered.set()
            assert release.wait(3)
            return AIResponse(text="ok", model_id="test", provider="test")

    api.app.brain = BlockingBrain()
    api.app.memory.prompt_context = lambda: ""

    def send(session_id):
        return api.dispatch({
            "method": "chat",
            "params": {"session_id": session_id, "message": "hello"},
        })

    first_thread = threading.Thread(target=lambda: results.setdefault("first", send("session-a")))
    second_thread = threading.Thread(target=lambda: results.setdefault("second", send("session-b")))
    first_thread.start()
    assert first_entered.wait(2)
    api.dispatch({
        "method": "select_chat",
        "params": {"session_id": "session-b", "conversation_id": second},
    })
    with pytest.raises(PermissionError):
        api.dispatch({
            "method": "select_chat",
            "params": {"session_id": "session-a", "conversation_id": second},
        })
    assert api.app.conversations.current_id() == sentinel
    second_thread.start()
    try:
        assert second_entered.wait(2), "a separate session must not wait for the first generation"
    finally:
        release_first.set()
        release_second.set()
        first_thread.join(3)
        second_thread.join(3)

    assert not first_thread.is_alive()
    assert not second_thread.is_alive()
    assert set(observed) == {"CONVERSATION_A_MARKER", "CONVERSATION_B_MARKER"}
    assert api.app.conversations.current_id() == sentinel
    assert any(item["content"] == "ok" for item in api.app.conversations.history(first))
    assert any(item["content"] == "ok" for item in api.app.conversations.history(second))
    assert api.dispatch({"method": "current_chat", "params": {"session_id": "session-a"}})["conversation_id"] == first
    assert api.dispatch({"method": "current_chat", "params": {"session_id": "session-b"}})["conversation_id"] == second


def test_core_api_returns_400_for_invalid_params_shape(tmp_path):
    project_root = Path(__file__).resolve().parents[1]
    api = CoreAPI(project_root, data_dir=tmp_path / "user-data")
    server = CoreHTTPServer(("127.0.0.1", 0), api, "test-token")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    request = urllib.request.Request(
        f"http://127.0.0.1:{server.server_port}/api",
        data=json.dumps({"method": "health", "params": []}).encode("utf-8"),
        headers={"Authorization": "Bearer test-token", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(request, timeout=2)
        assert error.value.code == 400
        assert json.loads(error.value.read())["code"] == "invalid_request"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_chat_fails_clearly_when_no_model_is_installed(tmp_path):
    project_root = Path(__file__).resolve().parents[1]
    api = CoreAPI(project_root, data_dir=tmp_path / "user-data")

    def no_model():
        raise NoChatModel("No installed chat model is available for Main AI.")

    api.app.brain.resolve_main_model = no_model

    with pytest.raises(NoChatModel, match="No AI model is installed"):
        api.app.ensure_chat_model()

    with pytest.raises(NoChatModel, match="No AI model is installed"):
        list(api.app.chat_stream("السلام عليكم"))


def test_core_api_chat_stream_rejects_no_model_before_opening_stream(tmp_path):
    project_root = Path(__file__).resolve().parents[1]
    api = CoreAPI(project_root, data_dir=tmp_path / "user-data")
    api.app.brain.resolve_main_model = lambda: (_ for _ in ()).throw(
        NoChatModel("No installed chat model is available for Main AI.")
    )

    with pytest.raises(NoChatModel, match="No AI model is installed"):
        api.dispatch({
            "method": "chat_stream",
            "params": {
                "session_id": "no-model",
                "message": "السلام عليكم",
            },
        })


def test_health_http_request_is_served_during_blocking_chat(tmp_path):
    api = CoreAPI(Path(__file__).resolve().parents[1], data_dir=tmp_path / "data")
    chat_entered = threading.Event()
    release_chat = threading.Event()

    def fake_chat(*args, **kwargs):
        chat_entered.set()
        assert release_chat.wait(3)
        return AIResponse(text="done", model_id="test", provider="test")

    api.app.chat = fake_chat
    server = CoreHTTPServer(("127.0.0.1", 0), api, "test-token")
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()

    def post(method):
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_port}/api",
            data=json.dumps({
                "method": method,
                "params": {"session_id": "health-chat-test", "message": "hello"} if method == "chat" else {},
            }).encode("utf-8"),
            headers={"Authorization": "Bearer test-token", "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=2) as response:
            return json.loads(response.read())

    chat_result = {}
    chat_thread = threading.Thread(target=lambda: chat_result.setdefault("value", post("chat")))
    chat_thread.start()
    try:
        assert chat_entered.wait(2)
        health = post("health")
        assert health["healthy"] is True
    finally:
        release_chat.set()
        chat_thread.join(timeout=2)
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=2)
    assert not chat_thread.is_alive()


def test_core_api_remove_model_operation_routes_to_remove_model(tmp_path):
    api = CoreAPI(Path(__file__).resolve().parents[1], data_dir=tmp_path / "data")
    removed = []
    api.app.model_manager.remove_model = lambda model_id: removed.append(model_id)

    result = api.dispatch({
        "method": "model_operation",
        "params": {"operation": "remove", "model_id": "package:test"},
    })

    assert result == {"ok": True}
    assert removed == ["package:test"]



def test_run_skill_rejects_oversized_arguments_before_execution(tmp_path):
    api = CoreAPI(Path(__file__).resolve().parents[1], data_dir=tmp_path / "data")
    called = []
    api.app.run_skill = lambda *args, **kwargs: called.append((args, kwargs))

    with pytest.raises(ValueError, match="size limit"):
        api.dispatch({
            "method": "run_skill",
            "params": {
                "skill_id": "safe-skill",
                "arguments": {"payload": "x" * api.MAX_SKILL_ARGUMENT_BYTES},
            },
        })

    assert called == []


def test_core_api_http_maps_excessive_json_nesting_to_400(tmp_path):
    api = CoreAPI(Path(__file__).resolve().parents[1], data_dir=tmp_path / "data")
    server = CoreHTTPServer(("127.0.0.1", 0), api, "test-token")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    nested = "[" * 1200 + "0" + "]" * 1200
    body = ('{"method":"health","params":' + nested + "}").encode("utf-8")
    request = urllib.request.Request(
        f"http://127.0.0.1:{server.server_port}/api",
        data=body,
        headers={"Authorization": "Bearer test-token", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(request, timeout=2)
        assert error.value.code == 400
        assert json.loads(error.value.read())["code"] == "invalid_request"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_core_api_http_times_out_on_incomplete_request_body(tmp_path):
    api = CoreAPI(Path(__file__).resolve().parents[1], data_dir=tmp_path / "data")
    server = CoreHTTPServer(("127.0.0.1", 0), api, "test-token")
    server.REQUEST_BODY_TIMEOUT_SECONDS = 0.05
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    client = socket.create_connection(("127.0.0.1", server.server_port), timeout=2)
    try:
        client.sendall(
            b"POST /api HTTP/1.1\r\nHost: localhost\r\n"
            b"Authorization: Bearer test-token\r\nContent-Length: 100\r\n\r\n{"
        )
        response = client.recv(1024)
        assert b"408" in response

    finally:
        client.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_core_api_rejects_unbounded_content_length_header(tmp_path):
    api = CoreAPI(Path(__file__).resolve().parents[1], data_dir=tmp_path / "data")
    server = CoreHTTPServer(("127.0.0.1", 0), api, "test-token")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    client = socket.create_connection(("127.0.0.1", server.server_port), timeout=2)
    try:
        client.sendall(
            b"POST /api HTTP/1.1\r\nHost: localhost\r\n"
            b"Authorization: Bearer test-token\r\nContent-Length: "
            + (b"9" * 5000)
            + b"\r\n\r\n"
        )
        response = client.recv(1024)
        assert b"400" in response

    finally:
        client.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)



def test_core_api_rejects_nul_paths_before_filesystem_operations(tmp_path):
    api = CoreAPI(Path(__file__).resolve().parents[1], data_dir=tmp_path / "data")
    bad_path = "bad" + chr(0) + ".gguf"
    called = []
    api.app.model_manager.package_manager.add_model_file = lambda path: called.append(path)

    with pytest.raises(ValueError, match="attachment paths"):
        api.dispatch({
            "method": "chat",
            "params": {"session_id": "nul-path-test", "message": "hello", "attachments": [bad_path]},
        })

    with pytest.raises(ValueError, match="model package path"):
        api.dispatch({"method": "add_and_install_model", "params": {"path": bad_path}})

    assert called == []