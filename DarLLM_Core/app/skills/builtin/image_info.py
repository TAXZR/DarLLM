from __future__ import annotations

from pathlib import Path

from app.core.image_manager import ImageManager
from app.core.path_policy import PathPolicy


def run(context: dict, arguments: dict):
    path = arguments.get("path") or arguments.get("input")
    if not path:
        raise ValueError("No image path was provided.")
    data_root = Path(context.get("data_dir", context["base_dir"]))
    return ImageManager(data_root).inspect(PathPolicy(data_root).resolve_managed(path))
