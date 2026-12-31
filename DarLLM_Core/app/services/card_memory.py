"""Asks Windows how much graphics memory a program really has, on the card and moved to the RAM.

An engine only knows what it asked for. When other programs fill the card,
Windows moves a part of it to the RAM and tells the engine nothing.
"""
from __future__ import annotations

import ctypes
import logging
import sys

logger = logging.getLogger(__name__)

_LARGE = 0x400  # PDH_FMT_LARGE: whole numbers of 64 bits.
_MORE_DATA = 0x800007D2  # PDH_MORE_DATA: the answer to a question about the size.


class _Item(ctypes.Structure):
    # PDH_FMT_COUNTERVALUE_ITEM_W with a large value.
    _fields_ = [("name", ctypes.c_wchar_p), ("status", ctypes.c_uint32), ("value", ctypes.c_int64)]


def card_memory(pid: int) -> tuple[int, int] | None:
    """Return the bytes on the card and the bytes in the RAM. None where nobody can say."""
    if sys.platform != "win32":
        return None
    try:
        pdh = ctypes.WinDLL("pdh")
        query = ctypes.c_void_p()
        if pdh.PdhOpenQueryW(None, None, ctypes.byref(query)):
            return None
        try:
            # The English names work on a Windows in any language.
            counters = [ctypes.c_void_p(), ctypes.c_void_p()]
            for counter, kind in zip(counters, ("Dedicated", "Shared")):
                path = f"\\GPU Process Memory(pid_{pid}_*)\\{kind} Usage"
                if pdh.PdhAddEnglishCounterW(query, path, None, ctypes.byref(counter)):
                    return None
            if pdh.PdhCollectQueryData(query):
                return None
            on_card, in_ram = (_total(pdh, counter) for counter in counters)
            return on_card, in_ram
        finally:
            pdh.PdhCloseQuery(query)
    except (OSError, AttributeError, ValueError):
        logger.warning("Windows did not say how the graphics memory is used.", exc_info=True)
        return None


def _total(pdh, counter: ctypes.c_void_p) -> int:
    size, count = ctypes.c_uint32(0), ctypes.c_uint32(0)
    status = pdh.PdhGetFormattedCounterArrayW(counter, _LARGE, ctypes.byref(size), ctypes.byref(count), None)
    if status & 0xFFFFFFFF != _MORE_DATA:
        raise OSError(f"PDH error {status & 0xFFFFFFFF:#x}")
    # The names lie behind the items in the same memory.
    memory = ctypes.create_string_buffer(size.value)
    status = pdh.PdhGetFormattedCounterArrayW(counter, _LARGE, ctypes.byref(size), ctypes.byref(count), memory)
    if status:
        raise OSError(f"PDH error {status & 0xFFFFFFFF:#x}")
    return sum(item.value for item in (_Item * count.value).from_buffer(memory) if item.status in (0, 1))
