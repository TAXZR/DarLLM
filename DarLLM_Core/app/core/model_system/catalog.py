"""The list of models that DarLLM offers for download, and which of them suit a device.

The list is app/resources/model_catalog.json, best model first. Set
DARLLM_CATALOG_URL to read a newer one from the internet instead. It only says
where each file is: nothing is downloaded until the user asks for a model.
"""
from __future__ import annotations

import json
import logging
import re
import urllib.request
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

from app.core.config import get_config

logger = logging.getLogger(__name__)

GB = 10**9
_ID = re.compile(r"[a-z0-9][a-z0-9.-]{0,63}")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,63}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_MAX_CATALOG = 1_000_000

# Windows and the programs that are open need their share of the graphics memory.
_GPU_RESERVE = int(1.5 * GB)
# Ordinary memory gives the processor about 35 GB each second, and every word
# needs all the active weights once. So these are about 12 and 5 words a second.
_FAST_READ = int(2.9 * GB)
_SLOWEST_READ = 7 * GB


class InvalidCatalog(ValueError):
    """The list of models cannot be used."""


@dataclass(frozen=True, slots=True)
class CatalogFile:
    url: str
    size: int
    sha256: str


@dataclass(frozen=True, slots=True)
class CatalogModel:
    id: str
    name: str
    maker: str
    about: str
    license: str
    license_url: str
    memory: int  # What it takes while it answers, with the context that DarLLM uses.
    active: int  # The weights that one word needs. Smaller than the file in a mixture of experts.
    model: CatalogFile
    projector: CatalogFile | None = None  # Lets the model see images.
    ollama: str | None = None  # The name of the same model in Ollama.
    more: tuple[CatalogFile, ...] = ()  # The other parts, when the model is cut into several files.

    @property
    def files(self) -> list[tuple[str, CatalogFile]]:
        """The files with the names they get on the disk. The model is last, so it never shows up half ready."""
        parts = [self.model, *self.more]
        names = [f"{self.name}-{number:05}-of-{len(parts):05}.gguf" for number in range(1, len(parts) + 1)]
        # The first part is what the library looks for, so that one comes last.
        found = list(zip(names, parts, strict=True))[::-1] if self.more else [(f"{self.name}.gguf", self.model)]
        return [("mmproj.gguf", self.projector), *found] if self.projector else found

    @property
    def size(self) -> int:
        return sum(file.size for _, file in self.files)

    @property
    def model_id(self) -> str:
        """The id that ModelFolder gives it once it is downloaded."""
        return f"gguf:{self.id}/{self.name}"


def _file(raw: dict) -> CatalogFile:
    file = CatalogFile(raw["url"], raw["size"], raw["sha256"])
    if not str(file.url).startswith("https://") or not _SHA256.fullmatch(file.sha256):
        raise InvalidCatalog("A file needs an https address and a SHA-256.")
    if type(file.size) is not int or file.size <= 0:
        raise InvalidCatalog("A file needs its size.")
    return file


def _model(raw: dict) -> CatalogModel:
    texts = {key: raw[key] for key in ("id", "name", "maker", "about", "license", "license_url")}
    if any(not isinstance(value, str) or not 0 < len(value) <= 500 for value in texts.values()):
        raise InvalidCatalog("A model lacks one of its texts.")
    # Both become names on the disk.
    if not _ID.fullmatch(raw["id"]) or not _NAME.fullmatch(raw["name"]) or raw["id"].endswith("."):
        raise InvalidCatalog(f"{raw['id']!r} or {raw['name']!r} is not a safe name.")
    if not raw["license_url"].startswith("https://"):
        raise InvalidCatalog("The licence needs an https address.")
    if any(type(raw[key]) is not int or raw[key] <= 0 for key in ("memory", "active")):
        raise InvalidCatalog("A model needs its memory sizes.")
    projector = raw.get("projector")
    return CatalogModel(
        **texts,
        memory=raw["memory"],
        active=raw["active"],
        model=_file(raw["model"]),
        projector=_file(projector) if projector else None,
        ollama=raw.get("ollama"),
        more=tuple(_file(item) for item in raw.get("more") or ()),
    )


def parse_catalog(text: str | bytes) -> list[CatalogModel]:
    try:
        raw = json.loads(text)
        if raw["version"] != 1:
            raise InvalidCatalog("This version of the list is not supported.")
        models = [_model(item) for item in raw["models"]]
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        if isinstance(exc, InvalidCatalog):
            raise
        raise InvalidCatalog(f"The list of models is damaged: {exc!r}") from exc
    if len({model.id for model in models}) != len(models):
        raise InvalidCatalog("Two models have the same id.")
    return models


def load_catalog() -> list[CatalogModel]:
    """Read the list from its configured address, or the one that comes with DarLLM."""
    url = get_config().catalog_url
    if url:
        try:
            if not url.startswith("https://"):
                raise InvalidCatalog("The address of the list must start with https.")
            with urllib.request.urlopen(url, timeout=10) as response:
                return parse_catalog(response.read(_MAX_CATALOG))
        except (OSError, InvalidCatalog) as exc:
            logger.warning("The list at %s cannot be used, so the built-in one is: %s", url, exc)
    return parse_catalog(files("app.resources").joinpath("model_catalog.json").read_bytes())


@dataclass(frozen=True, slots=True)
class Weight:
    """What decides how a model runs: the same two numbers that a CatalogModel has."""

    memory: int
    active: int


@dataclass(frozen=True, slots=True)
class Fit:
    """How a model runs on a device."""

    fast: bool
    read: int  # What the processor reads for each word. Zero when the graphics card does it all.


def room(ram: int, gpu_memory: int) -> int:
    """Return the most memory that a model may take on a device."""
    return max(0, gpu_memory - _GPU_RESERVE) + max(0, ram * 3 // 4 - GB)


def fit(model: CatalogModel | Weight, ram: int, gpu_memory: int) -> Fit | None:
    """Return how the model would run, or None when the device is too small for it.

    The engine puts what it can on the graphics card and the rest in ordinary memory.
    """
    on_gpu = max(0, gpu_memory - _GPU_RESERVE)
    if model.memory > room(ram, gpu_memory):
        return None
    rest = max(0, model.memory - on_gpu)
    read = model.active * rest // model.memory
    return Fit(read <= _FAST_READ, read) if read <= _SLOWEST_READ else None


# A common computer, to go by when the user did not let us read their own.
_COMMON_RAM = 16 * 1024**3


def fit_common(model: CatalogModel | Weight) -> Fit | None:
    """Return how the model would run on a common computer without a graphics card."""
    return fit(model, _COMMON_RAM, 0)


def best(fits: dict[str, Fit]) -> str | None:
    """Pick the one to suggest: the best that is fast, or else the quickest. ``fits`` is in catalog order."""
    fast = next((model_id for model_id, item in fits.items() if item.fast), None)
    return fast or min(fits, key=lambda model_id: fits[model_id].read, default=None)


def folder(models_dir: Path, model: CatalogModel) -> Path:
    return models_dir / model.id


def downloaded(models_dir: Path, model: CatalogModel) -> int:
    """Return how much of the model is on the disk, also when a download was cut."""
    total = 0
    for name, file in model.files:
        path = folder(models_dir, model) / name
        for item in (path, part_of(path)):
            if item.is_file():
                total += min(item.stat().st_size, file.size)
                break
    return total


def part_of(path: Path) -> Path:
    return path.with_name(path.name + ".part")


def is_installed(models_dir: Path, model: CatalogModel) -> bool:
    return all((folder(models_dir, model) / name).is_file() for name, _ in model.files)
