from pathlib import Path
from unittest.mock import Mock

from app.core.model_manager import ModelManager
from app.core.models import AIResponse, ModelInfo
from app.core.model_system.runtime import ModelRuntime


class _Provider:
    def __init__(self):
        self.models = []
        self.loaded = []
        self.unloaded = []
        self.removed = []

    def list_models(self):
        return list(self.models)

    def health(self):
        return True

    def load(self, model_id):
        self.loaded.append(model_id)
        for model in self.models:
            if model.id == model_id:
                model.status = "running"

    def unload(self, model_id):
        self.unloaded.append(model_id)
        for model in self.models:
            if model.id == model_id:
                model.status = "idle"

    def generate(self, request, model_id):
        return AIResponse("OK", model_id, "provider")

    def remove_model(self, model_id):
        self.removed.append(model_id)
        self.models = [m for m in self.models if m.id != model_id]


class _Runtime(ModelRuntime):
    runtime_id = "fmt"
    supported_formats = frozenset({"gguf"})

    def __init__(self):
        self.loaded = []
        self.unloaded = []

    def can_handle(self, model):
        return self.supports_format(model.metadata.get("model_format", ""))

    def list_models(self):
        return []

    def health(self):
        return True

    def load(self, model_id):
        self.loaded.append(model_id)

    def unload(self, model_id):
        self.unloaded.append(model_id)

    def generate(self, request, model_id):
        return AIResponse("runtime", model_id, "runtime")


def _model(provider="owner", runtime="fmt"):
    return ModelInfo(
        id="model:test",
        name="Lifecycle",
        provider=provider,
        kind="local",
        status="idle",
        capabilities=["chat"],
        runtime=runtime,
        metadata={"model_format": "gguf"},
    )


def test_provider_ownership_wins_over_declared_runtime(tmp_path: Path):
    manager = ModelManager(tmp_path)
    owner = _Provider()
    runtime = _Runtime()
    owner.models = [_model()]
    manager.providers["owner"] = owner
    manager.register_runtime("fmt", runtime)
    assert manager.provider_for("model:test") is owner


def test_runtime_fallback_is_used_only_when_provider_is_absent(tmp_path: Path):
    manager = ModelManager(tmp_path)
    runtime = _Runtime()
    model = _model(provider="missing")
    manager.register_model(model)
    manager.register_runtime("fmt", runtime)
    assert manager.provider_for(model.id) is runtime


def test_load_unload_round_trip_updates_lifecycle(tmp_path: Path):
    manager = ModelManager(tmp_path)
    provider = _Provider()
    provider.models = [_model()]
    manager.providers["owner"] = provider
    manager.refresh()
    loaded = manager.load("model:test")
    assert loaded.status == "running"
    assert provider.loaded == ["model:test"]
    unloaded = manager.unload("model:test")
    assert unloaded.status == "idle"
    assert provider.unloaded == ["model:test"]


def test_remove_clears_main_model_and_registry(tmp_path: Path):
    manager = ModelManager(tmp_path)
    provider = _Provider()
    provider.models = [_model()]
    manager.providers["owner"] = provider
    manager.refresh()
    manager.set_main_model("model:test")
    manager.remove_model("model:test")
    assert manager.main_model_id is None
    assert "model:test" not in manager.models
    assert "model:test" not in manager.registry.models
    assert provider.removed == ["model:test"]


def test_set_main_model_rejects_non_chat_model(tmp_path: Path):
    manager = ModelManager(tmp_path)
    provider = _Provider()
    model = _model()
    model.capabilities = ["vision"]
    provider.models = [model]
    manager.providers["owner"] = provider
    manager.refresh()

    import pytest
    with pytest.raises(ValueError, match="must provide chat"):
        manager.set_main_model(model.id)


def test_refresh_preserves_selected_main_model_when_provider_inventory_is_stable(tmp_path: Path):
    manager = ModelManager(tmp_path)
    provider = _Provider()
    provider.models = [_model()]
    manager.providers["owner"] = provider
    manager.refresh()
    manager.set_main_model("model:test", persist=True)
    manager.refresh()
    assert manager.main_model_id == "model:test"
    assert manager.main_model() is not None


def test_running_inventory_filters_unloaded_models(tmp_path: Path):
    manager = ModelManager(tmp_path)
    provider = _Provider()
    idle = _model()
    running = _model()
    running.id = "model:running"
    running.status = "running"
    provider.models = [idle, running]
    manager.providers["owner"] = provider
    manager.refresh()
    assert [m.id for m in manager.running()] == ["model:running"]


def test_status_prefers_owner_provider_state(tmp_path: Path):
    manager = ModelManager(tmp_path)
    owner = _Provider()
    owner.models = [_model()]
    manager.providers["owner"] = owner
    manager.refresh()
    assert manager.status("model:test") == "idle"
    owner.load("model:test")
    assert manager.status("model:test") == "running"


def test_remove_failure_does_not_clear_running_state_or_main_selection(tmp_path: Path):
    manager = ModelManager(tmp_path)
    model = _model()
    model.status = "running"
    provider = _Provider()
    provider.models = [model]
    manager.providers["owner"] = provider
    manager.refresh()
    manager.set_main_model(model.id)

    original_remove = provider.remove_model
    provider.remove_model = lambda model_id: (_ for _ in ()).throw(RuntimeError("remove failed"))
    import pytest
    with pytest.raises(RuntimeError, match="remove failed"):
        manager.remove_model(model.id)
    assert manager.main_model_id == model.id
    assert manager.get(model.id).status == "running"
    provider.remove_model = original_remove


def test_unload_updates_registry_after_success(tmp_path: Path):
    manager = ModelManager(tmp_path)
    provider = _Provider()
    provider.models = [_model()]
    manager.providers["owner"] = provider
    manager.refresh()
    manager.load("model:test")
    manager.unload("model:test")
    assert manager.registry.get("model:test").status == "idle"
    assert manager.status("model:test") == "idle"


def test_unload_calls_runtime_memory_cleanup(tmp_path: Path, monkeypatch):
    manager = ModelManager(tmp_path)
    provider = _Provider()
    provider.models = [_model()]
    cleanup = Mock()
    provider.cleanup_runtime_memory = cleanup
    manager.providers["owner"] = provider
    manager.refresh()
    collect = Mock()
    monkeypatch.setattr("app.core.model_manager.gc.collect", collect)
    module = Mock()
    module.cuda.is_available.return_value = True
    monkeypatch.setattr("app.core.model_manager.importlib.import_module", lambda name: module if name == "torch" else __import__(name))

    manager.unload("model:test")

    cleanup.assert_called_once_with()
    collect.assert_called_once_with()
    module.cuda.empty_cache.assert_called_once_with()


def test_runtime_registry_selection_prefers_declared_runtime(tmp_path: Path):
    manager = ModelManager(tmp_path)
    runtime = _Runtime()
    manager.register_runtime("fmt", runtime)
    model = _model(provider="missing", runtime="fmt")
    manager.register_model(model)
    assert manager.runtime_for(model.id) is runtime
