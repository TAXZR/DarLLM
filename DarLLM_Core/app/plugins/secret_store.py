"""Keep a sign-in on the disk so that only this Windows user can read it.

Windows encrypts it with a key of the user's own account (DPAPI). Elsewhere
nothing is written, so the user signs in again after a restart.
"""
from __future__ import annotations

import base64
import json
import logging
import sys
import threading
from pathlib import Path
from typing import Any

from app.core.store_recovery import atomic_write_text

logger = logging.getLogger(__name__)


class SecretStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.lasting = sys.platform == "win32"
        self._memory: dict[str, Any] | None = None
        self._lock = threading.Lock()

    def load(self) -> dict[str, Any] | None:
        with self._lock:
            if self.lasting:
                try:
                    if not self.path.exists():
                        self._memory = None
                    else:
                        sealed = base64.b64decode(self.path.read_text(encoding="ascii"))
                        value = json.loads(_dpapi(sealed, protect=False))
                        self._memory = value if isinstance(value, dict) else None
                except (OSError, ValueError):
                    # Another user or computer made it, or the disk is busy. What is in memory still works.
                    logger.warning("The saved sign-in %s could not be opened.", self.path.name)
            return dict(self._memory) if self._memory else None

    def save(self, value: dict[str, Any]) -> None:
        with self._lock:
            self._memory = dict(value)
            if self.lasting:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                sealed = _dpapi(json.dumps(value).encode("utf-8"), protect=True)
                atomic_write_text(self.path, base64.b64encode(sealed).decode("ascii"))

    def clear(self) -> None:
        with self._lock:
            self._memory = None
            self.path.unlink(missing_ok=True)


def _dpapi(data: bytes, *, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    call = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    call.argtypes = [
        ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob),
    ]
    call.restype = wintypes.BOOL
    buffer = ctypes.create_string_buffer(data, len(data))
    source, result = Blob(len(data), buffer), Blob()
    no_questions = 0x1  # CRYPTPROTECT_UI_FORBIDDEN
    if not call(ctypes.byref(source), None, None, None, None, no_questions, ctypes.byref(result)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel32.LocalFree(result.data)
