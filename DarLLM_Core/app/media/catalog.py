"""The models for pictures, recordings and speech, and the engine that runs each kind.

The list is app/resources/media_catalog.json, the strongest model of each kind
first. Every file has a fixed address, size and SHA-256. Nothing is downloaded
until the user asks for a model.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from typing import Any

from app.core.model_system.catalog import CatalogFile

KINDS = ("images", "listening", "voices")


class MediaProblem(RuntimeError):
    """Why a picture, a recording or speech did not work, with a code that the screens can explain."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class Part:
    """An archive with some files of an engine."""

    file: CatalogFile
    take: tuple[str, ...]  # Which files, as patterns. They lose their folders.


@dataclass(frozen=True, slots=True)
class Engine:
    name: str
    program: str
    parts: tuple[Part, ...]

    @property
    def size(self) -> int:
        return sum(part.file.size for part in self.parts)

    @property
    def stamp(self) -> str:
        return "\n".join(part.file.sha256 for part in self.parts) + "\n"


@dataclass(frozen=True, slots=True)
class MediaModel:
    id: str
    kind: str
    name: str
    maker: str
    about: str
    license: str
    license_url: str
    memory: int  # What it takes while it works.
    files: tuple[tuple[str, CatalogFile], ...]  # With their names on the disk.
    gpu: int = 0  # The graphics memory it needs to be fast. Without it, the processor is enough.
    cores: int = 1  # The processor threads it needs to be fast.
    arguments: tuple[str, ...] = ()
    side: int = 512  # Of the pictures it makes on a graphics card.
    edits: bool = False  # It can change a picture that the user attached.
    english: bool = False  # It does not understand other languages.

    @property
    def size(self) -> int:
        return sum(file.size for _, file in self.files)


def _file(raw: dict[str, Any]) -> CatalogFile:
    return CatalogFile(raw["url"], raw["size"], raw["sha256"])


@cache
def load() -> tuple[dict[str, Engine], tuple[MediaModel, ...]]:
    """Return the engine of each kind, and the models."""
    raw = json.loads(files("app.resources").joinpath("media_catalog.json").read_bytes())
    engines = {
        kind: Engine(item["name"], item["program"], tuple(Part(_file(part), tuple(part["take"])) for part in item["parts"]))
        for kind, item in raw["engines"].items()
    }
    models = tuple(
        MediaModel(**{
            **item,
            "files": tuple((file["name"], _file(file)) for file in item["files"]),
            "arguments": tuple(item.get("arguments", ())),
        })
        for item in raw["models"]
    )
    return engines, models
