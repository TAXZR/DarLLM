"""Show an attached file on screen: pictures and PDF pages as images, the rest as text."""
from __future__ import annotations

import base64
import io
import logging
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from app.core.archive_text import listing
from app.core.file_text import read_text
from app.core.file_types import ARCHIVES, IMAGE_EXTENSIONS, MAX_PIXELS, RECORDINGS, UnreadableFile
from app.core.image_kinds import IMAGE_FORMATS
from app.core.pdf_engine import PDFEngine
from app.core.pdf_text import EncryptedPdfError, render_page
from app.reader.in_box_pictures import readable

logger = logging.getLogger(__name__)

MAX_IMAGE_SIDE = 1800
MAX_TEXT_CHARS = 200_000


def preview(path: Path, pdf_engine: PDFEngine, page: int = 0) -> dict[str, Any]:
    """Return ``kind`` image, pages, text or none. ``problem`` is a code for "none"."""
    if not path.is_file():
        raise FileNotFoundError(path.name)
    suffix = path.suffix.lower()
    try:
        if suffix in IMAGE_EXTENSIONS:
            with readable(), Image.open(path, formats=IMAGE_FORMATS) as image:
                if image.width * image.height > MAX_PIXELS:
                    raise UnreadableFile("too_large", "The picture is too large to show.")
                image.draft("RGB", (MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))  # JPEG can unpack smaller.
                return {"kind": "image", "image": _data_url(ImageOps.exif_transpose(image))}
        if suffix == ".pdf":
            count, image = render_page(path, page)
            return {"kind": "pages", "pages": count, "image": _data_url(image)}
        if suffix in RECORDINGS:
            return {"kind": "none", "problem": "recording"}
        if suffix in ARCHIVES:
            return {"kind": "text", "text": listing(path)}
        return {"kind": "text", "text": read_text(path, pdf_engine, MAX_TEXT_CHARS)}
    except EncryptedPdfError:
        return {"kind": "none", "problem": "encrypted"}
    except UnreadableFile as exc:
        return {"kind": "none", "problem": exc.code}
    except IndexError:
        raise
    except Exception as exc:
        logger.exception("Attachment could not be shown.", exc_info=exc)
        return {"kind": "none", "problem": "damaged"}


def _data_url(image: Image.Image) -> str:
    image.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
    clear = image.mode in {"RGBA", "LA", "PA"} or "transparency" in image.info
    out = io.BytesIO()
    if clear:
        image.convert("RGBA").save(out, "PNG")
    else:
        image.convert("RGB").save(out, "JPEG", quality=88)
    kind = "png" if clear else "jpeg"
    return f"data:image/{kind};base64," + base64.b64encode(out.getvalue()).decode("ascii")
