"""Hands pictures to chat models, which open fewer kinds than DarLLM does."""
from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageOps

from app.core.file_types import IMAGE_FORMATS

# Ollama opens the other kinds by itself.
CONVERTED = frozenset({".heic", ".heif", ".avif", ".tif", ".tiff"})


def for_model(path: Path) -> tuple[str, bytes]:
    """Return ``("jpeg" or "png", content)``, the kinds that every engine reads by itself."""
    raw = path.read_bytes()
    if raw.startswith(b"\x89PNG"):
        return "png", raw
    if raw.startswith(b"\xff\xd8"):
        return "jpeg", raw
    output = io.BytesIO()
    with Image.open(io.BytesIO(raw), formats=IMAGE_FORMATS) as image:
        upright = ImageOps.exif_transpose(image)
        if image.format not in {"HEIF", "AVIF"} or upright.has_transparency_data:
            upright.convert("RGBA").save(output, "PNG")
            return "png", output.getvalue()
        # A large photo would take many times the room as PNG.
        upright.convert("RGB").save(output, "JPEG", quality=92)
        return "jpeg", output.getvalue()
