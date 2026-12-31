"""Finds the GGUF models on this computer that the built-in engine can run.

They come from three places: the user's models folder, the store that Ollama
keeps (read as plain files, so Ollama can stay closed or be removed), and the
packages that were imported into DarLLM.
"""
from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.model_system.gguf import InvalidGGUF, read_metadata
from app.core.model_system.package_inspector import is_embedding_name
from app.core.model_system.package_manager import ModelPackageManager

logger = logging.getLogger(__name__)

SHARD = re.compile(r"-(\d{5})-of-(\d{5})$")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_OLLAMA_REGISTRY = "registry.ollama.ai"


@dataclass(frozen=True, slots=True)
class LocalModel:
    id: str
    name: str
    path: Path
    source: str
    files: tuple[Path, ...]  # Every file of the model itself, without the projector.
    projector: Path | None = None  # Lets the model see images.
    same_as: str | None = None  # The id of this model in another engine.
    info: dict[str, Any] = field(default_factory=dict)

    @property
    def architecture(self) -> str:
        return str(self.info.get("general.architecture") or "unknown")

    @property
    def context_length(self) -> int:
        value = self.info.get(f"{self.architecture}.context_length")
        return value if isinstance(value, int) and value > 0 else 0

    @property
    def parameters(self) -> int:
        """How many numbers the model learned, over all of its files. Zero when that is unknown."""
        try:
            counts = [self.info.get("parameters"), *(read_metadata(path).get("parameters") for path in self.files[1:])]
        except (OSError, InvalidGGUF) as exc:
            logger.warning("A part of %s cannot be read: %s", self.name, exc)
            return 0  # The other models are listed all the same, and the engine says it when this one is loaded.
        return sum(counts) if all(counts) else 0

    @property
    def size(self) -> int:
        return sum(path.stat().st_size for path in self.files)

    @property
    def capabilities(self) -> list[str]:
        if is_embedding_name(self.name) or f"{self.architecture}.pooling_type" in self.info:
            return ["embedding"]
        return ["chat", "vision"] if self.projector else ["chat"]


def is_projector(info: dict[str, Any]) -> bool:
    return info.get("general.architecture") == "clip" or info.get("general.type") == "mmproj"


def is_model(info: dict[str, Any]) -> bool:
    return (
        bool(info.get("general.architecture"))
        and not is_projector(info)
        and info.get("general.type", "model") == "model"  # Not a LoRA adapter, for example.
    )


def _projector_for(model: dict[str, Any], projectors: list[tuple[Path, dict[str, Any]]]) -> Path | None:
    """Pick the projector that was made for this model: both agree on the size of a token."""
    width = model.get(f"{model.get('general.architecture')}.embedding_length")
    for path, info in projectors:
        if width and info.get("clip.vision.projection_dim") == width:
            return path
    return None


class ModelFolder:
    """GGUF files that the user keeps in the models folder, also in folders inside it."""

    source = "models-folder"

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def models(self) -> list[LocalModel]:
        if not self.root.is_dir():
            return []
        folders: dict[Path, list[tuple[Path, dict[str, Any]]]] = {}
        for path in sorted(self.root.rglob("*")):
            if path.suffix.lower() != ".gguf" or not path.is_file():
                continue
            try:
                folders.setdefault(path.parent, []).append((path, read_metadata(path)))
            except (OSError, InvalidGGUF) as exc:
                logger.warning("%s is not a usable model: %s", path.name, exc)
        found = []
        for files in folders.values():
            projectors = [item for item in files if is_projector(item[1])]
            for path, info in files:
                model = self._model(path, info, projectors) if is_model(info) else None
                if model:
                    found.append(model)
        return found

    def remove(self, model: LocalModel) -> None:
        for path in model.files:
            path.unlink(missing_ok=True)
        place = model.path.parent
        if place == self.root:
            return
        # A model that has its own folder leaves nothing behind there.
        if model.projector and list(place.iterdir()) == [model.projector]:
            model.projector.unlink()
        if not any(place.iterdir()):
            place.rmdir()

    def _model(self, path: Path, info: dict[str, Any], projectors) -> LocalModel | None:
        files, name = (path,), path.stem
        shard = SHARD.search(name)
        if shard:
            if int(shard[1]) != 1:
                return None  # The engine finds the other parts from the first one.
            name = name[: shard.start()]
            files = tuple(path.with_name(f"{name}-{n:05}-of-{shard[2]}{path.suffix}") for n in range(1, int(shard[2]) + 1))
            if not all(item.is_file() for item in files):
                logger.warning("%s is missing some of its parts.", name)
                return None
        relative = path.relative_to(self.root).with_name(name).as_posix()
        return LocalModel(f"gguf:{relative}", name, path, self.source, files, _projector_for(info, projectors), info=info)


