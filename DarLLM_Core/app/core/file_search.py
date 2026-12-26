from __future__ import annotations

import logging
import time

logger = logging.getLogger(__name__)

from pathlib import Path
from typing import Any

from app.core.pdf_engine import PDFEngine


class FileSearchEngine:
    """Lightweight local filename/content search for text and PDFs."""

    TEXT_EXTENSIONS = {
        ".txt", ".md", ".py", ".js", ".ts", ".java", ".cpp",
        ".c", ".h", ".hpp", ".json", ".xml", ".yaml", ".yml",
        ".csv", ".log", ".ini", ".cfg", ".html", ".css",
    }

    # Core's own records inside the workspace. They list file names, so they match everything.
    INTERNAL_NAMES = {"index.json", "index.lock"}
    CONTENT_SECONDS = 20.0

    def __init__(self, pdf_engine: PDFEngine | None = None, base_dir: Path | None = None) -> None:
        self.pdf_engine = pdf_engine or PDFEngine()
        self.path_policy = None
        self.base_dir = Path(base_dir).resolve() if base_dir is not None else None

    def _resolve_root(self, root: str | Path) -> Path:
        root_path = Path(root).expanduser().resolve()
        if self.path_policy is not None:
            return self.path_policy.resolve_search_root(root_path)
        if self.base_dir is not None:
            workspace = (self.base_dir / "data" / "workspace").resolve()
            try:
                root_path.relative_to(workspace)
            except ValueError as exc:
                raise PermissionError("Search is restricted to DarLLM's managed workspace.") from exc
        return root_path

    def search(
        self,
        query: str,
        root: str | Path,
        max_results: int = 20,
    ) -> list[dict[str, Any]]:
        query = query.strip()
        if not query:
            return []

        root_path = self._resolve_root(root)
        if not root_path.exists():
            raise FileNotFoundError(f"Search root does not exist: {root_path}")

        query_lower = query.lower()
        results: list[dict[str, Any]] = []

        found = root_path.rglob("*") if root_path.is_dir() else [root_path]
        candidates = [
            path for path in found if path.is_file() and path.name.lower() not in self.INTERNAL_NAMES
        ]
        # A match in the name is cheap to find, so those come first if time runs out.
        candidates.sort(key=lambda path: query_lower not in path.name.lower())
        deadline = time.monotonic() + self.CONTENT_SECONDS

        for path in candidates:
            suffix = path.suffix.lower()
            score = 5 if query_lower in path.name.lower() else 0
            matched_text = ""

            try:
                if time.monotonic() > deadline:
                    if not score:
                        logger.warning("The search stopped reading files after %s seconds.", self.CONTENT_SECONDS)
                        break
                    haystack = ""
                elif suffix == ".pdf":
                    extracted = self.pdf_engine.extract_text(path, max_chars=50_000)
                    haystack = extracted["text"]
                elif suffix in self.TEXT_EXTENSIONS:
                    haystack = path.read_text(encoding="utf-8", errors="ignore")
                    haystack = haystack[:100_000]
                else:
                    haystack = ""  # A picture or a program can still match by its name.
            except Exception:
                logger.warning("The text of %s could not be searched.", path, exc_info=True)
                haystack = ""

            haystack_lower = haystack.lower()
            if query_lower in haystack_lower:
                score += 10
                position = haystack_lower.find(query_lower)
                matched_text = haystack[max(0, position - 100):position + 200]

            if score:
                results.append({
                    "path": str(path),
                    "name": path.name,
                    "extension": suffix,
                    "score": score,
                    "match": matched_text,
                })

        results.sort(
            key=lambda item: (-item["score"], item["name"].lower())
        )
        return results[:max_results]
