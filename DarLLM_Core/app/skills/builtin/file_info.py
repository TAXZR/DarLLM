from __future__ import annotations

from pathlib import Path

from app.core.path_policy import PathPolicy


def run(context: dict, arguments: dict) -> dict:
    raw_path = str(arguments.get("path") or arguments.get("input") or "").strip()
    if not raw_path:
        raise ValueError("No file path was provided.")
    data_root = context.get("data_dir", context["base_dir"])
    path = PathPolicy(Path(data_root)).resolve_managed(raw_path)
    if not path.exists():
        raise FileNotFoundError(f"Path does not exist: {path}")
    return {
        "path": str(path),
        "name": path.name,
        "is_file": path.is_file(),
        "is_directory": path.is_dir(),
        "size_bytes": path.stat().st_size if path.is_file() else None,
        "suffix": path.suffix,
    }
