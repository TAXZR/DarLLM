from __future__ import annotations

import json
import logging
import threading
from contextlib import contextmanager
from dataclasses import asdict, fields
from pathlib import Path
from typing import Any, Iterator

from app.core.file_lock import file_lock
from app.core.models import ModelInfo
from app.core.store_recovery import atomic_write_text, quarantine_corrupt_store

logger = logging.getLogger(__name__)


_FIELDS = frozenset(field.name for field in fields(ModelInfo))


def _models(raw: dict[str, Any]) -> dict[str, ModelInfo]:
    """Return the records that make sense, so one damaged record does not hide the others."""
    models: dict[str, ModelInfo] = {}
    for model_id, item in raw.items():
        if not isinstance(item, dict):
            continue
        try:
            models[model_id] = ModelInfo(**{name: value for name, value in item.items() if name in _FIELDS})
        except (TypeError, ValueError):
            logger.warning("A damaged model record was left out: %s", model_id)
    return models


def _unknown(raw: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Return what a newer version wrote about the models, so that going back to this one does not lose it."""
    found = {
        model_id: {name: value for name, value in item.items() if name not in _FIELDS}
        for model_id, item in raw.items()
        if isinstance(item, dict)
    }
    return {model_id: rest for model_id, rest in found.items() if rest}


class ModelRegistry:
    """Persistent registry for all models known to DarLLM."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir
        self.path = base_dir / "data" / "model_registry.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock_path = self.path.with_suffix(".lock")
        self._lock = threading.RLock()
        self.models: dict[str, ModelInfo] = {}
        self._unknown: dict[str, dict[str, Any]] = {}
        self.load()

    @contextmanager
    def _file_lock(self) -> Iterator[None]:
        with self._lock, file_lock(self.lock_path):
            yield

    def load(self) -> None:
        with self._file_lock():
            self._load_unlocked()

    def _load_unlocked(self) -> None:
        if not self.path.exists():
            self.models = {}
            return

        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except OSError as exc:
            raise RuntimeError("Model registry could not be read; existing data was preserved.") from exc
        except (ValueError, RecursionError) as exc:
            logger.exception("Model registry could not be loaded.", exc_info=exc)
            quarantine_corrupt_store(self.path)
            self.models = {}
            return

        if not isinstance(raw, dict):
            quarantine_corrupt_store(self.path)
            self.models = {}
            return

        self.models = _models(raw)
        self._unknown = _unknown(raw)

    def save(self) -> None:
        with self._file_lock():
            self._save_unlocked()

    def _refresh_unlocked(self) -> None:
        if not self.path.exists():
            self.models = {}
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except OSError as exc:
            # Never overwrite a registry that could not be read.
            raise RuntimeError("Model registry could not be read; existing data was preserved.") from exc
        except (ValueError, RecursionError):
            # Preserve the damaged file, then publish the in-memory view.
            quarantine_corrupt_store(self.path)
            return
        if not isinstance(raw, dict):
            quarantine_corrupt_store(self.path)
            return
        self.models = _models(raw)
        self._unknown = _unknown(raw)

    def _save_unlocked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            model_id: {**self._unknown.get(model_id, {}), **asdict(model)}
            for model_id, model in self.models.items()
        }
        atomic_write_text(self.path, json.dumps(payload, ensure_ascii=False, indent=2))

    def register(self, model: ModelInfo) -> ModelInfo:
        with self._lock, self._file_lock():
            self._refresh_unlocked()
            self.models[model.id] = model
            self._save_unlocked()
            return model

    def register_many(self, models: list[ModelInfo]) -> None:
        with self._lock, self._file_lock():
            self._refresh_unlocked()
            for model in models:
                self.models[model.id] = model
            self._save_unlocked()

    def get(self, model_id: str) -> ModelInfo:
        try:
            return self.models[model_id]
        except KeyError as exc:
            raise KeyError(
                f"Model '{model_id}' is not registered."
            ) from exc

    def remove(self, model_id: str) -> None:
        with self._lock, self._file_lock():
            self._refresh_unlocked()
            self.models.pop(model_id, None)
            self._save_unlocked()

    def all(self) -> list[ModelInfo]:
        return sorted(
            self.models.values(),
            key=lambda model: (
                model.name.lower(),
                model.id.lower(),
            ),
        )

    def capable_of(self, capability: str) -> list[ModelInfo]:
        wanted = capability.strip().lower()

        return [
            model
            for model in self.all()
            if wanted in {
                str(item).strip().lower()
                for item in model.capabilities
            }
        ]

    def clear(self) -> None:
        with self._lock, self._file_lock():
            self._refresh_unlocked()
            self.models.clear()
            self._save_unlocked()
