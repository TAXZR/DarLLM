"""The built-in engine with the real llama-server and a tiny model.

These tests skip themselves where the engine is not installed
(scripts/get_llama_cpp.py installs it).
"""
import json
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from app.core.config import get_config
from app.core.errors import ModelLoadFailed, RuntimeUnavailable, VisionUnavailable
from app.core.model_manager import ModelManager
from app.core.model_system.gguf_library import ModelFolder
from app.core.models import AIRequest, ModelInfo
from app.core.orchestrator import Orchestrator
from app.core.token_budget import PromptTooLong
from app.core.turn import Turn, TurnStopped
from app.providers import llama_server
from app.providers.llama_cpp import LlamaCppProvider, _messages, _picture, _stream
from app.providers.llama_server import LlamaServer
from tiny_gguf import tiny_model, write_gguf

CORE = Path(__file__).resolve().parents[1]
ENGINES = CORE.parent / "Engines"
EXECUTABLE = ENGINES / "llama.cpp" / ("llama-server.exe" if sys.platform == "win32" else "llama-server")
real = pytest.mark.skipif(not EXECUTABLE.is_file(), reason="the built-in engine is not installed")


@pytest.fixture(autouse=True)
def _short_answers(monkeypatch):
    monkeypatch.setenv("DARLLM_MODEL_MAX_OUTPUT_TOKENS", "24")


@pytest.fixture
def long_answers(_short_answers, monkeypatch):
    monkeypatch.setenv("DARLLM_MODEL_MAX_OUTPUT_TOKENS", "1500")


@pytest.fixture
def server():
    server = LlamaServer(EXECUTABLE, cache_mb=0)
    yield server
    server.stop()


@pytest.fixture
def engine(tmp_path, server):
    tiny_model(tmp_path / "a.gguf")
    tiny_model(tmp_path / "b.gguf", context=1024)
    provider = LlamaCppProvider(server, [ModelFolder(tmp_path)])
    provider.list_models()
    return provider


def _process(server):
    return server._current.process


@real
def test_it_answers_and_says_when_the_answer_was_cut(engine):
    # Random letters sometimes end by themselves, so it is asked again when they do.
    for _ in range(10):
        turn = Turn()
        request = AIRequest("hi", metadata={"turn": turn, "system_context": "Be brief."})
        text = "".join(engine.generate_stream(request, "gguf:a"))
        if turn.cut:
            break
    assert text and turn.cut
    assert engine.status("gguf:a") == "running" and engine.status("gguf:b") == "idle"
    assert engine.generate(AIRequest("hi"), "gguf:a").text


@real
def test_one_model_at_a_time_and_unload_frees_it(engine, server):
    engine.load("gguf:a")
    first = _process(server)
    engine.load("gguf:a")
    assert _process(server) is first
    engine.load("gguf:b")
    assert first.poll() is not None and engine.status("gguf:b") == "running"
    engine.unload("gguf:a")
    assert engine.status("gguf:b") == "running"
    second = _process(server)
    engine.unload("gguf:b")
    assert second.poll() is not None and engine.status("gguf:b") == "idle"


@real
def test_a_long_prompt_is_refused_before_the_first_word(engine):
    with pytest.raises(PromptTooLong):
        next(engine.generate_stream(AIRequest("word " * 3000), "gguf:b"))


@real
def test_a_stop_ends_the_answer_and_the_engine_stays(engine, server, long_answers):
    turn = Turn()
    stream = engine.generate_stream(AIRequest("hi", metadata={"turn": turn}), "gguf:a")
    next(stream)
    turn.stop()
    with pytest.raises(TurnStopped):
        list(stream)
    assert _process(server).poll() is None


@real
def test_a_different_model_waits_for_the_answer_in_progress(engine):
    stream = engine.generate_stream(AIRequest("hi"), "gguf:a")
    next(stream)
    turn, result = Turn(), []

    def other():
        try:
            list(engine.generate_stream(AIRequest("hi", metadata={"turn": turn}), "gguf:b"))
            result.append("answered")
        except TurnStopped:
            result.append("stopped")

    waiting = threading.Thread(target=other)
    waiting.start()
    time.sleep(0.5)
    assert not result and engine.status("gguf:a") == "running"
    turn.stop()  # A stop also works while waiting for a turn.
    waiting.join(timeout=5)
    assert result == ["stopped"]
    turn, result[:] = Turn(), []
    waiting = threading.Thread(target=other)
    waiting.start()
    stream.close()
    waiting.join(timeout=30)
    assert result == ["answered"]


