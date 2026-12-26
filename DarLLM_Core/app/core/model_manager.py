from __future__ import annotations

import gc
import importlib
import logging

logger = logging.getLogger(__name__)

from collections.abc import Iterable
from pathlib import Path

from app.core.config import get_config
from app.core.models import ModelInfo
from app.core.model_system.package_manager import ModelPackageManager
from app.core.model_system.registry import ModelRegistry
from app.core.model_system.runtime import ModelRuntime
from app.core.model_system.runtime_registry import RuntimeRegistry
from app.providers.base import AIProvider


class ModelManager:
    """Central model registry, discovery and lifecycle controller."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self.providers: dict[str, AIProvider] = {}
        self.runtime_registry = RuntimeRegistry()
        self.runtimes: dict[str, ModelRuntime] = {}
        self.models: dict[str, ModelInfo] = {}
        self.last_error: str | None = None
        self.unavailable: set[str] = set()  # Providers that did not answer the last refresh.

        if base_dir is None:
            base_dir = Path.cwd()

        self.registry = ModelRegistry(base_dir)
        self.package_manager = ModelPackageManager(base_dir)

        self.models = {
            model.id: model
            for model in self.registry.all()
        }

        self._sync_package_models()
        self.main_model_id: str | None = next(
            (
                model.id
                for model in self.models.values()
                if bool((model.metadata or {}).get("main_ai"))
            ),
            None,
        )
        if self.main_model_id:
            self.models[self.main_model_id].metadata["main_ai"] = True

    def _cleanup_stale_package_registry_records(
        self,
    ) -> None:
        """Remove records of packages that are gone."""
        package_ids = {
            str(package.get("id"))
            for package in self.package_manager.all()
            if package.get("id")
        }
        stale_ids = []
        for model_id in list(self.registry.models):
            if model_id.startswith("package:"):
                package_id = model_id.split(":", 1)[1]
                if package_id not in package_ids:
                    stale_ids.append(model_id)

        for model_id in stale_ids:
            self.registry.remove(model_id)

    def context_window(self, model_id: str) -> int:
        """Return how many tokens to use for a model: the configured size, or less if it holds less."""
        configured = get_config().model_context_window
        model = self.models.get(str(model_id))
        try:
            supported = int((model.metadata or {}).get("context_window") or 0) if model else 0
        except (TypeError, ValueError):
            supported = 0
        return min(configured, supported) if supported > 0 else configured

    def note_health(self, health: dict[str, bool]) -> None:
        """Mark the models of engines that closed or came back since the last refresh."""
        for model in list(self.models.values()):
            healthy = health.get(model.provider)
            if healthy is False:
                model.status = "offline"
            elif healthy and model.status == "offline":
                model.status = "idle"

    def available_twin(self, model: ModelInfo) -> ModelInfo:
        """Return the model, or while its engine is closed, the same one in an engine that is open."""
        twin = next((
            other for other in self.models.values()
            if other.metadata.get("same_as") == model.id or model.metadata.get("same_as") == other.id
        ), None)
        if twin is None or twin.status == "offline":
            return model
        if model.status != "offline":
            # The engine may have closed since the last look, and the question is about to be sent.
            provider = self.providers.get(model.provider)
            if provider is None or provider.health():
                return model
            model.status = "offline"
        return twin

    def has_model(self, model_id: str) -> bool:
        return str(model_id) in self.models

    def _sync_package_models(self) -> None:
        """Expose installed package models through the common model inventory."""
        for package in self.package_manager.all():
            if not package.get("installed"):
                continue

            try:
                model = self.package_manager.model_info(package["id"])
            except Exception:
                logger.exception("Package %s could not be listed.", package.get("id"))
                continue

            model.provider = "package-local"
            model.runtime = model.runtime or "gguf"
            model.source = "local-zip"

            # A live package provider may have already supplied a richer
            # model record (including running/idle state). Do not overwrite
            # that state with the package registry's static idle record.
            if model.id not in self.models:
                self.models[model.id] = model

    def register_provider(
        self,
        provider_id: str,
        provider: AIProvider,
        *,
        refresh: bool = True,
    ) -> None:
        self.providers[provider_id] = provider
        if refresh:
            self.refresh()

    def register_runtime(
        self,
        runtime_id: str,
        runtime: ModelRuntime,
        *,
        refresh: bool = True,
    ) -> None:
        self.runtimes[runtime_id] = runtime
        self.runtime_registry.register(runtime)
        if refresh:
            self.refresh()

    def runtime_for(self, model_id: str) -> ModelRuntime | None:
        model = self.get(model_id)
        return self.runtime_registry.select(model)

    def status(self, model_id: str) -> str:
        """Return the authoritative current lifecycle state for a model."""
        model = self.get(model_id)
        provider = self.providers.get(model.provider)
        if provider is not None:
            status_fn = getattr(provider, "status", None)
            if callable(status_fn):
                try:
                    value = str(status_fn(model_id)).strip().lower()
                    if value:
                        return value
                except Exception as exc:
                    logger.exception("Failed to read model status from provider %s", model.provider, exc_info=exc)
        runtime = self.runtime_for(model_id)
        if runtime is not None:
            try:
                value = str(runtime.status(model_id)).strip().lower()
                if value and value != "unknown":
                    return value
            except Exception as exc:
                logger.exception("Failed to read model status from runtime", exc_info=exc)
        return str(model.status or "unknown")

    def refresh(self) -> None:
        previous_main = self.main_model_id
        discovered: dict[str, ModelInfo] = {}
        unavailable: set[str] = set()
        self.last_error = None

        for provider_id, provider in self.providers.items():
            try:
                for model in provider.list_models():
                    if not model.provider:
                        model.provider = provider_id

                    if not model.runtime:
                        model.runtime = provider_id

                    discovered[model.id] = model

            except Exception as exc:
                self.last_error = f"{provider_id}: {exc}"
                unavailable.add(provider_id)
                logger.warning("Model provider %s could not be read: %s", provider_id, exc)

        # Providers do not know the user's Main AI choice, so carry it over
        # before their records replace the saved ones.
        if previous_main in discovered:
            discovered[previous_main].metadata["main_ai"] = True

        for model_id, model in discovered.items():
            self.registry.register(model)

        # Remove persisted records that are no longer discoverable anywhere.
        # A provider that answered is authoritative for its own models; one that
        # could not be read says nothing about them (see AIProvider.list_models).
        answered = self.providers.keys() - unavailable
        for model_id, model in list(self.registry.models.items()):
            if (
                model.provider in answered
                and model_id not in discovered
                and not model_id.startswith("package:")  # Kept by the Package Manager, below.
            ):
                self.registry.remove(model_id)

        # Package Manager is authoritative for package-owned model records.
        # If a package disappeared, its old Model Registry record must disappear
        # as well instead of resurrecting a deleted package model.
        self._cleanup_stale_package_registry_records()

        self.unavailable = unavailable
        self.models = {
            model.id: model
            for model in self.registry.all()
        }

        for model in self.models.values():
            if model.provider in unavailable:
                model.status = "offline"

        self.models.update(discovered)
        self._sync_package_models()

        if previous_main and previous_main in self.models:
            self.main_model_id = previous_main
            self.models[previous_main].metadata["main_ai"] = True
        elif previous_main:
            self.main_model_id = None

    def set_main_model(self, model_id: str | None, *, persist: bool = False) -> None:
        if model_id is not None:
            model = self.get(model_id)
            if "chat" not in {str(x).lower() for x in model.capabilities}:
                raise ValueError("Main AI model must provide chat capability.")
        self.main_model_id = model_id
        for item in self.models.values():
            item.metadata.pop("main_ai", None)
        if model_id:
            self.get(model_id).metadata["main_ai"] = True
        if persist:
            for item in self.models.values():
                self.registry.register(item)

    def main_model(self) -> ModelInfo | None:
        if not self.main_model_id:
            return None
        try:
            return self.get(self.main_model_id)
        except KeyError:
            self.main_model_id = None
            return None

    def get(self, model_id: str) -> ModelInfo:
        try:
            return self.models[model_id]
        except KeyError as exc:
            raise KeyError(
                f"Model '{model_id}' is not registered."
            ) from exc

    def provider_for(self, model_id: str) -> AIProvider:
        """Resolve the explicit model provider first, then optional runtime.

        A runtime is an implementation detail for models that explicitly
        declare one. It must not silently steal models owned by a provider.
        """
        model = self.get(model_id)

        if model.provider in self.providers:
            return self.providers[model.provider]

        runtime = self.runtime_for(model_id)
        if runtime is not None:
            return runtime  # type: ignore[return-value]

        raise KeyError(
            f"Provider '{model.provider}' for model "
            f"'{model_id}' is not registered."
        )

    def register_model(self, model: ModelInfo) -> ModelInfo:
        self.registry.register(model)
        self.models[model.id] = model
        return model

    def remove_model_record(self, model_id: str) -> None:
        self.registry.remove(model_id)
        self.models.pop(model_id, None)

    def remove_model(self, model_id: str) -> None:
        """Remove a model through its owning package/provider and reconcile registry state."""
        model = self.get(model_id)
        if model_id.startswith("package:"):
            package_id = model_id.split(":", 1)[1]
            self.package_manager.remove(package_id, remove_runtime=True)
        else:
            remover = getattr(self.provider_for(model_id), "remove_model", None)
            if not callable(remover):
                raise RuntimeError("Runtime cannot remove the selected model.")
            remover(model_id)
            self.remove_model_record(model_id)

        if self.main_model_id == model.id:
            self.main_model_id = None
            model.metadata.pop("main_ai", None)
        self.refresh()

    def load(self, model_id: str) -> ModelInfo:
        model = self.get(model_id)
        provider = self.provider_for(model_id)
        provider.load(model_id)
        model.status = "running"
        self._sync_model_lifecycle(model)
        return self.get(model_id)

    @staticmethod
    def _cleanup_runtime_memory(provider: object) -> None:
        """Release Python-owned runtime references and optional local GPU caches.

        Runtime implementations such as Ollama own model memory in a separate
        process, so this cleanup is intentionally best-effort and backend-agnostic.
        Backends that expose an explicit cache cleanup hook get that hook first.
        PyTorch is probed only when it is already installed; it is never required.
        """
        try:
            cleanup = getattr(provider, "cleanup_runtime_memory", None)
            if callable(cleanup):
                cleanup()
        except Exception as exc:
            logger.exception("Runtime memory cleanup hook failed", exc_info=exc)

        gc.collect()

        try:
            torch = importlib.import_module("torch")
        except (ImportError, ModuleNotFoundError):
            return
        try:
            cuda = getattr(torch, "cuda", None)
            empty_cache = getattr(cuda, "empty_cache", None)
            if callable(empty_cache) and bool(cuda.is_available()):
                empty_cache()
        except Exception as exc:
            logger.exception("Optional CUDA cache cleanup failed", exc_info=exc)

    def unload(self, model_id: str) -> ModelInfo:
        model = self.get(model_id)
        provider = self.provider_for(model_id)
        provider.unload(model_id)
        self._cleanup_runtime_memory(provider)
        model.status = "idle"
        self._sync_model_lifecycle(model)
        return self.get(model_id)

    def _sync_model_lifecycle(self, model: ModelInfo) -> None:
        """Persist the latest lifecycle state without rediscovering every model."""
        status = self.status(model.id)  # It can ask the engine, so once is enough.
        if status != "unknown":
            model.status = status
        if model.id in self.models:
            self.models[model.id] = model
        if model.id in self.registry.models:
            self.registry.register(model)

    def runtime_health(self) -> dict[str, bool]:
        health: dict[str, bool] = {}
        for runtime_id, runtime in self.runtimes.items():
            try:
                health[runtime_id] = bool(runtime.health())
            except Exception:
                logger.exception("The health of runtime %s could not be read.", runtime_id)
                health[runtime_id] = False
        return health

    def installed(self) -> list[ModelInfo]:
        visible = [
            model
            for model in self.models.values()
            if not (
                str(model.id).startswith("internal:")
                or str(model.id).startswith("local:darllm-")
            )
        ]

        return sorted(
            visible,
            key=lambda model: (
                model.name.lower(),
                model.id.lower(),
            ),
        )

    def running(self) -> list[ModelInfo]:
        return [
            model
            for model in self.installed()
            if model.status == "running"
        ]

    def models_for_capability(
        self,
        capability: str,
        *,
        include_unavailable: bool = False,
    ) -> list[ModelInfo]:
        """Return models that can serve a delegated capability."""
        return self.capable_models(
            [capability],
            include_unavailable=include_unavailable,
        )

    def capable_models(
        self,
        required_capabilities: Iterable[str],
        *,
        include_unavailable: bool = False,
    ) -> list[ModelInfo]:
        required = {
            str(item).strip().lower()
            for item in required_capabilities
            if str(item).strip()
        }

        if not required:
            return self.installed()

        matches: list[ModelInfo] = []

        for model in self.installed():
            if not include_unavailable and (
                model.status.startswith("offline")
                or model.status in {"not-installed", "uninstalled"}
            ):
                continue

            available = {
                str(item).strip().lower()
                for item in model.capabilities
            }

            if required.issubset(available):
                matches.append(model)

        return matches

    def has_capability(self, capability: str) -> bool:
        return bool(self.capable_models([capability]))

    def provider_health(self) -> dict[str, bool]:
        health: dict[str, bool] = {}

        for provider_id, provider in self.providers.items():
            try:
                health[provider_id] = bool(provider.health())
            except Exception:
                logger.exception("The health of provider %s could not be read.", provider_id)
                health[provider_id] = False

        return health
