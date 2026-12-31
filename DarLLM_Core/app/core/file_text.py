"""Read the text of one file, whatever its type. Only the reader does this (app/reader), never Core itself."""
from __future__ import annotations

import codecs
from pathlib import Path
from typing import Iterable

from PIL import Image, ImageOps

from app.core.archive_text import MAX_DEPTH, archive_text
from app.core.file_types import ARCHIVES, FROM_PICTURE, IMAGE_EXTENSIONS, MAX_PIXELS, RECORDINGS, TRUNCATED, UnreadableFile
from app.core.image_kinds import IMAGE_FORMATS
from app.core.ocr import PAGE_WIDTH, Ocr
from app.core.office_text import docx_lines, pptx_lines, xlsx_lines
from app.core.pdf_engine import PDFEngine
from app.core.pdf_text import EncryptedPdfError, render_page
from app.core.turn import Turn


def read_text(
    path: Path,
    pdf_engine: PDFEngine,
    limit: int,
    ocr: Ocr | None = None,
    turn: Turn | None = None,
    depth: int = 0,
) -> str:
    """Return the text of a file. It ends with ``TRUNCATED`` when some of it was left out."""
    suffix = path.suffix.lower()
    turn = turn or Turn()
    if suffix == ".pdf":
        text, cut = _pdf(path, pdf_engine, limit, ocr, turn)
    elif suffix in {".docx", ".docm"}:
        text, cut = _collect(docx_lines(path), limit)
    elif suffix in {".pptx", ".pptm"}:
        text, cut = _collect(pptx_lines(path), limit)
    elif suffix in {".xlsx", ".xlsm"}:
        text, cut = _collect(xlsx_lines(path, limit), limit)
    elif suffix in IMAGE_EXTENSIONS:
        text, cut = _picture(path, ocr), False
    elif suffix in RECORDINGS:
        raise UnreadableFile("recording", "It is a recording. Attach it by itself to have it written down.")
    elif suffix in ARCHIVES:
        if depth >= MAX_DEPTH:
            raise UnreadableFile("unsupported", "It is an archive inside too many others.")
        # The unpacked copies are outside the workspace that ``pdf_engine`` may be tied to.
        text, cut = archive_text(
            path, limit, lambda file, left: read_text(file, PDFEngine(), left, ocr, turn, depth + 1), turn
        )
    else:
        text, cut = _plain(path, limit)
    text = text.strip()
    if not text:
        raise UnreadableFile("empty", "The file has no text in it.")
    return text[:limit].rstrip() + TRUNCATED if cut or len(text) > limit else text


def _pdf(path: Path, pdf_engine: PDFEngine, limit: int, ocr: Ocr | None, turn: Turn) -> tuple[str, bool]:
    def reached(done: int, total: int) -> None:
        turn.check()
        if total >= 100 and done % 10 == 0:  # Shorter ones are read in a moment.
            turn.report("pages", done, total)

    try:
        pages, count, cut = pdf_engine.page_list(path, limit + 1, reached)
    except EncryptedPdfError as exc:
        raise UnreadableFile("encrypted", "This PDF is protected with a password.") from exc
    scans = [index for index, page in enumerate(pages) if sum(map(str.isalnum, page)) < 10]
    marks = dict.fromkeys(scans, "")
    if scans and ocr is not None and ocr.installed:
        used = sum(map(len, pages))
        turn.report("scan", 0, len(scans))
        pictures = (render_page(path, index, PAGE_WIDTH)[1] for index in scans)
        reading = ocr.read_all(pictures)
        try:
            for done, (index, text) in enumerate(zip(scans, reading), 1):
                turn.check()
                turn.report("scan", done, len(scans))
                if text:
                    pages[index], marks[index] = text, f" {FROM_PICTURE}"
                    used += len(text)
                if used > limit:
                    cut = True
                    break
        finally:
            reading.close()
    if not "".join(pages).strip():
        if ocr is not None and ocr.installed:
            raise UnreadableFile("scan", "This PDF has pages of pictures only (a scan), and no clear words were found in them.")
        raise UnreadableFile(
            "scan",
            "This PDF has pages of pictures only (a scan), and the part of DarLLM that reads scans is not installed.",
        )
    text = "\n\n".join(
        f"--- Page {index + 1} of {count}{marks.get(index, '')} ---\n{page}" for index, page in enumerate(pages)
    )
    return text, cut


def _picture(path: Path, ocr: Ocr | None) -> str:
    """Return the words in a picture that is inside an archive."""
    if ocr is None or not ocr.installed:
        raise UnreadableFile("scan", "It is a picture. Attach it by itself to have it looked at.")
    with Image.open(path, formats=IMAGE_FORMATS) as image:
        if image.width * image.height > MAX_PIXELS:
            raise UnreadableFile("too_large", "The picture is too large to read.")
        text = ocr.read(ImageOps.exif_transpose(image))
    if not text:
        raise UnreadableFile("scan", "It is a picture without clear words. Attach it by itself to have it looked at.")
    return f"{FROM_PICTURE}\n{text}"


def _plain(path: Path, limit: int) -> tuple[str, bool]:
    size = limit * 4 + 4  # No encoding here needs more than four bytes for a letter.
    with path.open("rb") as handle:
        raw = handle.read(size + 1)
    cut, raw = len(raw) > size, raw[:size]
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return _decode(raw, "utf-16", "replace", cut), cut
    if b"\0" in raw:
        kind = path.suffix.lower() or "unknown"
        raise UnreadableFile("unsupported", f"DarLLM cannot read this type of file yet ({kind}).")
    try:
        return _decode(raw, "utf-8-sig", "strict", cut), cut
    except UnicodeDecodeError:
        pass
    text = _decode(raw, "utf-8-sig", "replace", cut)
    # A stray broken byte does not make a file old Arabic (cp1256), which breaks almost everywhere.
    if text.count("\ufffd") * 20 < sum(not letter.isascii() for letter in text):
        return text, cut
    return raw.decode("cp1256", errors="replace"), cut


def _decode(raw: bytes, encoding: str, errors: str, cut: bool) -> str:
    # The read may have stopped inside a letter; only then is the half letter left out.
    return codecs.getincrementaldecoder(encoding)(errors).decode(raw, final=not cut)


def _collect(lines: Iterable[str], limit: int) -> tuple[str, bool]:
    kept, used = [], 0
    for line in lines:
        if used > limit:
            return "\n".join(kept), True
        kept.append(line)
        used += len(line) + 1
    return "\n".join(kept), False
