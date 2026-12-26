"""Read the words in pictures of pages, such as a scanned PDF, with Tesseract.

It works offline and needs no AI model. The program comes with the ``tesserocr``
package; its two small language files go to Engines/tesseract
(scripts/get_tesseract.py).
"""
from __future__ import annotations

import logging
import os
import re
import sys
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from itertools import islice
from pathlib import Path
from typing import Any

from PIL import Image

logger = logging.getLogger(__name__)

LANGUAGES = ("ara", "eng")
PAGE_WIDTH = 1240  # An A4 page at 150 dots an inch. Larger pictures read worse, and slower.
UNCLEAR = 55  # Below this confidence (of 100) the words are mostly invented.
_ARABIC = re.compile("[\u0620-\u06ff]")
_LATIN = re.compile("[A-Za-z]")
_MARKS = re.compile("[\u200e\u200f\u202a-\u202e]")
_WORD_ROW = "5"  # The level of a word in Tesseract's table.


class Ocr:
    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)
        self.workers = max(1, min(6, (os.cpu_count() or 2) - 1))  # Leave the computer usable.

    @property
    def installed(self) -> bool:
        if not all((self.folder / f"{name}.traineddata").is_file() for name in LANGUAGES):
            return False
        try:
            _library()
        except ImportError:
            return False
        return True

    def read_all(self, pictures: Iterable[Image.Image]) -> Iterator[str]:
        """Yield the text of each picture in order, reading several at once.

        A picture is taken only when a place is free, so a long file does not fill the memory.
        """
        pictures = iter(pictures)
        with ThreadPoolExecutor(self.workers, thread_name_prefix="darllm-ocr") as pool:
            waiting = [pool.submit(self.read, picture) for picture in islice(pictures, self.workers * 2)]
            try:
                while waiting:
                    yield waiting.pop(0).result()
                    waiting += [pool.submit(self.read, picture) for picture in islice(pictures, 1)]
            finally:
                for job in waiting:
                    job.cancel()

    def read(self, picture: Image.Image) -> str:
        """Return the text of one picture, or "" when nothing in it can be read."""
        picture = _page_sized(picture)
        text, confidence = self._recognize(picture)
        if confidence < UNCLEAR and text:
            # Perhaps the page lies on its side or upside down.
            turns = [self._recognize(picture.rotate(angle, expand=True)) for angle in (90, 270, 180)]
            text, confidence = max([(text, confidence), *turns], key=lambda found: found[1])
        return text if confidence >= UNCLEAR else ""

    def _recognize(self, picture: Image.Image) -> tuple[str, int]:
        tesserocr = _library()
        folder = _plain_path(self.folder)
        with (
            tesserocr.PyTessBaseAPI(path=folder, lang="+".join(LANGUAGES), psm=tesserocr.PSM.AUTO) as both,
            tesserocr.PyTessBaseAPI(path=folder, lang="ara", psm=tesserocr.PSM.SINGLE_WORD) as arabic,
        ):
            both.SetImage(picture)
            both.SetSourceResolution(150)
            both.Recognize()
            lines = _lines(both.GetTSVText(0))
            arabic.SetImage(picture)
            arabic.SetSourceResolution(150)
            for words in lines:
                _repair(words, arabic, picture)
            confidences = [word["confidence"] for words in lines for word in words]
        text = "\n".join(" ".join(word["text"] for word in words) for words in lines)
        return text, round(sum(confidences) / len(confidences)) if confidences else 0


def _library() -> Any:
    # Several pages are read at once, so one page must not also use every core.
    os.environ.setdefault("OMP_THREAD_LIMIT", "1")
    import tesserocr

    return tesserocr


def _page_sized(picture: Image.Image) -> Image.Image:
    picture = picture.convert("L")
    if picture.width > PAGE_WIDTH * 1.1 and picture.height > PAGE_WIDTH:
        scale = PAGE_WIDTH / min(picture.size)
        picture = picture.resize((round(picture.width * scale), round(picture.height * scale)), Image.Resampling.LANCZOS)
    return picture


def _lines(table: str) -> list[list[dict[str, Any]]]:
    """Group the rows of Tesseract's table into lines. Its words are in reading order."""
    lines: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    for row in table.splitlines():
        cells = row.split("\t")
        if cells[0] != _WORD_ROW or len(cells) < 12:
            continue
        text = _MARKS.sub("", cells[11]).strip()
        if text:
            left, top, width, height = map(int, cells[6:10])
            word = {"text": text, "confidence": float(cells[10]), "box": (left, top, left + width, top + height)}
            lines.setdefault(tuple(cells[2:5]), []).append(word)
    return list(lines.values())


def _repair(words: list[dict[str, Any]], arabic: Any, picture: Image.Image) -> None:
    """Read doubtful Latin words of an Arabic line again as Arabic.

    With two languages, Tesseract sometimes takes a short Arabic word such as
    "أولا" for "Mol".
    """
    if 2 * sum(bool(_ARABIC.search(word["text"])) for word in words) < len(words):
        return
    for word in words:
        if word["confidence"] >= 85 or not _LATIN.search(word["text"]):
            continue
        left, top, right, bottom = word["box"]
        left, top = max(0, left - 6), max(0, top - 6)
        arabic.SetRectangle(left, top, min(picture.width, right + 6) - left, min(picture.height, bottom + 6) - top)
        text = _MARKS.sub("", arabic.GetUTF8Text()).strip()
        confidence = arabic.MeanTextConf()
        if text and all(_ARABIC.match(letter) or not letter.isalnum() for letter in text) and confidence > word["confidence"]:
            word.update(text=text, confidence=confidence)


def _plain_path(folder: Path) -> str:
    """Tesseract opens its files with the old Windows calls, which do not know every letter."""
    text = str(folder)
    if sys.platform != "win32" or text.isascii():
        return text
    import ctypes

    short = ctypes.create_unicode_buffer(1024)
    found = ctypes.windll.kernel32.GetShortPathNameW(text, short, len(short))
    if not found or not short.value.isascii():
        logger.warning("Tesseract may not find its language files in a folder with these letters: %s", text)
        return text
    return short.value
