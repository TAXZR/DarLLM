"""The media models of this computer: what is offered, downloaded, chosen and removed."""
from __future__ import annotations

import json
import logging
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any

from app.core.errors import ModelBusy
from app.core.model_system.catalog import downloaded, folder, is_installed, part_of
from app.core.model_system.downloads import Job, remove_if_empty
from app.core.store_recovery import atomic_write_text
from app.media import engines
from app.media.engine_downloads import EngineDownloads
from app.media.catalog import KINDS, Engine, MediaModel, MediaProblem, load
from app.services.device_specs import DeviceSpecs

logger = logging.getLogger(__name__)

# Windows and other programs need their share of the memory.
_SHARE = 0.75


class MediaDownloads(EngineDownloads):
    """Also brings the engine, when this is the first model that needs it."""

    def __init__(self, models_dir: Path, engines_dir: Path, catalog: tuple[MediaModel, ...]) -> None:
        super().__init__(models_dir, lambda: None)
        self.engines_dir = Path(engines_dir)
        self.catalog = catalog

    def bring(self, model: MediaModel, engine: Engine) -> None:
        missing = not engines.is_current(self.engines_dir, engine)
        done = downloaded(self.models_dir, model) + (self._begun(engine) if missing else 0)
        total = model.size + (engine.size if missing else 0)

        def work() -> None:
            if missing:
                self._bring_engine(engine)
            self._download(model)

        self._begin(Job(model.id, "download", total, done), total - done, work)

    def _download(self, model: MediaModel) -> None:
        for name, file in model.files:
            path = folder(self.models_dir, model) / name
            twin = self._twin(file.sha256)
            if path.is_file() or not twin:
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            begun = part_of(path).stat().st_size if part_of(path).is_file() else 0
            try:
                os.link(twin, path)  # Two models can share a file. It takes its place on the disk once.
            except OSError:
                continue
            part_of(path).unlink(missing_ok=True)
            self._count(file.size - begun)
        super()._download(model)

    def _twin(self, sha256: str) -> Path | None:
        for model in self.catalog:
            for name, file in model.files:
                path = folder(self.models_dir, model) / name
                if file.sha256 == sha256 and path.is_file():
                    return path
        return None


class MediaModels:
    def __init__(self, models_dir: Path, engines_dir: Path, data_dir: Path) -> None:
        self.engines, self.models = load()
        self.models_dir = Path(models_dir)
        self.engines_dir = Path(engines_dir)
        self.downloads = MediaDownloads(models_dir, engines_dir, self.models)
        self._chosen_file = Path(data_dir) / "data" / "media_models.json"
        self._lock = threading.Lock()
        self._used: list[str] = []

    def _model(self, model_id: str) -> MediaModel:
        return next((model for model in self.models if model.id == model_id), None) or _unknown(model_id)

    def ready(self, model: MediaModel) -> bool:
        return is_installed(self.models_dir, model) and engines.is_ready(self.engines_dir, self.engines[model.kind])

    # Which one works when there are several

    def _choices(self) -> dict[str, str]:
        try:
            raw = json.loads(self._chosen_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            logger.warning("The chosen media models cannot be read.", exc_info=True)
            return {}
        return raw if isinstance(raw, dict) else {}

    def choose(self, model_id: str) -> None:
        model = self._model(model_id)
        if not self.ready(model):
            raise KeyError(model_id)
        self._chosen_file.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(self._chosen_file, json.dumps({**self._choices(), model.kind: model_id}))

    def current(self, kind: str) -> MediaModel | None:
        """Return the model that the user chose for this kind, or else the strongest one that is here."""
        here = [model for model in self.models if model.kind == kind and self.ready(model)]
        wanted = self._choices().get(kind)
        return next((model for model in here if model.id == wanted), here[0] if here else None)

    @contextmanager
    def use(self, model: MediaModel) -> Iterator[tuple[Path, Path]]:
        """Yield the folders of the model and of its engine, and keep them from being removed meanwhile."""
        with self._lock:
            if not self.ready(model):
                raise MediaProblem("media_gone", "This model was removed.")
            self._used.append(model.id)
        try:
            yield folder(self.models_dir, model), engines.place(self.engines_dir, self.engines[model.kind])
        finally:
            with self._lock:
                self._used.remove(model.id)

    # What the screen shows and does

    def status(self) -> dict[str, str | None]:
        """Name the model that works for each kind, or None when there is none."""
        found = {kind: self.current(kind) for kind in KINDS}
        return {kind: model.name if model else None for kind, model in found.items()}

    def listing(self, device: DeviceSpecs | None) -> dict[str, Any]:
        items = []
        for kind in KINDS:
            current, suggested = self.current(kind), False
            offered = [model for model in self.models if model.kind == kind]
            speeds = {model.id: _fast(model, device) for model in offered}
            for model in offered:
                done = downloaded(self.models_dir, model)
                if device and not done and model.memory > device.ram * _SHARE:
                    continue
                # The strongest one that is fast here. The lightest one is right for a slow computer.
                best = bool(device) and not suggested and (bool(speeds[model.id]) or model is offered[-1])
                suggested = suggested or best
                items.append({
                    "id": model.id, "kind": kind, "name": model.name, "maker": model.maker, "about": model.about,
                    "license": model.license, "license_url": model.license_url, "size": model.size,
                    "vision": False, "fast": speeds[model.id], "best": best, "tested": True, "done": done,
                    "model_id": model.id if self.ready(model) else None, "used": model is current,
                })
        job = self.downloads.job
        return {"models": items, "job": asdict(job) if job else None}

    def download(self, model_id: str) -> None:
        model = self._model(model_id)
        with self._lock:
            if self._used:
                raise ModelBusy("An engine is working. Try again when it is done.")
            self.downloads.bring(model, self.engines[model.kind])

    def discard(self, model_id: str) -> None:
        self.downloads.discard(self._model(model_id))

    def remove(self, model_id: str) -> None:
        model = self._model(model_id)
        with self._lock:
            job = self.downloads.job
            if model_id in self._used or (self.downloads.active and job and job.id == model_id):
                raise ModelBusy("This model is in use.")
            place = folder(self.models_dir, model)
            try:
                for name, _ in reversed(model.files):  # Without its last file it is no longer a model.
                    (place / name).unlink(missing_ok=True)
                    part_of(place / name).unlink(missing_ok=True)
            except PermissionError as exc:
                raise ModelBusy("Another program is using this model.") from exc
            remove_if_empty(place)
            if job and job.id == model_id:
                self.downloads.job = None


def _unknown(model_id: str) -> MediaModel:
    raise KeyError(model_id)


def _fast(model: MediaModel, device: DeviceSpecs | None) -> bool | None:
    if device is None:
        return None
    return device.gpu_memory >= model.gpu and (os.cpu_count() or 1) >= model.cores
