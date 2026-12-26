"""Changes pictures with Pillow. Every function writes a new file."""
from __future__ import annotations

import io
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps, ImageSequence, UnidentifiedImageError

from app.core.file_types import IMAGE_FORMATS, MAX_PIXELS
from app.edit.steps import EditProblem

_FORMATS = {"jpg": "JPEG", "png": "PNG", "webp": "WEBP", "avif": "AVIF", "gif": "GIF", "bmp": "BMP", "tiff": "TIFF"}
_NAMES = {".jpeg": "jpg", ".tif": "tiff"}
_MOVING = {"gif", "webp"}
_LEVELS = {"light": (2560, 80), "strong": (1600, 62)}


@contextmanager
def opened(path: Path) -> Iterator[Image.Image]:
    try:
        image = Image.open(path, formats=IMAGE_FORMATS)
        if image.width * image.height > MAX_PIXELS:
            image.close()
            raise EditProblem(f"«{path.name}» أبعادها كبيرة مرة، فما أقدر أعدل عليها.")
        image.load()
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise EditProblem(f"«{path.name}» خربانة أو نوعها ما أعرفه، فما قدرت أفتحها.") from exc
    with image:
        yield image


def _moves(image: Image.Image) -> bool:
    """A photo of a phone can hold several pictures too, and only the first one is the photo."""
    return image.format in {"GIF", "WEBP", "PNG"} and getattr(image, "n_frames", 1) > 1


def flat(image: Image.Image) -> Image.Image:
    """Return it upright and without clear parts, which become white."""
    image = ImageOps.exif_transpose(image)
    if image.has_transparency_data:
        clear = image.convert("RGBA")
        image = Image.new("RGB", clear.size, "white")
        image.paste(clear, mask=clear.getchannel("A"))
        return image
    return image if image.mode in {"RGB", "L"} else image.convert("RGB")


def own_format(path: Path) -> str:
    """Return the format to write when none was asked for."""
    suffix = path.suffix.lower()
    name = _NAMES.get(suffix, suffix[1:])
    return name if name in _FORMATS else "jpg"


def change(path: Path, target: Path, step: dict[str, Any]) -> tuple[int, int]:
    """Crop, turn, resize and convert as ``step`` says, and return the new width and height."""
    name = target.suffix[1:]
    with opened(path) as image:
        if _moves(image) and name in _MOVING:
            frames, times = [], []
            for frame in ImageSequence.Iterator(image):
                times.append(frame.info.get("duration", 100))
                frames.append(_changed(frame.convert("RGBA"), step))
                if len(frames) * frames[0].width * frames[0].height > MAX_PIXELS * 4:
                    raise EditProblem(f"«{path.name}» صورة متحركة طويلة مرة، فما تكفيها الذاكرة.")
            frames[0].save(target, _FORMATS[name], save_all=True, append_images=frames[1:], duration=times,
                           loop=image.info.get("loop", 0), **({"disposal": 2} if name == "gif" else {"quality": 85}))
            return frames[0].size
        upright = ImageOps.exif_transpose(image)
        made = _changed(upright, step)
        _save(made, target, image, upright)
        return made.size


def _changed(image: Image.Image, step: dict[str, Any]) -> Image.Image:
    """The order is fixed: turn, then crop what is seen, then resize."""
    if step.get("turn"):
        image = image.rotate(-step["turn"], expand=True)
    crop = step.get("crop")
    if crop:
        image = image.crop(_box(image.size, crop))
    size = _size(image.size, step)
    if size != image.size:
        if image.mode in {"P", "1"}:
            image = image.convert("RGBA" if image.has_transparency_data else "RGB")
        image = image.resize(size, Image.Resampling.LANCZOS)
    return image


def _box(size: tuple[int, int], crop: tuple[float, ...]) -> tuple[int, int, int, int]:
    width, height = size
    if len(crop) == 2:
        # The largest part of this shape, from the middle.
        shape = crop[0] / crop[1]
        wide, high = (width, round(width / shape)) if width / height < shape else (round(height * shape), height)
        wide, high = max(1, min(wide, width)), max(1, min(high, height))
        left, top = (width - wide) // 2, (height - high) // 2
        return left, top, left + wide, top + high
    left, top = round(crop[0] * width), round(crop[1] * height)
    return left, top, max(left + 1, round(crop[2] * width)), max(top + 1, round(crop[3] * height))


