from __future__ import annotations

from pathlib import Path

from app.core.file_manager import FileManager
from app.core.path_policy import PathPolicy


def run(context: dict, arguments: dict):
    path = arguments.get("path") or arguments.get("input")
    if not path:
        raise ValueError("No file path was provided.")
    data_root = Path(context.get("data_dir") or context["base_dir"])
    return FileManager(data_root).ingest(PathPolicy(data_root).resolve_managed(path))
