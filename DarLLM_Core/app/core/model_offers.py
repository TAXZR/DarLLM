"""What the models screen shows: the list of models, matched to this device once the user agrees."""
from __future__ import annotations

import json
import logging
import shutil
import threading
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any

from app.core.config import get_config
from app.core.model_system.catalog import (
    GB,
    CatalogModel,
    Fit,
    Weight,
    best,
    downloaded,
    fit,
    fit_common,
    is_installed,
    load_catalog,
    parse_catalog,
    room,
)
from app.core.model_system.downloads import ModelDownloads
from app.core.model_system.gguf import read_metadata
from app.core.model_system.gguf_library import LocalModel
from app.core.model_system.model_search import ModelSearch, needs, to_catalog
from app.core.store_recovery import atomic_write_text
from app.services.device_specs import DeviceSpecs, read_specs


logger = logging.getLogger(__name__)


class ModelOffers:
    def __init__(self, models_dir: Path, engine: Path, data_dir: Path, on_added: Callable[[], None]) -> None:
        self.models_dir = Path(models_dir)
        self.engine = engine
        self.downloads = ModelDownloads(models_dir, on_added)
        self._answer_file = Path(data_dir) / "data" / "device_specs_allowed.json"
        self._chosen_file = Path(data_dir) / "data" / "chosen_models.json"
        self._search = ModelSearch(self.engine)
        self._found: dict[str, CatalogModel] = {}  # What searches brought since DarLLM started.
        self._lock = threading.Lock()
        self._catalog: list[CatalogModel] | None = None
        self._specs: DeviceSpecs | None = None

    # The user's answer to "may DarLLM read the specs of this device?"

    def allowed(self) -> bool | None:
        """Return the answer, or None when the user was not asked yet."""
        try:
            answer = json.loads(self._answer_file.read_text(encoding="utf-8"))["allowed"]
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return answer if isinstance(answer, bool) else None

    def allow(self, answer: bool) -> None:
        self._answer_file.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(self._answer_file, json.dumps({"allowed": answer}))
        if not answer:
            self._specs = None

    def device(self) -> DeviceSpecs | None:
        """Return the specs of this device, or None when the user did not allow reading them."""
        if not self.allowed():
            return None
        with self._lock:
            if self._specs is None:
                self._specs = read_specs(self.engine)
            return self._specs

    def _models(self) -> list[CatalogModel]:
        with self._lock:
            if self._catalog is None:
                self._catalog = load_catalog()
            return self._catalog

    def _model(self, catalog_id: str) -> CatalogModel:
        for model in self._models():
            if model.id == catalog_id:
                return model
        chosen = self._chosen().get(catalog_id)
        # A site can change its file. What is half here goes on from the address where it began.
        if chosen and downloaded(self.models_dir, chosen):
            return chosen
        found = self._found.get(catalog_id) or chosen
        if found is None:
            raise KeyError(catalog_id)
        return found

    # Models from a search that the user began to download. They are kept, so a
    # download can go on after DarLLM was closed, without searching again.

    def _chosen(self) -> dict[str, CatalogModel]:
        try:
            return {model.id: model for model in parse_catalog(self._chosen_file.read_bytes())}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            logger.warning("The models that were chosen from a search cannot be read: %s", exc)
            return {}

    def _choose(self, model: CatalogModel) -> None:
        chosen = {key: item for key, item in self._chosen().items() if downloaded(self.models_dir, item)}
        chosen[model.id] = model
        self._chosen_file.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(self._chosen_file, to_catalog(list(chosen.values())))

    # What the screen shows and does

    def listing(self, installed: set[str]) -> dict[str, Any]:
        """Describe every model that suits the device, the suggested one and then the strongest first. ``installed`` holds all model ids."""
        device = self.device()
        models = self._models()
        fits = {model.id: fit(model, device.ram, device.gpu_memory) for model in models} if device else {}
        suited = {model_id: item for model_id, item in fits.items() if item}
        items, weight = [], {}
        # A download from a search stays here until it is whole. Then it is one of the user's models.
        begun = [m for m in self._chosen().values() if downloaded(self.models_dir, m) and not is_installed(self.models_dir, m)]
        for model in [*models, *begun]:
            done = downloaded(self.models_dir, model)
            # One that is here already stays on the list, whatever its size.
            if device and model.id not in suited and not done:
                continue
            common = fit_common(model)
            weight[model.id] = (common is None, not (common and common.fast))
            twin = f"gguf:ollama/{model.ollama}"
            items.append({
                **self._item(model, suited.get(model.id), bool(device)),
                "best": bool(suited) and model.id == best(suited),
                "tested": model in models,
            })
            if not items[-1]["model_id"] and twin in installed:
                items[-1]["model_id"] = twin
        # The suggestion comes first. Without the specs there is none, so the heavy ones come last.
        items.sort(key=lambda item: (not item["best"], *(() if device else weight[item["id"]])))
        self.models_dir.mkdir(parents=True, exist_ok=True)
        return {
            "allowed": self.allowed(),
            "device": asdict(device) if device else None,
            "disk_free": shutil.disk_usage(self.models_dir).free,
            "too_big": len(models) + len(begun) - len(items),
            "models": items,
            "job": self.job(),
        }

    def weigh(self, model: LocalModel) -> dict[str, Any]:
        """Say whether a model that is here is too heavy for this device, also one that the user added.

        "state" is "too_big" for its memory, "slow" when each word would take too
        long, "maybe" when the specs may not be read and a common computer could not
        run it, or else "fine".
        """
        weight, device = self._weight(model), self.device()
        if device is None:
            most, state = None, "maybe" if fit_common(weight) is None else "fine"
        else:
            most = room(device.ram, device.gpu_memory)
            suits = fit(weight, device.ram, device.gpu_memory)
            state = "fine" if suits else "too_big" if weight.memory > most else "slow"
        return {"model_id": model.id, "state": state, "memory": weight.memory, "room": most}

    def _weight(self, model: LocalModel) -> Weight:
        for known in [*self._models(), *self._chosen().values()]:
            if model.id in {known.model_id, f"gguf:ollama/{known.ollama}"}:
                return Weight(known.memory, known.active)
        files = model.size + (model.projector.stat().st_size if model.projector else 0)
        info = {**read_metadata(model.path, lists=True), "parameters": model.parameters}
        try:
            found = needs(info, model.size, files, get_config().model_context_window)
        except (ValueError, TypeError, ArithmeticError) as exc:
            logger.info("The header of %s is unusual: %r", model.name, exc)
            found = None
        # Without a header that says more, only what it takes at the very least is sure.
        return Weight(*found) if found else Weight(files + int(0.7 * GB), 1)

    def _item(self, model: CatalogModel, how: Fit | None, known: bool) -> dict[str, Any]:
        """``known`` says whether ``how`` is about this device. Otherwise a common one stands for it."""
        return {
            "id": model.id,
            "name": model.name,
            "maker": model.maker,
            "about": model.about,
            "license": model.license,
            "license_url": model.license_url,
            "size": model.size,
            "vision": model.projector is not None,
            "fast": how.fast if how else None,
            "memory": model.memory,
            "heavy": (how if known else fit_common(model)) is None,
            "best": False,
            "tested": False,
            "done": downloaded(self.models_dir, model),
            "model_id": model.model_id if is_installed(self.models_dir, model) else None,
        }

    def search(self, text: str) -> dict[str, Any]:
        """Look on the internet for models that suit the device. Without a text, for the ones people use now.

        The site only gets the text. What suits the device is worked out here.
        """
        device = self.device()

        def how(model: CatalogModel) -> Fit | None:
            return fit(model, device.ram, device.gpu_memory) if device else None

        known = [] if text.strip() else self._models()
        most = room(device.ram, device.gpu_memory) if device else None
        found = self._search.find(text.strip(), known, lambda model: not device or how(model), most)
        self._found.update({model.id: model for model in found})
        items = [self._item(model, how(model), bool(device)) for model in found]
        if not text.strip():
            items.sort(key=lambda item: (item["heavy"], item["fast"] is False))
        return {"models": items}

    def job(self) -> dict[str, Any] | None:
        return asdict(self.downloads.job) if self.downloads.job else None

    def download(self, catalog_id: str) -> None:
        model = self._model(catalog_id)
        if model not in self._models():
            self._choose(model)
        self.downloads.download(model)

    def discard(self, catalog_id: str) -> None:
        self.downloads.discard(self._model(catalog_id))
