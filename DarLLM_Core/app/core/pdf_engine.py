from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from pypdf import PdfReader

from app.core.pdf_text import page_texts


class PDFEngine:
    """PDF text and metadata extraction engine."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = Path(base_dir).resolve() if base_dir is not None else None
        self.workspace = ((self.base_dir / "data" / "workspace").resolve()
                          if self.base_dir is not None else None)

    def _resolve_path(self, path: str | Path) -> Path:
        pdf_path = Path(path).expanduser().resolve()
        if self.workspace is not None:
            try:
                pdf_path.relative_to(self.workspace)
            except ValueError as exc:
                raise PermissionError("PDF access is restricted to DarLLM's managed workspace.") from exc
        return pdf_path

    def inspect(self, path: str | Path) -> dict[str, Any]:
        pdf_path = self._resolve_path(path)

        if not pdf_path.exists():
            raise FileNotFoundError(f"PDF does not exist: {pdf_path}")
        if not pdf_path.is_file():
            raise ValueError(f"Not a file: {pdf_path}")
        if pdf_path.suffix.lower() != ".pdf":
            raise ValueError(f"Not a PDF file: {pdf_path}")

        reader = PdfReader(str(pdf_path))

        return {
            "path": str(pdf_path),
            "name": pdf_path.name,
            "pages": len(reader.pages),
            "encrypted": bool(reader.is_encrypted),
            "metadata": self._metadata(reader),
        }

    def _metadata(self, reader: PdfReader) -> dict[str, str]:
        raw = reader.metadata
        if not raw:
            return {}

        result: dict[str, str] = {}
        for key, value in raw.items():
            clean_key = str(key).lstrip("/")
            result[clean_key] = str(value)
        return result

    def page_list(
        self,
        path: str | Path,
        max_chars: int,
        progress: Callable[[int, int], None] | None = None,
    ) -> tuple[list[str], int, bool]:
        """Return the text of each page, how many pages there are, and whether some were left out."""
        pdf_path = self._resolve_path(path)
        page_count = 0
        pages: list[str] = []
        total_chars = 0
        truncated = False

        reader = PdfReader(str(pdf_path))

        def refuse_extreme_page(index: int) -> None:
            if not reader.is_encrypted and (contents := reader.pages[index].get_contents()) is not None:
                contents.get_data()  # pypdf refuses a page that unpacks to an extreme size.

        for page_count, text in page_texts(pdf_path, refuse_extreme_page):
            if total_chars + len(text) > max_chars:
                remaining = max_chars - total_chars
                if remaining > 0:
                    pages.append(text[:remaining])
                truncated = True
                break

            pages.append(text)
            total_chars += len(text)
            if progress is not None:
                progress(len(pages), page_count)

        return pages, page_count, truncated

    def extract_text(
        self,
        path: str | Path,
        max_chars: int = 300_000,
    ) -> dict[str, Any]:
        if max_chars <= 0:
            raise ValueError("max_chars must be positive.")
        pdf_path = self._resolve_path(path)

        if not pdf_path.exists():
            raise FileNotFoundError(f"PDF does not exist: {pdf_path}")
        if not pdf_path.suffix.lower() == ".pdf":
            raise ValueError(f"Not a PDF file: {pdf_path}")

        pages, page_count, truncated = self.page_list(pdf_path, max_chars)

        combined = "\n\n".join(
            f"--- Page {index + 1} ---\n{page}"
            for index, page in enumerate(pages)
        )

        return {
            "path": str(pdf_path),
            "name": pdf_path.name,
            "pages": page_count,
            "extracted_pages": len(pages),
            "characters": len(combined),
            "truncated": truncated,
            "text": combined,
        }
