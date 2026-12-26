"""An Ollama model that runs on Ollama's servers is used only when the user picks it."""
import pytest

from app.core.brain import MainAI, NoChatModel
from app.core.delegation import DelegationHub
from app.core.model_manager import ModelManager
from app.core.router import AIRouter
from app.providers.local_runtime import LocalRuntimeProvider


def _ollama(monkeypatch, tags):
    provider = LocalRuntimeProvider(base_url="http://127.0.0.1:11434")
    monkeypatch.setattr(provider, "health", lambda: True)
    monkeypatch.setattr(provider, "_running_details", dict)
    monkeypatch.setattr(provider, "_show_model", lambda name: {"capabilities": ["completion", "vision"]})
    monkeypatch.setattr(provider, "_request", lambda *a, **k: {"models": tags})
    return provider


CLOUD = [
    {"name": "a-big:latest", "remote_host": "https://ollama.com:443", "remote_model": "big"},
    {"name": "a-big:120b-cloud"},
    {"name": "a-big:cloud"},
]


def _brain(tmp_path, provider):
    manager = ModelManager(tmp_path)
    manager.register_provider("local-runtime", provider)
    manager.refresh()
    hub = DelegationHub(manager, lambda *a, **k: "", lambda q: [])
    return MainAI(manager, AIRouter(manager), hub), manager, hub


def test_only_the_user_picks_a_cloud_model(tmp_path, monkeypatch):
    brain, manager, hub = _brain(tmp_path, _ollama(monkeypatch, [*CLOUD, {"name": "small:latest"}]))
    assert [(model.name, model.cloud) for model in manager.installed()] == [
        ("a-big:120b-cloud", True), ("a-big:cloud", True), ("a-big:latest", True), ("small:latest • Local", False),
    ]
    assert brain.resolve_main_model() == "local:small:latest"
    assert [model.id for model in hub.specialist_models("vision")] == ["local:small:latest"]
    brain.set_main_model("local:a-big:cloud")
    assert brain.resolve_main_model() == "local:a-big:cloud"


def test_without_another_model_none_is_used(tmp_path, monkeypatch):
    brain, _, _ = _brain(tmp_path, _ollama(monkeypatch, CLOUD))
    with pytest.raises(NoChatModel):
        brain.resolve_main_model()
