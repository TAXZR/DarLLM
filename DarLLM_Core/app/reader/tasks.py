"""What the reader can be asked to do. Only worker.py imports this, inside the box."""
from __future__ import annotations

import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

from app.core.attachment_preview import preview
from app.core.file_text import read_text
from app.core.file_types import UnreadableFile
from app.core.ocr import Ocr
from app.core.pdf_engine import PDFEngine
from app.core.turn import Turn
from app.edit import pdf, picture
from app.edit.steps import EditProblem
from app.reader import in_box_pictures as pictures

Files = list[Path]


def explained(exc: Exception) -> dict[str, str]:
    """Put an error into words that Core can turn back into one."""
    if isinstance(exc, UnreadableFile):
        return {"error": "unreadable", "code": exc.code, "text": str(exc)}
    if isinstance(exc, EditProblem):
        return {"error": "edit", "text": str(exc)}
    for kind, name in (FileNotFoundError, "missing"), (IndexError, "index"), (ValueError, "value"):
        if isinstance(exc, kind):
            return {"error": name, "text": str(exc)}
    return {"error": "other", "text": "".join(traceback.format_exception(exc))[-2000:]}


def _text(files: Files, _: Path, turn: Turn, limit: int, languages: str) -> str:
    return read_text(files[0], PDFEngine(), limit, Ocr(Path(languages)), turn)


def _preview(files: Files, _: Path, __: Turn, page: int) -> dict[str, Any]:
    return preview(files[0], PDFEngine(), page)


def _pdf_text(files: Files, _: Path, __: Turn, most: int) -> dict[str, Any]:
    return PDFEngine().extract_text(files[0], max_chars=most)


def _about_picture(files: Files, _: Path, __: Turn) -> dict[str, Any]:
    return pictures.about(files[0])


def _for_model(files: Files, folder: Path, _: Turn) -> str:
    kind, content = pictures.for_model(files[0])
    (folder / "picture").write_bytes(content)
    return kind


def _for_drawing(files: Files, folder: Path, _: Turn, side: int) -> list[int]:
    return list(pictures.for_drawing(files[0], folder / "dots", side))


def _is_blank(files: Files, _: Path, __: Turn) -> bool:
    return pictures.is_blank(files[0])


# The names of files that are made here are plain numbers. Core gives them their real ones.

def _pdf_count(files: Files, _: Path, __: Turn) -> int:
    return pdf.count(files[0])


def _pdf_take(files: Files, folder: Path, turn: Turn, parts: list[list[int]]) -> None:
    for number, wanted in enumerate(parts):
        turn.check()
        if len(parts) > 1:
            turn.report("edit_pages", number, len(parts))
        pdf.take(files[0], wanted, folder / f"{number}.pdf")


def _pdf_rotate(files: Files, folder: Path, _: Turn, wanted: list[int], degrees: int) -> None:
    pdf.rotate(files[0], set(wanted), degrees, folder / "0.pdf")


def _pdf_merge(files: Files, folder: Path, turn: Turn) -> int:
    return pdf.merge(files, folder / "0.pdf", turn)


def _pdf_pictures(files: Files, folder: Path, turn: Turn, wanted: list[int], suffix: str) -> None:
    pdf.pictures(files[0], wanted, lambda index: folder / f"{index}{suffix}", turn)


def _pdf_compress(files: Files, folder: Path, turn: Turn, level: str) -> None:
    pdf.compress(files[0], folder / "0.pdf", level, turn)


def _picture_change(files: Files, folder: Path, _: Turn, suffix: str, step: dict[str, Any]) -> list[int]:
    return list(picture.change(files[0], folder / f"0{suffix}", step))


def _picture_compress(files: Files, folder: Path, _: Turn, level: str, most: int | None) -> str:
    return picture.compress(files[0], lambda name: folder / f"0.{name}", level, most).name


TASKS: dict[str, Callable[..., Any]] = {
    "text": _text, "preview": _preview, "pdf_text": _pdf_text,
    "about_picture": _about_picture, "for_model": _for_model, "for_drawing": _for_drawing, "is_blank": _is_blank,
    "pdf_count": _pdf_count, "pdf_take": _pdf_take, "pdf_rotate": _pdf_rotate, "pdf_merge": _pdf_merge,
    "pdf_pictures": _pdf_pictures, "pdf_compress": _pdf_compress,
    "picture_change": _picture_change, "picture_compress": _picture_compress,
}
