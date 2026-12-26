"""Changes PDF files with PDFium and pypdf. Every function writes a new file."""
from __future__ import annotations

import io
import logging
from collections.abc import Callable
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as raw
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, IndirectObject, NameObject, NumberObject, StreamObject

from app.core.pdf_text import PDFIUM_LOCK, EncryptedPdfError, open_document
from app.core.turn import Turn
from app.edit.picture import flat, opened
from app.edit.steps import EditProblem

logger = logging.getLogger(__name__)

_A4_INCHES = 11.69
_MAX_SIDE = 10_000  # Of a page as a picture. A page can claim any size.
# The longest side of a picture on a page, and the quality of its JPEG.
_LEVELS = {"light": (2000, 72), "strong": (1240, 50)}


def document(path: Path) -> pdfium.PdfDocument:
    """Open with PDFium. The caller holds its lock and closes the document."""
    try:
        return open_document(path)
    except EncryptedPdfError as exc:
        raise EditProblem(f"«{path.name}» محمي بكلمة سر، فما أقدر أفتحه. احفظ نسخة منه بدون كلمة سر وجرب.") from exc
    except ValueError as exc:
        raise EditProblem(f"«{path.name}» خربان أو ما هو PDF صحيح، فما قدرت أفتحه.") from exc


def count(path: Path) -> int:
    with PDFIUM_LOCK:
        opened_file = document(path)
        try:
            return len(opened_file)
        finally:
            opened_file.close()


def take(path: Path, wanted: list[int], target: Path) -> None:
    """Write a PDF with these pages, in this order."""
    with PDFIUM_LOCK:
        source, made = document(path), pdfium.PdfDocument.new()
        try:
            made.import_pages(source, wanted)
            made.save(str(target))
        finally:
            made.close()
            source.close()


def rotate(path: Path, wanted: set[int], degrees: int, target: Path) -> None:
    with PDFIUM_LOCK:
        source = document(path)
        try:
            for index in sorted(wanted):
                page = source[index]
                page.set_rotation((page.get_rotation() + degrees) % 360)
                page.close()
            source.save(str(target), flags=raw.FPDF_REMOVE_SECURITY)
        finally:
            source.close()


def _reader(path: Path) -> PdfReader:
    """Open with pypdf. A file that anyone may open can still be locked against changes, which pypdf cannot read."""
    with PDFIUM_LOCK:
        source = document(path)
        try:
            if raw.FPDF_GetSecurityHandlerRevision(source.raw) == -1:
                return PdfReader(path)
            plain = io.BytesIO()
            source.save(plain, flags=raw.FPDF_REMOVE_SECURITY)
        finally:
            source.close()
    return PdfReader(plain)


def merge(paths: list[Path], target: Path, turn: Turn) -> int:
    """Put PDFs and pictures into one PDF, and return its number of pages."""
    writer = PdfWriter()
    for number, path in enumerate(paths, 1):
        turn.check()
        turn.report("edit_files", number, len(paths))
        if path.suffix.lower() == ".pdf":
            writer.append(_reader(path))
        else:
            writer.append(_page_of(path, turn))
    writer.write(target)
    return len(writer.pages)


def _page_of(path: Path, turn: Turn) -> io.BytesIO:
    """Return a PDF with the picture, as large as a sheet of paper. A TIFF from a scanner can hold many sheets."""
    whole = PdfWriter()
    with opened(path) as image:
        for index in range(getattr(image, "n_frames", 1) if image.format == "TIFF" else 1):
            turn.check()
            image.seek(index)
            picture, page = flat(image), io.BytesIO()
            picture.save(page, "PDF", resolution=max(picture.size) / _A4_INCHES, quality=92)
            whole.append(page)
    made = io.BytesIO()
    whole.write(made)
    return made


