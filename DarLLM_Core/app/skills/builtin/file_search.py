from __future__ import annotations

from pathlib import Path

from app.core.file_search import FileSearchEngine
from app.core.path_policy import PathPolicy


def run(context: dict, arguments: dict):
    query = str(arguments.get("query") or arguments.get("input") or "").strip()
    data_root = Path(context.get("data_dir", context["base_dir"]))
    root = PathPolicy(data_root).resolve_search_root(arguments.get("root"))
    max_results = int(arguments.get("max_results", 20))
    return FileSearchEngine().search(query=query, root=root, max_results=max_results)