@real
def test_the_memory_is_freed_after_a_while_without_work(tmp_path):
    tiny_model(tmp_path / "a.gguf")
    server = LlamaServer(EXECUTABLE, idle_seconds=0.5, cache_mb=0)
    engine = LlamaCppProvider(server, [ModelFolder(tmp_path)])
    try:
        engine.load("gguf:a")
        process = _process(server)
        deadline = time.monotonic() + 10
        while process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.1)
        assert process.poll() is not None
        assert engine.generate(AIRequest("hi"), "gguf:a").text
    finally:
        server.stop()


@real
def test_a_crash_is_reported_and_the_next_question_works(engine, server, long_answers):
    stream = engine.generate_stream(AIRequest("hi"), "gguf:a")
    next(stream)
    _process(server).kill()
    with pytest.raises(RuntimeError, match="stopped while answering"):
        list(stream)
    assert next(engine.generate_stream(AIRequest("hi"), "gguf:a"))


@real
def test_a_server_that_only_looks_alive_is_replaced(engine, server, monkeypatch):
    engine.load("gguf:a")
    dead = server._current
    dead.process.kill()
    dead.process.wait()
    # Windows reports a killed process as alive for some milliseconds.
    monkeypatch.setattr(dead.process, "poll", lambda: None)
    monkeypatch.setattr(dead.process, "terminate", lambda: None)
    with pytest.raises(RuntimeError, match="stopped while answering"):
        engine.generate(AIRequest("hi"), "gguf:a")
    assert engine.generate(AIRequest("hi"), "gguf:a").text


@real
def test_a_graphics_card_that_fails_does_not_stop_the_answer(engine, monkeypatch):
    start, commands = subprocess.Popen, []

    def popen(command, **options):
        commands.append(command)
        if "none" not in command:
            command = [sys.executable, "-c", "raise SystemExit('vulkan failed')"]
        return start(command, **options)

    monkeypatch.setattr(llama_server.subprocess, "Popen", popen)
    assert engine.generate(AIRequest("hi"), "gguf:a").text
    assert len(commands) == 2


@real
def test_a_model_the_engine_does_not_know_is_an_error_with_a_reason(tmp_path, server):
    write_gguf(tmp_path / "new.gguf", {"general.architecture": "from-the-future"})
    engine = LlamaCppProvider(server, [ModelFolder(tmp_path)])
    with pytest.raises(ModelLoadFailed, match="from-the-future"):
        engine.load("gguf:new")


@real
def test_the_server_is_closed_to_other_programs(engine, server):
    import urllib.error
    import urllib.request

    engine.load("gguf:a")
    assert server._current.key not in " ".join(map(str, _process(server).args))
    with pytest.raises(urllib.error.HTTPError) as refused:
        urllib.request.urlopen(urllib.request.Request(f"{server._current.url}/v1/chat/completions", data=b"{}"))
    assert refused.value.code == 401