def pictures(path: Path, wanted: list[int], name: Callable[[int], Path], turn: Turn, dpi: int = 200) -> list[Path]:
    """Write each page as a picture, to the file that ``name`` gives for it."""
    made = []
    for number, index in enumerate(wanted, 1):
        turn.check()
        turn.report("edit_pages", number, len(wanted))
        with PDFIUM_LOCK:
            source = document(path)
            try:
                page = source[index]
                side = max(page.get_width(), page.get_height(), 1)
                image = page.render(scale=min(dpi / 72, _MAX_SIDE / side)).to_pil().copy()
                page.close()
            finally:
                source.close()
        target = name(index)
        image.convert("RGB").save(target, dpi=(dpi, dpi), **({"quality": 90} if target.suffix == ".jpg" else {}))
        made.append(target)
    return made


def compress(path: Path, target: Path, level: str, turn: Turn) -> None:
    """Make the pictures on the pages smaller. Text and drawings stay sharp, because they are not touched."""
    side, quality = _LEVELS[level]
    writer = PdfWriter(clone_from=_reader(path))
    objects = [item for item in writer._objects if isinstance(item, StreamObject)]
    masks = {
        item.raw_get(key).idnum
        for item in objects for key in ("/SMask", "/Mask")
        if key in item and isinstance(item.raw_get(key), IndirectObject)
    }
    images = [
        item for item in objects
        if item.get("/Subtype") == "/Image" and item.indirect_reference and item.indirect_reference.idnum not in masks
    ]
    for number, item in enumerate(images, 1):
        turn.check()
        if number % 5 == 1:
            turn.report("edit_shrink", number, len(images))
        try:
            _shrink(item, side, quality)
        except Exception:
            logger.info("A picture in a PDF stays as it is.", exc_info=True)
    for page in writer.pages:
        turn.check()
        page.compress_content_streams()
    writer.compress_identical_objects()
    writer.write(target)


def _shrink(item: StreamObject, side: int, quality: int) -> None:
    if item.get("/ImageMask") or item.get("/BitsPerComponent") != 8 or "/Matte" in (item.get("/SMask") or {}):
        return
    if isinstance(item.get("/Mask"), ArrayObject):
        return  # It names colors that must stay exact.
    kinds = item.get("/Filter")
    kinds = [kinds] if isinstance(kinds, NameObject) else list(kinds or [])
    parts = _parts(item.get("/ColorSpace"))
    mode = {1: "L", 3: "RGB"}.get(parts)
    if not mode:
        return
    if kinds == ["/DCTDecode"]:
        image = Image.open(io.BytesIO(item._data), formats=("JPEG",))
        if image.mode != mode:
            return
    elif all(name in {"/FlateDecode", "/LZWDecode"} for name in kinds):
        width, height = int(item["/Width"]), int(item["/Height"])
        if width * height < 10_000:
            return
        image = Image.frombytes(mode, (width, height), item.get_data())
    else:
        return
    image.thumbnail((side, side), Image.Resampling.LANCZOS)
    small = io.BytesIO()
    image.save(small, "JPEG", quality=quality, optimize=True)
    if len(small.getvalue()) > len(item._data) * 0.9:
        return
    item._data = small.getvalue()
    if hasattr(item, "decoded_self"):
        item.decoded_self = None
    item[NameObject("/Filter")] = NameObject("/DCTDecode")
    item.pop("/DecodeParms", None)
    item[NameObject("/Width")] = NumberObject(image.width)
    item[NameObject("/Height")] = NumberObject(image.height)


def _parts(space: object) -> int:
    """Return how many numbers one dot has, or 0 for a color space that is left alone."""
    if isinstance(space, IndirectObject):
        space = space.get_object()
    if isinstance(space, NameObject):
        return {"/DeviceGray": 1, "/DeviceRGB": 3}.get(str(space), 0)
    if isinstance(space, ArrayObject) and space:
        if space[0] == "/ICCBased":
            return int(space[1].get_object().get("/N", 0))
        return {"/CalGray": 1, "/CalRGB": 3}.get(str(space[0]), 0)
    return 0
