"""Facts about files that several parts of Core must agree on."""
from __future__ import annotations

import logging

try:
    import pi_heif
except ImportError:
    pi_heif = None
    logging.getLogger(__name__).warning("pi-heif is not installed, so HEIC pictures cannot be opened.")
else:
    pi_heif.register_heif_opener()  # Pillow does not open the pictures of an iPhone by itself.

# The kinds a vision model receives as a picture instead of text.
IMAGE_EXTENSIONS = frozenset({
    ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".heic", ".heif", ".avif", ".tif", ".tiff",
})
# What a listening model writes down. A video counts for its sound.
RECORDINGS = frozenset({
    ".mp3", ".wav", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".flac", ".wma", ".amr", ".3gp",
    ".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".wmv",
})
# Only these decoders may open a picture; Pillow knows many more, some rarely tested.
IMAGE_FORMATS = ("PNG", "JPEG", "WEBP", "BMP", "GIF", "AVIF", "TIFF", *(("HEIF",) if pi_heif else ()))


MAX_PIXELS = 120_000_000  # More than any phone takes; a tiny file can claim far more.


class UnreadableFile(Exception):
    """The reason a file has no text, worded for the model, with a code for screens."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
