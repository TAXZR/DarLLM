"""Whether scanned pages can be read here. Looking does not load the program that reads them."""
from __future__ import annotations

from importlib.util import find_spec
from pathlib import Path

LANGUAGES = ("ara", "eng")


def languages_ready(folder: Path) -> bool:
    return all((folder / f"{name}.traineddata").is_file() for name in LANGUAGES) and find_spec("tesserocr") is not None
