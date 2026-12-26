from pathlib import Path

import pytest

from app.core.model_manager import ModelManager
from app.core.models import AIResponse, ModelInfo
from app.core.model_system.runtime import ModelRuntime


class _FailingProvider:
    def __init__(self, model):
        self.models = [model]
        self.fail_load = False
        self.fail_unload = False
        self.fail_remove = False

    def list_models(self):
        return list(self.models)

    def health(self):
        return True

    def load(self, model_id):
        if self.fail_load:
            raise RuntimeError("load failed")
        self.models[0].status = "running"

    def unload(self, model_id):
        if self.fail_unload:
            raise RuntimeError("unload failed")
        self.models[0].status = "idle"

    def status(self, model_id):
        return self.models[0].status

    def generate(self, request, model_id):
        return AIResponse("OK", model_id, "owner")

    def remove_model(self, model_id):
        if self.fail_remove:
            raise RuntimeError("remove failed")
        self.models = []


def _model(provider="owner"):
    return ModelInfo(
        id="model:test",
        name="Lifecycle Failure",
        provider=provider,
        kind="local",
        status="idle",
        capabilities=["chat"],
        runtime=None,
        metadata={},
    )


def test_load_failure_does_not_mark_model_running(tmp_path: Path):
    manager = ModelManager(tmp_path)
    model = _model()
    provider = _FailingProvider(model)
    provider.fail_load = True
    manager.providers["owner"] = provider
    manager.refresh()
    with pytest.raises(RuntimeError, match="load failed"):
        manager.load(model.id)
    assert manager.get(model.id).status == "idle"
    assert manager.registry.get(model.id).status == "idle"


def test_unload_failure_does_not_mark_model_idle(tmp_path: Path):
    manager = ModelManager(tmp_path)
    model = _model()
    model.status = "running"
    provider = _FailingProvider(model)
    provider.fail_unload = True
    manager.providers["owner"] = provider
    manager.refresh()
    with pytest.raises(RuntimeError, match="unload failed"):
        manager.unload(model.id)
    assert manager.get(model.id).status == "running"
    assert manager.registry.get(model.id).status == "running"


def test_remove_failure_preserves_registry_and_main_model(tmp_path: Path):
    manager = ModelManager(tmp_path)
    model = _model()
    provider = _FailingProvider(model)
    provider.fail_remove = True
    manager.providers["owner"] = provider
    manager.refresh()
    manager.set_main_model(model.id)
    with pytest.raises(RuntimeError, match="remove failed"):
        manager.remove_model(model.id)
    assert manager.main_model_id == model.id
    assert model.id in manager.models
    assert model.id in manager.registry.models


def test_runtime_fallback_is_not_used_when_declared_owner_exists(tmp_path: Path):
    class _Runtime(ModelRuntime):
        runtime_id = "fmt"
        supported_formats = frozenset({"gguf"})

        def can_handle(self, model):
            return True

        def list_models(self):
            return []

        def health(self):
            return True

        def load(self, model_id):
            raise AssertionError("runtime load should not be called")

        def unload(self, model_id):
            raise AssertionError("runtime unload should not be called")

        def generate(self, request, model_id):
            return AIResponse("RUNTIME", model_id, "fmt")

    manager = ModelManager(tmp_path)
    model = _model()
    model.runtime = "fmt"
    provider = _FailingProvider(model)
    manager.providers["owner"] = provider
    manager.register_runtime("fmt", _Runtime())
    manager.refresh()
    assert manager.provider_for(model.id) is provider
