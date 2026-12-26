"""Read 7z and rar archives with libarchive, the library that Windows brings along.

Windows 11 has it as archiveint.dll, behind its own tar.exe and the archives in
File Explorer. That program loses every name outside the system's language, so
the library is called directly.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import os
import re
import sys
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path

_END = 1
_WARN = -20  # The entry is usable all the same.
_RETRY = -10
_REGULAR_FILE = 0o100000


class ArchiveError(Exception):
    """The library's own words on what went wrong."""

    @property
    def locked(self) -> bool:
        return bool(re.search("crypt|passphrase|password", str(self), re.IGNORECASE))


@lru_cache(maxsize=1)
def library() -> ctypes.CDLL | None:
    """Return the library, or None when this computer has none."""
    if sys.platform == "win32":
        name = str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "archiveint.dll")
    else:
        name = ctypes.util.find_library("archive") or ""
    try:
        lib = ctypes.CDLL(name) if name else None
        if lib is not None:
            _declare(lib)
    except (OSError, AttributeError):
        return None
    return lib


def _declare(lib: ctypes.CDLL) -> None:
    pointer, number, text, wide = ctypes.c_void_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_wchar_p
    opener = "archive_read_open_filename_w" if sys.platform == "win32" else "archive_read_open_filename"
    for name, result, arguments in (
        ("archive_read_new", pointer, []),
        ("archive_read_support_filter_all", number, [pointer]),
        ("archive_read_support_format_all", number, [pointer]),
        (opener, number, [pointer, wide if sys.platform == "win32" else text, ctypes.c_size_t]),
        ("archive_read_next_header", number, [pointer, ctypes.POINTER(pointer)]),
        ("archive_read_data", ctypes.c_ssize_t, [pointer, pointer, ctypes.c_size_t]),
        ("archive_read_free", number, [pointer]),
        ("archive_error_string", text, [pointer]),
        ("archive_entry_filetype", ctypes.c_uint, [pointer]),
        ("archive_entry_is_encrypted", number, [pointer]),
        ("archive_entry_pathname_w", wide, [pointer]),
        ("archive_entry_pathname_utf8", text, [pointer]),
    ):
        function = getattr(lib, name)
        function.restype, function.argtypes = result, arguments


class Entry:
    """One file of an archive. It can be read once, before the next one is asked for."""

    def __init__(self, lib: ctypes.CDLL, handle: int, name: str, locked: bool) -> None:
        self.name = name
        self._locked = locked
        self._lib = lib
        self._handle = handle

    def __enter__(self) -> "Entry":
        return self

    def __exit__(self, *_: object) -> None:
        pass  # The library itself skips what was not read.

    def read(self, size: int) -> bytes:
        if self._locked:
            raise ArchiveError("The file is encrypted.")
        block = ctypes.create_string_buffer(size)
        while (count := self._lib.archive_read_data(self._handle, block, size)) == _RETRY:
            pass
        if count < 0:
            raise _error(self._lib, self._handle)
        return block.raw[:count]


def entries(lib: ctypes.CDLL, path: Path) -> Iterator[Entry]:
    handle = lib.archive_read_new()
    if not handle:
        raise MemoryError("libarchive did not start.")
    try:
        lib.archive_read_support_filter_all(handle)
        lib.archive_read_support_format_all(handle)
        if sys.platform == "win32":
            result = lib.archive_read_open_filename_w(handle, str(path), 65_536)
        else:
            result = lib.archive_read_open_filename(handle, os.fsencode(path), 65_536)
        if result < _WARN:
            raise _error(lib, handle)
        entry = ctypes.c_void_p()
        while (result := lib.archive_read_next_header(handle, ctypes.byref(entry))) != _END:
            if result == _RETRY:
                continue
            if result < _WARN:
                raise _error(lib, handle)
            if lib.archive_entry_filetype(entry) == _REGULAR_FILE:
                yield Entry(lib, handle, _name(lib, entry), bool(lib.archive_entry_is_encrypted(entry)))
    finally:
        lib.archive_read_free(handle)


def _name(lib: ctypes.CDLL, entry: ctypes.c_void_p) -> str:
    name = lib.archive_entry_pathname_w(entry)
    if name is None:
        raw = lib.archive_entry_pathname_utf8(entry)
        name = raw.decode("utf-8", errors="replace") if raw else ""
    return repaired(name)


def repaired(name: str) -> str:
    """Undo UTF-8 that was taken for one letter a byte, as Windows does for some rar files."""
    try:
        return name.encode("latin-1").decode("utf-8")
    except UnicodeError:
        return name


def _error(lib: ctypes.CDLL, handle: int) -> ArchiveError:
    words = lib.archive_error_string(handle)
    return ArchiveError(words.decode("utf-8", errors="replace") if words else "Unknown error.")