@real
def test_the_whole_app_answers_without_ollama(tmp_path, monkeypatch):
    monkeypatch.setenv("DARLLM_ENGINES_DIR", str(ENGINES))
    monkeypatch.setenv("DARLLM_MODELS_DIR", str(tmp_path / "models"))
    monkeypatch.setenv("DARLLM_LOCAL_RUNTIME_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("DARLLM_MODEL_CONTEXT_WINDOW", "16384")
    tiny_model(tmp_path / "models" / "chat.gguf", context=16384)
    prompt = tmp_path / "data" / "data" / "prompts" / "base_prompt.md"
    prompt.parent.mkdir(parents=True)
    prompt.write_text("Answer.", encoding="utf-8")
    app = Orchestrator(CORE, data_dir=tmp_path / "data")
    try:
        app.start()
        assert app.engine_status() == {"state": "ready", "model": "chat"}
        assert "".join(app.chat_stream("hi", conversation_id=app.new_chat()))
        # An imported model goes through the same engine.
        big = tiny_model(tmp_path / "import.gguf", context=16384, **{"general.description": "x" * 1_100_000})
        manager = app.model_manager.package_manager
        record = manager.add_model_file(big)
        assert manager.install(record["id"], validate_runtime=True)["runtime_validated"]
        app.refresh_models()
        model = app.model(f"package:{record['id']}")
        assert model.provider == "package-local" and model.metadata["context_window"] == 16384
        app.set_main_model(model.id)
        assert "".join(app.chat_stream("hi", conversation_id=app.new_chat()))
        process = _process(app.llama_server)
        app.model_manager.remove_model(model.id)
        assert process.poll() is not None
        assert not list((tmp_path / "data" / "data" / "model_packages").rglob("*.gguf"))
        app.model_manager.load("gguf:chat")
        process = _process(app.llama_server)
    finally:
        app.shutdown()
    assert process.poll() is not None


# Without the engine.


def test_a_missing_engine_is_unavailable(tmp_path):
    tiny_model(tmp_path / "a.gguf")
    engine = LlamaCppProvider(LlamaServer(tmp_path / "none"), [ModelFolder(tmp_path)])
    assert engine.health() is False
    for action in (engine.list_models, lambda: engine.load("gguf:a")):
        with pytest.raises(RuntimeUnavailable):
            action()


def test_only_files_in_the_models_folder_are_deleted(tmp_path):
    path = tiny_model(tmp_path / "a.gguf")
    engine = LlamaCppProvider(LlamaServer(tmp_path / "none"), [ModelFolder(tmp_path)])
    engine.remove_model("gguf:a")
    assert not path.exists()
    with pytest.raises(RuntimeError):
        engine.remove_model("gguf:a")


def test_an_image_needs_a_model_that_sees(tmp_path):
    tiny_model(tmp_path / "a.gguf")
    engine = LlamaCppProvider(LlamaServer(tmp_path / "none"), [ModelFolder(tmp_path)])
    with pytest.raises(VisionUnavailable):
        next(engine.generate_stream(AIRequest("what?", ["x.png"]), "gguf:a"))


def test_messages_always_take_turns_and_start_with_the_user(tmp_path):
    history = [("assistant", "a"), ("user", "b"), ("user", "c")]
    request = AIRequest("x", metadata={
        "chat_messages": [{"role": role, "content": text} for role, text in history], "system_context": "s",
    })
    assert _messages(request, []) == [
        {"role": "system", "content": "s"}, {"role": "user", "content": "…"},
        {"role": "assistant", "content": "a"}, {"role": "user", "content": "b\n\nc"},
    ]
    image = tmp_path / "x.webp"
    pytest.importorskip("PIL.Image").new("RGB", (4, 4), "red").save(image)
    assert _picture(image).startswith("data:image/png;base64,")
    assert _messages(request, [image])[-1]["content"][-1] == {"type": "text", "text": "b\n\nc"}


def test_the_same_model_answers_while_the_chosen_engine_is_closed(tmp_path):
    manager = ModelManager(tmp_path)
    ollama = ModelInfo("local:m", "m", "ollama", "local", capabilities=["chat"], status="idle")
    built_in = ModelInfo("gguf:ollama/m", "m", "new", "local", capabilities=["chat"], status="idle",
                         metadata={"same_as": "local:m"})
    manager.models = {ollama.id: ollama, built_in.id: built_in}
    manager.note_health({"ollama": True, "new": True})
    assert manager.available_twin(ollama) is ollama
    manager.note_health({"ollama": False, "new": True})
    assert manager.available_twin(ollama) is built_in
    manager.note_health({"ollama": True, "new": False})
    assert manager.available_twin(ollama) is ollama and manager.available_twin(built_in) is ollama


def test_the_first_question_after_ollama_closes_is_answered(tmp_path):
    from test_engine_boundary import Engine, _app

    ollama = Engine(models=[ModelInfo("local:m", "m", "new", "local", capabilities=["chat"], status="idle")])
    app = _app(tmp_path, ollama)
    twin = ModelInfo("gguf:ollama/m", "m", "built-in", "local", capabilities=["chat"], status="idle",
                     metadata={"same_as": "local:m"})
    app.model_manager.register_provider("built-in", Engine("hello", models=[twin]), refresh=False)
    app.refresh_models()
    app.set_main_model("local:m")
    ollama.open = False
    assert "".join(app.chat_stream("hi", conversation_id=app.new_chat())) == "hello"
    assert app.model_manager.main_model_id == "local:m"  # The user's choice stays.


def test_engine_settings_come_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.delenv("DARLLM_MODELS_DIR")
    monkeypatch.delenv("DARLLM_ENGINES_DIR")
    core = tmp_path / "DarLLM_Core"
    assert get_config().models_dir(core) == tmp_path / "Models" / "gguf"
    assert get_config().llama_server(core).parent == tmp_path / "Engines" / "llama.cpp"


@pytest.mark.parametrize("reason, cut", [("length", True), ("stop", False)])
def test_only_an_answer_that_reached_its_limit_is_cut(reason, cut):
    """Without the engine, whose random letters end whenever they like."""

    class Endpoint(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.end_headers()
            for choice in ({"delta": {"content": "hi"}}, {"delta": {}, "finish_reason": reason}):
                self.wfile.write(f"data: {json.dumps({'choices': [choice]})}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as fake:
        threading.Thread(target=fake.serve_forever, daemon=True).start()
        turn = Turn()
        assert "".join(_stream(f"http://127.0.0.1:{fake.server_port}", "key", {}, turn, None)) == "hi"
        fake.shutdown()
    assert turn.cut is cut
