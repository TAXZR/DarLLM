"""What can be done to a file: which steps there are, and whether one that was asked for makes sense.

A step comes from a button in the window or from the chat model, which read the
user's words. Both go through ``check``, so nothing else ever reaches the tools.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from app.core.file_types import IMAGE_EXTENSIONS, RECORDINGS

PICTURES = ("jpg", "png", "webp", "avif", "gif", "bmp", "tiff")
VIDEOS = ("mp4", "webm", "gif")
SOUNDS = ("mp3", "m4a", "wav", "ogg", "flac")
MAX_STEPS = 4
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_SAME = {"jpeg": "jpg", "tif": "tiff", "opus": "ogg", "oga": "ogg", "aac": "m4a", "wave": "wav"}


class EditProblem(Exception):
    """Why a file could not be changed, as a sentence for the user."""


class BadStep(ValueError):
    """This is not a step that DarLLM knows."""


def kind(path: str | Path) -> str:
    """Return "pdf", "picture", "recording" or "" for a file that has no tools."""
    suffix = Path(path).suffix.lower()
    if suffix == ".pdf":
        return "pdf"
    return "picture" if suffix in IMAGE_EXTENSIONS else "recording" if suffix in RECORDINGS else ""


def _number(low: float, high: float) -> Callable[[Any], float]:
    def read(value: Any) -> float:
        if isinstance(value, bool):
            raise BadStep("A number is needed.")
        try:
            number = float(str(value).translate(_DIGITS).strip().rstrip("%"))
        except ValueError:
            raise BadStep("A number is needed.") from None
        if not low <= number <= high:
            raise BadStep(f"The number must be between {low} and {high}.")
        return number

    return read


def _whole(low: int, high: int) -> Callable[[Any], int]:
    read = _number(low, high)
    return lambda value: round(read(value))


def _one_of(*allowed: str) -> Callable[[Any], str]:
    def read(value: Any) -> str:
        name = str(value).strip().lower().lstrip(".")
        name = _SAME.get(name, name)
        if name not in allowed:
            raise BadStep(f"Choose one of {', '.join(allowed)}.")
        return name

    return read


def _turn(value: Any) -> int:
    degrees = {"right": 90, "left": 270}.get(str(value).strip().lower())
    degrees = _whole(-360, 360)(value) % 360 if degrees is None else degrees
    if degrees not in {90, 180, 270}:
        raise BadStep("Turn by 90, 180 or 270 degrees.")
    return degrees


_PAGE = r"(?:\d{1,6}|last)"
_PART = rf"(?:{_PAGE}(?:-{_PAGE}?)?|-{_PAGE})"
_PAGES = re.compile(rf"(?:{_PART}?,)*{_PART}?")


def _pages(value: Any) -> str:
    text = ",".join(map(str, value)) if isinstance(value, list) else str(value)
    text = text.translate(_DIGITS).lower().replace("،", ",").replace("–", "-")
    # Only beside a comma or a dash: "3 5" is not page 35.
    text = re.sub(r"\s*([,-])\s*", r"\1", text).strip().strip(",")
    if len(text) > 2000 or not _PAGES.fullmatch(text):
        raise BadStep("Pages look like 1-3,5,last.")
    return text


def _time(value: Any) -> float:
    """Read 90, "1:30" or "0:01:30.5" as seconds. Below zero counts from the end."""
    text = str(value).translate(_DIGITS).strip()
    found = None if isinstance(value, bool) else re.fullmatch(r"(-?)(?:(\d{1,3}):)?(?:(\d{1,4}):)?(\d{1,6}(?:\.\d+)?)", text)
    if not found:
        raise BadStep("A time looks like 1:30.")
    sign, first, second, seconds = found.groups()
    if first and not second:
        first, second = None, first
    total = int(first or 0) * 3600 + int(second or 0) * 60 + float(seconds)
    return -total if sign else total


def _crop(value: Any) -> tuple[float, ...]:
    """Read a shape such as "1:1", or the left, top, right and bottom edge as parts of the picture."""
    if isinstance(value, str):
        found = re.fullmatch(r"(\d{1,4}(?:\.\d+)?)\s*[:/x]\s*(\d{1,4}(?:\.\d+)?)", value.translate(_DIGITS).strip())
        if not found or not all(map(float, found.groups())) or not 0.05 <= float(found[1]) / float(found[2]) <= 20:
            raise BadStep("A shape looks like 16:9.")
        return float(found[1]), float(found[2])
    if not isinstance(value, list) or len(value) != 4:
        raise BadStep("A crop needs four edges.")
    left, top, right, bottom = map(_number(0, 1), value)
    if right - left < 0.005 or bottom - top < 0.005:
        raise BadStep("Nothing would be left of the picture.")
    return left, top, right, bottom


def _yes(value: Any) -> bool:
    if not isinstance(value, bool):
        raise BadStep("Only true or false.")
    return value


# For each tool: the files it takes, what it must be told, and what it may be told.
_SIDE = _whole(1, 20_000)
_LEVEL = _one_of("light", "strong")
_SIZE = _number(0.01, 4000)
TOOLS: dict[str, tuple[tuple[str, ...], dict[str, Callable], dict[str, Callable]]] = {
    "merge": (("pdf", "picture"), {}, {}),
    "pages": (("pdf",), {"pages": _pages}, {}),
    "delete_pages": (("pdf",), {"pages": _pages}, {}),
    "rotate_pages": (("pdf",), {"turn": _turn}, {"pages": _pages}),
    "split": (("pdf",), {"every": _whole(1, 100_000)}, {}),
    "to_pictures": (("pdf",), {}, {"format": _one_of("jpg", "png"), "pages": _pages}),
    "compress": (("pdf", "picture", "recording"), {}, {"level": _LEVEL, "size_mb": _SIZE}),
    "picture": (("picture",), {}, {
        "format": _one_of(*PICTURES), "width": _SIDE, "height": _SIDE, "percent": _number(1, 400), "crop": _crop, "turn": _turn,
    }),
    "video": (("recording",), {}, {
        "format": _one_of(*VIDEOS, *SOUNDS), "start": _time, "end": _time, "height": _whole(100, 4320), "mute": _yes, "turn": _turn,
    }),
}


def check(steps: Any) -> list[dict[str, Any]]:
    """Return the steps with their values read, or raise BadStep. The first may name its ``files`` by number from 1."""
    if not isinstance(steps, list) or not 0 < len(steps) <= MAX_STEPS:
        raise BadStep(f"Between 1 and {MAX_STEPS} steps are needed.")
    checked = []
    for number, raw in enumerate(steps):
        if not isinstance(raw, dict) or not isinstance(raw.get("tool"), str) or raw["tool"] not in TOOLS:
            raise BadStep("There is no such tool.")
        _, needed, optional = TOOLS[raw["tool"]]
        given = {name: value for name, value in raw.items() if value is not None and name not in {"tool", "files"}}
        if needed.keys() - given.keys() or given.keys() - needed.keys() - optional.keys():
            raise BadStep(f"{raw['tool']} does not work with these values.")
        step = {name: (needed.get(name) or optional[name])(value) for name, value in given.items()}
        if raw["tool"] in {"picture", "video"} and not step:
            raise BadStep(f"{raw['tool']} needs to know what to change.")
        if raw.get("files") and not number:
            files = raw["files"]
            if not isinstance(files, list) or any(type(item) is not int or item < 1 for item in files):
                raise BadStep("Files are named by their numbers.")
            step["files"] = list(dict.fromkeys(files))
        checked.append({"tool": raw["tool"], **step})
    return checked


def pages(text: str, count: int) -> list[int]:
    """Return the pages that a text such as "3,1,5-last" names, from zero and in that order."""
    found: list[int] = []
    for part in filter(None, text.split(",")):
        begin, dash, end = part.partition("-")
        first = _page(begin, count) if begin else 1
        last = (_page(end, count) if end else count) if dash else first
        found.extend(range(first - 1, last) if first <= last else range(first - 1, last - 2, -1))
    if not found:
        raise EditProblem("ما عرفت أي صفحات تقصد. اكتبها كذا: 1-3,5")
    return found


def _page(text: str, count: int) -> int:
    number = count if text == "last" else int(text)
    if not 1 <= number <= count:
        raise EditProblem(f"الملف فيه {counted(count, 'صفحة وحدة', 'صفحتين', 'صفحات', 'صفحة')} بس، فما لقيت صفحة {number}.")
    return number


def counted(number: int, one: str, two: str, few: str, many: str) -> str:
    """Put a number and its noun together the way Arabic counts."""
    return one if number == 1 else two if number == 2 else f"{number} {few if 3 <= number % 100 <= 10 else many}"


def size(number: int) -> str:
    return f"{number / 1e6:.1f} MB" if number >= 1e6 else f"{max(1, round(number / 1e3))} KB"


def own_format(path: Path) -> str:
    """Return the format of a picture to write when none was asked for."""
    name = path.suffix.lower()[1:]
    name = _SAME.get(name, name)
    return name if name in PICTURES else "jpg"
