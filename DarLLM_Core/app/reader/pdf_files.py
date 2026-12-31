"""The text of PDF files for the rest of Core, which may ask for those in its own workspace only."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from app.reader.client import ask


class PdfFiles:
    def __init__(self, data_dir: Path | None = None) -> None:
        self.workspace = (Path(data_dir) / "data" / "workspace").resolve() if data_dir is not None else None

    def extract_text(self, path: str | Path, max_chars: int = 300_000) -> dict[str, Any]:
        path = Path(path).expanduser().resolve()
        if self.workspace is not None and not path.is_relative_to(self.workspace):
            raise PermissionError("PDF access is restricted to DarLLM's managed workspace.")
        if not path.exists():
            raise FileNotFoundError(f"PDF does not exist: {path}")
        if path.suffix.lower() != ".pdf":
            raise ValueError(f"Not a PDF file: {path}")
        found = ask("pdf_text", [path], most=max_chars)
        return {**found, "path": str(path), "name": path.name, "text": str(found["text"])}