def _size(size: tuple[int, int], step: dict[str, Any]) -> tuple[int, int]:
    width, height = size
    if step.get("percent"):
        width, height = width * step["percent"] / 100, height * step["percent"] / 100
    elif step.get("width") and step.get("height"):
        width, height = step["width"], step["height"]
    elif step.get("width"):
        width, height = step["width"], height * step["width"] / width
    elif step.get("height"):
        width, height = width * step["height"] / height, step["height"]
    width, height = max(1, round(width)), max(1, round(height))
    if width * height > MAX_PIXELS:
        raise EditProblem("المقاس هذا أكبر من اللي أقدر عليه.")
    return width, height


def _save(image: Image.Image, target: Path, source: Image.Image, upright: Image.Image, **options: Any) -> None:
    name = target.suffix[1:]
    if max(image.size) > (16_383 if name == "webp" else 65_000):
        raise EditProblem(f"صيغة {name.upper()} ما تتحمل صورة بهالطول. صغرها أول، أو اختر PNG.")
    if name in {"jpg", "bmp"}:
        image = flat(image)
    elif image.mode not in {"RGB", "RGBA", "L"}:
        image = image.convert("RGBA" if image.has_transparency_data else "RGB")
    about: dict[str, Any] = {}
    if name not in {"bmp", "gif"}:
        # A photo keeps its colors, and the day and place it was taken. ``upright`` lost its rotation.
        # A profile for ink (CMYK) would turn the colors of the screen into nonsense.
        fits = source.mode != "CMYK" and (image.mode == "L") == (source.mode in {"L", "LA"})
        about["icc_profile"] = source.info.get("icc_profile") if fits else None  # Left out, Pillow takes the old one.
        exif = upright.getexif()
        exif.pop(0x0112, None)
        if exif and name != "tiff":
            about["exif"] = exif.tobytes()
    if name in {"jpg", "webp", "avif"}:
        about["quality"] = 80 if name == "avif" else 90
    image.save(target, _FORMATS[name], **{**about, **options})


def compress(path: Path, name: Callable[[str], Path], level: str, most: int | None) -> Path:
    """Write a smaller copy and return its file. ``most`` is the largest size in bytes."""
    with opened(path) as image:
        if _moves(image):
            target = name(own_format(path))
            shrunk = min(1.0, 480 / max(image.size)) * 100
            change(path, target, {"percent": max(1, shrunk)})
            return target
        upright = ImageOps.exif_transpose(image)
        side, quality = _LEVELS[level]
        clear = upright.has_transparency_data
        wanted = own_format(path)
        if wanted == "png":
            # Few colors keep a screenshot sharp. A photo is far smaller as JPEG.
            small = upright.convert("RGBA" if clear else "RGB")
            small.thumbnail((side, side), Image.Resampling.LANCZOS)
            few = small.quantize(256, Image.Quantize.FASTOCTREE)
            target = name("png")
            few.save(target, "PNG", optimize=True)
            photo = _encoded(small, "jpg", quality) if not clear else b""
            fits = not most or target.stat().st_size <= most
            if fits and (clear or len(photo) * 2 > target.stat().st_size):
                return target
            target.unlink()
        kind = wanted if wanted in {"webp", "avif"} else "webp" if clear else "jpg"
        target = name(kind)
        small = upright.copy()
        small.thumbnail((side, side), Image.Resampling.LANCZOS)
        _save(small, target, image, upright, quality=quality, **({"optimize": True} if kind == "jpg" else {}))
        while most and target.stat().st_size > most:
            quality -= 12
            if quality < 35:
                quality = 60
                small = small.resize((max(1, small.width * 3 // 4), max(1, small.height * 3 // 4)), Image.Resampling.LANCZOS)
                if max(small.size) < 64:
                    raise EditProblem("ما أقدر أوصلها لهالحجم وتبقى واضحة. جرب حجم أكبر.")
            target.write_bytes(_encoded(small, kind, quality))  # Without the notes about the photo, which take room too.
        return target


def _encoded(image: Image.Image, name: str, quality: int) -> bytes:
    out = io.BytesIO()
    (flat(image) if name == "jpg" else image).save(out, _FORMATS[name], quality=quality)
    return out.getvalue()
