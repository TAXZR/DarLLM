"""What Pillow may open. Importing this loads the decoders, so only the reader does (app/reader)."""
from __future__ import annotations

import logging

try:
    import pi_heif
except ImportError:
    pi_heif = None
    logging.getLogger(__name__).warning("pi-heif is not installed, so HEIC pictures cannot be opened.")
else:
    pi_heif.register_heif_opener()  # Pillow does not open the pictures of an iPhone by itself.

# Only these decoders may open a picture; Pillow knows many more, some rarely tested.
IMAGE_FORMATS = ("PNG", "JPEG", "WEBP", "BMP", "GIF", "AVIF", "TIFF", *(("HEIF",) if pi_heif else ()))
