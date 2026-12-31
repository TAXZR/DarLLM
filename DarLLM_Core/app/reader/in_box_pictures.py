"""What the reader does with a picture inside the box. Core uses pictures.py, which asks the reader."""
from __future__ import annotations

import io
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from app.core.file_types import MAX_PIXELS, UnreadableFile
from app.core.image_kinds import IMAGE_FORMATS


def for_model(path: Path) -> tuple[str, bytes]:
    """Return ``("jpeg" or "png", content)``, the kinds that every engine reads by itself.

    Those are written anew as well, so an engine never opens a file that somebody else made.
    """
    output = io.BytesIO()
    with opened(path) as image:
        upright = ImageOps.exif_transpose(image)
        if image.format not in {"HEIF", "AVIF", "JPEG", "MPO"} or upright.has_transparency_data:
            upright.convert("RGBA").save(output, "PNG")
            return "png", output.getvalue()
        # A large photo would take many times the room as PNG.
        upright.convert("RGB").save(output, "JPEG", quality=92)
        return "jpeg", output.getvalue()


@contextmanager
def readable() -> Iterator[None]:
    """Say what is wrong with a picture. Pillow has no error of its own for one that is cut off."""
    try:
        yield
    except (UnreadableFile, FileNotFoundError):
        raise
    except Image.DecompressionBombError as exc:
        raise UnreadableFile("too_large", "The picture is too large.") from exc
    except (OSError, SyntaxError, ValueError, EOFError) as exc:
        raise UnreadableFile("damaged", "The picture is damaged or of an unknown type.") from exc


def opened(path: Path) -> Image.Image:
    """Return the picture, read to its end."""
    with readable():
        image = Image.open(path, formats=IMAGE_FORMATS)
        try:
            if image.width * image.height > MAX_PIXELS:
                raise UnreadableFile("too_large", "The picture is too large.")
            image.load()
        except BaseException:
            image.close()
            raise
        return image


def about(path: Path) -> dict[str, Any]:
    with readable(), Image.open(path, formats=IMAGE_FORMATS) as image:
        frames = getattr(image, "n_frames", 1)
        return {
            "format": image.format, "width": image.width, "height": image.height, "mode": image.mode,
            "frames": frames, "animated": frames > 1,
        }


def for_drawing(path: Path, target: Path, side: int) -> tuple[int, int]:
    """Write the bare dots of the picture, no larger than ``side``, and return its size."""
    with opened(path) as image:
        upright = ImageOps.exif_transpose(image).convert("RGB")
    upright.thumbnail((side, side))
    target.write_bytes(upright.tobytes())
    return upright.size


def is_blank(path: Path) -> bool:
    """Return whether a picture has one color only."""
    with opened(path) as image:
        return all(low == high for low, high in image.convert("RGB").getextrema())
