"""Core must work the same with any engine, not only the first one."""
import pytest

from app.core.config import CoreConfig
from app.core.errors import NoChatModel, RuntimeUnavailable
from app.core.models import ModelInfo
from app.core.model_system.package_local_runtime import PackageLocalRuntime
from app.providers.local_runtime import LocalRuntimeProvider
from test_review_critical_high import ScriptedProvider, _orchestrator


class Engine(ScriptedProvider):
    """An engine that is not Ollama, with the models it is given."""

    def __init__(self, *replies, models=(), open=True):
        super().__init__(*replies)
        self.models, self.open = list(models), open

    def health(self):
        return self.open

    def list_models(self):
        if not self.open:
            raise RuntimeUnavailable("closed")
        return self.models

    def status(self, _model_id):
        return "idle"


def _model(name, *capabilities, **metadata):
    return ModelInfo(f"new:{name}", name, "new", "local", capabilities=list(capabilities), status="idle", metadata=metadata)


def _app(tmp_path, engine):
    app = _orchestrator(tmp_path, ScriptedProvider())
    manager = app.model_manager
    manager.providers.clear()
    manager.models.clear()
    manager.set_main_model(None)
    manager.register_provider("new", engine, refresh=False)
    app.refresh_models()
    return app


def test_the_status_is_about_any_engine(tmp_path):
    engine = Engine(models=[_model("tiny", "chat")])
    app = _app(tmp_path, engine)
    assert app.engine_status() == {"state": "ready", "model": "tiny"}
    engine.open = False
    assert app.engine_status()["state"] == "no_engine"


def test_a_model_that_only_makes_embeddings_is_not_asked_to_chat(tmp_path):
    app = _app(tmp_path, Engine(models=[_model("vectors", "embedding")]))
    assert app.engine_status() == {"state": "no_model", "model": None}
    with pytest.raises(NoChatModel):
        app.ensure_chat_model()


def test_a_closed_engine_does_not_lose_its_models(tmp_path):
    engine = Engine(models=[_model("tiny", "chat")])
    app = _app(tmp_path, engine)
    engine.open = False
    app.refresh_models()
    assert "new:tiny" in app.model_manager.models
    engine.open, engine.models = True, []
    app.refresh_models()
    assert "new:tiny" not in app.model_manager.models


def test_the_prompt_fits_the_model_that_will_answer(tmp_path):
    engine = Engine("ok", models=[_model("tiny", "chat", context_window=4096)])
    app = _app(tmp_path, engine)
    assert app.model_manager.context_window("new:tiny") == 4096
    app.chat("word " * 20_000)
    request = engine.requests[-1]
    assert request.metadata["context_window"] == 4096
    # A word is at least one token, so the whole message could never fit.
    assert len(request.metadata["chat_messages"][-1]["content"].split()) < 4096


@pytest.mark.parametrize("window", [1024, 4096, 32768, 131072])
def test_the_shares_of_a_window_never_add_up_to_more(window):
    config = CoreConfig()
    parts = config.prompt_tokens(window), config.output_tokens(window), config.tool_result_tokens(window)
    assert min(parts) > 0 and sum(parts) <= window


def test_ollama_marks_embedding_models_and_reads_the_window():
    info = LocalRuntimeProvider()._model_info
    vectors = info("nomic-embed-text:latest", "idle", tag_data={}, running_data=None, show_data={})
    assert "chat" not in vectors.capabilities
    chat = info("a:1b", "idle", tag_data={}, running_data=None, show_data={"model_info": {"llama.context_length": 2048}})
    assert "chat" in chat.capabilities and chat.metadata["context_window"] == 2048


def test_installed_packages_are_not_reported_missing_when_the_engine_is_closed(tmp_path):
    app = _orchestrator(tmp_path, ScriptedProvider())
    runtime: PackageLocalRuntime = app.package_local_runtime
    runtime.health = lambda: False
    assert runtime.list_models() == []
    runtime.package_manager.packages["p"] = {"id": "p", "installed": True}
    with pytest.raises(RuntimeUnavailable):
        runtime.list_models()


def test_a_closed_engine_on_this_computer_is_known_at_once(monkeypatch):
    waits = []

    def refuse(address, timeout):
        waits.append(timeout)
        raise TimeoutError

    monkeypatch.setattr("app.providers.local_runtime.socket.create_connection", refuse)
    monkeypatch.setattr("urllib.request.urlopen", lambda *_, **__: pytest.fail("Windows would wait two seconds here."))
    assert not LocalRuntimeProvider("http://127.0.0.1:11434").health()
    assert waits[0] < 1
