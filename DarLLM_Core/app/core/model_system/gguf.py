"""Reads what a GGUF file says about itself, without loading the model.

Format: https://github.com/ggml-org/ggml/blob/master/docs/gguf.md
"""
from __future__ import annotations

import os
import struct
from collections.abc import Iterator
from pathlib import Path
from typing import Any, BinaryIO

_NUMBERS = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}
_STRING, _ARRAY = 8, 9
_MAX_STRING = 16 * 1024 * 1024
_MAX_ENTRIES = 100_000
_MAX_LIST = 1000
_cache: dict[str, tuple[tuple[int, int], dict[str, Any]]] = {}


class InvalidGGUF(ValueError):
    """The file is not a GGUF model, or it is not complete."""


def _exactly(stream: BinaryIO, size: int) -> bytes:
    data = stream.read(size)
    if len(data) != size:
        raise InvalidGGUF("The GGUF file ends too early.")
    return data


def _number(stream: BinaryIO, code: str) -> Any:
    return struct.unpack(code, _exactly(stream, struct.calcsize(code)))[0]


def _length(stream: BinaryIO, limit: int) -> int:
    value = _number(stream, "<Q")
    if value > limit:
        raise InvalidGGUF("The GGUF header is damaged.")
    return value


def _string(stream: BinaryIO) -> str:
    return _exactly(stream, _length(stream, _MAX_STRING)).decode("utf-8", errors="replace")


def _array(stream: BinaryIO, end: int) -> list | None:
    """Read a short list of numbers, such as one value for each layer. Skip any other."""
    start = stream.tell()
    kind, count = _number(stream, "<I"), _number(stream, "<Q")
    if kind in _NUMBERS and count <= _MAX_LIST:
        return [_number(stream, _NUMBERS[kind]) for _ in range(count)]
    stream.seek(start)
    _skip_array(stream, end)
    return None


def _skip_array(stream: BinaryIO, end: int) -> None:
    kind = _number(stream, "<I")
    count = _length(stream, end)
    if kind == _STRING:
        for _ in range(count):
            stream.seek(_length(stream, _MAX_STRING), os.SEEK_CUR)
    elif kind in _NUMBERS:
        stream.seek(count * struct.calcsize(_NUMBERS[kind]), os.SEEK_CUR)
    else:
        raise InvalidGGUF("The GGUF header has an unknown list.")
    if stream.tell() > end:
        raise InvalidGGUF("The GGUF file ends too early.")


def read_values(stream: BinaryIO, end: int) -> Iterator[tuple[str, Any]]:
    """Go through the header of a file of ``end`` bytes. Long lists, such as the vocabulary, are left out.

    "parameters", which no file says exactly, is counted.
    """
    if stream.read(4) != b"GGUF":
        raise InvalidGGUF("The file is not a GGUF model.")
    if _number(stream, "<I") not in {2, 3}:
        raise InvalidGGUF("This version of GGUF is not supported.")
    tensors = _number(stream, "<Q")
    for _ in range(_length(stream, _MAX_ENTRIES)):
        key = _string(stream)
        kind = _number(stream, "<I")
        if key == "parameters":  # Ours. A file that has it too must not pass for the count.
            key = "parameters of the file"
        if kind == _STRING:
            yield key, _string(stream)
        elif kind == _ARRAY:
            values = _array(stream, end)
            if values is not None:
                yield key, values
        elif kind in _NUMBERS:
            yield key, _number(stream, _NUMBERS[kind])
        else:
            raise InvalidGGUF("The GGUF header has an unknown value.")
    try:
        parameters = _parameters(stream, tensors)
    except InvalidGGUF:
        return  # Only the start of a file is here, for example.
    if parameters:
        yield "parameters", parameters


def _parameters(stream: BinaryIO, tensors: int) -> int:
    """Count the numbers that the model learned, from the list of its tensors."""
    total = 0
    for _ in range(tensors):
        _string(stream)
        size = 1
        for _ in range(_length_of_shape(stream)):
            size *= _number(stream, "<Q")
        _exactly(stream, 4 + 8)  # The type, and where the data is.
        total += size
    return total


def _length_of_shape(stream: BinaryIO) -> int:
    count = _number(stream, "<I")
    if count > 8:
        raise InvalidGGUF("The GGUF header is damaged.")
    return count


def read_metadata(path: str | Path, *, lists: bool = False) -> dict[str, Any]:
    """Return the single values of the header, and with ``lists`` the short lists too. The vocabulary is left out."""
    path = Path(path)
    info = path.stat()
    version = (info.st_size, info.st_mtime_ns)
    known = _cache.get(str(path))
    if known and known[0] == version:
        values = known[1]
    else:
        with path.open("rb") as stream:
            values = dict(read_values(stream, info.st_size))
        _cache[str(path)] = (version, values)
    return {key: value for key, value in values.items() if lists or not isinstance(value, list)}
