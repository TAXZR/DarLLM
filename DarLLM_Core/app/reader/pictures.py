"""Pictures for the engines, which never get the file that came from elsewhere.

The reader writes one for a model anew. That is worth as much as the reader itself: a file that took it over
could write what it likes, so Core looks at the size and the kind. For a drawing the reader gives only the dots.
"""
from __future__ import annotations

import struct
import zlib
from pathlib import Path

from app.core.file_types import UnreadableFile
from app.core.turn import Turn
from app.reader.client import ask
from app.reader.box import Box


_MOST = 400 << 20  # A clear picture of the largest size that is taken needs less.
_BEGINS = {"jpeg": b"\xff\xd8\xff", "png": b"\x89PNG\r\n\x1a\n"}


def _damaged() -> UnreadableFile:
    return UnreadableFile("damaged", "The picture could not be opened.")


def for_model(path: Path, turn: Turn | None = None) -> tuple[str, bytes]:
    """Return ``("jpeg" or "png", content)`` for a model that sees."""
    def keep(box: Box, kind: str) -> tuple[str, bytes]:
        content = box.made("picture", _MOST).read_bytes()
        if kind not in _BEGINS or not content.startswith(_BEGINS[kind]):
            raise _damaged()
        return kind, content

    return ask("for_model", [path], turn=turn, keep=keep)


def for_drawing(path: Path, target: Path, side: int, turn: Turn) -> tuple[int, int]:
    """Write a plain PNG to ``target`` and return its width and height."""
    def keep(box: Box, size: list[int]) -> tuple[int, int]:
        width, height = map(int, size)
        if not (0 < width <= side and 0 < height <= side):
            raise _damaged()
        dots = box.made("dots", width * height * 3).read_bytes()
        if len(dots) != width * height * 3:
            raise _damaged()
        target.write_bytes(_png(width, height, dots))
        return width, height

    return ask("for_drawing", [path], turn=turn, keep=keep, side=side)


def _png(width: int, height: int, dots: bytes) -> bytes:
    def part(name: bytes, content: bytes) -> bytes:
        return struct.pack(">I", len(content)) + name + content + struct.pack(">I", zlib.crc32(name + content))

    row = width * 3
    lines = b"".join(b"\0" + dots[begin:begin + row] for begin in range(0, len(dots), row))
    head = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return _BEGINS["png"] + part(b"IHDR", head) + part(b"IDAT", zlib.compress(lines, 1)) + part(b"IEND", b"")


def is_blank(path: Path, turn: Turn) -> bool:
    return bool(ask("is_blank", [path], turn=turn))
