from __future__ import annotations

from pathlib import Path

from app.core.pdf_engine import PDFEngine
from app.core.path_policy import PathPolicy


def run(context: dict, arguments: dict):
    path = arguments.get("path") or arguments.get("input")
    if not path:
        raise ValueError("No PDF path was provided.")
    data_root = Path(context.get("data_dir", context["base_dir"]))
    max_chars = int(arguments.get("max_chars", 300_000))
    return PDFEngine().extract_text(
        PathPolicy(data_root).resolve_managed(path),
        max_chars=max_chars,
    )