def ollama_store() -> Path:
    configured = os.environ.get("OLLAMA_MODELS", "").strip()
    return Path(configured) if configured else Path.home() / ".ollama" / "models"


class OllamaStore:
    """Models that Ollama downloaded. Only read: they belong to Ollama."""

    source = "ollama-store"

    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root) if root else ollama_store()

    def models(self) -> list[LocalModel]:
        manifests = self.root / "manifests"
        if not manifests.is_dir():
            return []
        found = []
        for path in sorted(manifests.rglob("*")):
            try:
                model = self._model(path, path.relative_to(manifests).parts) if path.is_file() else None
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                logger.warning("The Ollama model %s could not be read: %s", path.name, exc)
                continue
            if model:
                found.append(model)
        return found

    def _model(self, manifest: Path, parts: tuple[str, ...]) -> LocalModel | None:
        if len(parts) != 4:
            return None
        host, owner, model_name, tag = parts
        name = f"{model_name}:{tag}"
        if owner != "library" or host != _OLLAMA_REGISTRY:
            name = f"{owner}/{name}"
        if host != _OLLAMA_REGISTRY:
            name = f"{host}/{name}"
        if name.startswith("darllm-"):
            return None  # A copy that DarLLM itself once made of a package.
        layers: dict[str, list[Path]] = {}
        for layer in json.loads(manifest.read_text(encoding="utf-8")).get("layers") or []:
            kind = str(layer.get("mediaType", "")).rpartition(".")[2]
            if kind in {"model", "projector", "adapter"}:
                digest = str(layer["digest"])
                if not _DIGEST.fullmatch(digest):
                    raise ValueError("a layer has a wrong name")
                layers.setdefault(kind, []).append(self.root / "blobs" / digest.replace(":", "-"))
        if len(layers.get("model", [])) != 1 or "adapter" in layers:
            return None
        path, projectors = layers["model"][0], layers.get("projector", [])
        if not all(item.is_file() for item in [path, *projectors]):
            return None  # A download that is not finished.
        info = read_metadata(path)
        if not is_model(info) or any(".vision." in key for key in info):
            return None  # Ollama packs some vision models in one file, which only Ollama can read.
        projector = projectors[0] if projectors else None
        return LocalModel(f"gguf:ollama/{name}", name, path, self.source, (path,), projector, f"local:{name}", info)


class PackageStore:
    """Models that were imported into DarLLM."""

    source = "local-zip"

    def __init__(self, packages: ModelPackageManager) -> None:
        self.packages = packages

    def models(self) -> list[LocalModel]:
        found = []
        for record in self.packages.all():
            if record.get("installed"):
                try:
                    found.append(self.model(str(record["id"])))
                except (OSError, InvalidGGUF) as exc:
                    logger.warning("The package %s could not be read: %s", record["id"], exc)
        return found

    def model(self, package_id: str) -> LocalModel:
        record = self.packages.get(package_id)
        folder = record.get("install_dir")
        files = sorted(Path(str(folder)).rglob("*.gguf")) if folder else []
        if len(files) != 1:
            raise InvalidGGUF("An installed package must hold exactly one GGUF file.")
        info = read_metadata(files[0])
        if not is_model(info):
            raise InvalidGGUF("This GGUF file is only a part of a model, not a model that can answer.")
        name = str(record.get("name") or package_id)
        return LocalModel(f"package:{package_id}", name, files[0], self.source, tuple(files), info=info)
