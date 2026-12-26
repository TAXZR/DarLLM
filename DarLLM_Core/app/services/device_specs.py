"""Reads what decides which models suit this computer: its memory and its graphics card.

Only call this after the user agreed. Nothing here leaves the computer.
"""
from __future__ import annotations

import logging
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import psutil

logger = logging.getLogger(__name__)

_DEVICE = re.compile(r"^\s+\w+: (?P<name>.+) \((?P<total>\d+) MiB, \d+ MiB free\)$", re.MULTILINE)
_DISPLAY_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"


@dataclass(frozen=True, slots=True)
class DeviceSpecs:
    ram: int
    gpu: str | None
    gpu_memory: int  # The card's own. An integrated card borrows from the RAM, so it has little.


def _engine_devices(executable: Path) -> list[tuple[str, int]]:
    """Ask the engine which cards it can use, because only those count."""
    try:
        result = subprocess.run(
            [str(executable), "--list-devices"],
            cwd=executable.parent,
            capture_output=True,
            timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("The engine could not list the graphics cards: %s", exc)
        return []
    text = result.stdout.decode("utf-8", errors="replace").replace("\r", "")
    return [(match["name"], int(match["total"]) * 1024**2) for match in _DEVICE.finditer(text)]


def _own_memory() -> dict[str, int]:
    """Return the memory that is soldered on each card, as its driver wrote it in the registry."""
    import winreg

    found: dict[str, int] = {}
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _DISPLAY_CLASS) as cards:
        for index in range(winreg.QueryInfoKey(cards)[0]):
            try:
                with winreg.OpenKey(cards, winreg.EnumKey(cards, index)) as card:
                    name = str(winreg.QueryValueEx(card, "DriverDesc")[0])
                    size = winreg.QueryValueEx(card, "HardwareInformation.qwMemorySize")[0]
            except OSError:
                continue  # A driver that is not for a card, or that may not be read.
            if isinstance(size, int):
                found[name] = max(size, found.get(name, 0))
    return found


def read_specs(engine: Path) -> DeviceSpecs:
    cards = _engine_devices(engine)
    if cards and sys.platform == "win32":
        try:
            own = _own_memory()
        except OSError as exc:
            logger.warning("The memory of the graphics card could not be read: %s", exc)
            own = {}
        cards = [(name, min(total, own.get(name, 0))) for name, total in cards]
    name, memory = max(cards, key=lambda card: card[1], default=(None, 0))
    return DeviceSpecs(psutil.virtual_memory().total, name, memory)
