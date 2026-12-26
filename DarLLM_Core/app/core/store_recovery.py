"""Shared helpers that keep JSON stores recoverable.

An unreadable store is moved aside (never overwritten) so a later write cannot
destroy data that a user or support engineer could still recover. A store that
nothing else could bring back, such as the conversations, also has a second copy.
"""
from __future__ import annotations

import json
import logging
import os
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

T = TypeVar("T")

logger = logging.getLogger(__name__)


def quarantine_corrupt_store(path: Path) -> Path:
    """Move an unreadable store to ``<stem>.corrupt-<id><suffix>`` and return it.

    Raises RuntimeError when the file cannot be preserved, so callers fail
    closed instead of overwriting it.
    """
    backup = path.with_name(f"{path.stem}.corrupt-{uuid.uuid4().hex}{path.suffix}")
    try:
        path.replace(backup)
    except OSError as exc:
        logger.exception("Could not preserve unreadable store %s.", path, exc_info=exc)
        raise RuntimeError(f"Store {path.name} is unreadable and could not be backed up.") from exc
    logger.error("Unreadable store %s was preserved as %s.", path, backup)
    return backup


def atomic_write_text(path: Path, text: str) -> None:
    """Publish ``text`` atomically; never leave a temporary file behind."""
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with tmp.open("w", encoding="utf-8") as file:
            file.write(text)
            file.flush()
            # Without this, a power cut after the rename can leave an empty file under the real name.
            os.fsync(file.fileno())
        for wait in (0.05, 0.1, 0.2, 0.4, None):
            try:
                tmp.replace(path)
                return
            except PermissionError:
                # An antivirus or sync program can hold the old file open for a moment.
                if wait is None:
                    raise
                time.sleep(wait)
    finally:
        tmp.unlink(missing_ok=True)


def second_copy(path: Path) -> Path:
    return path.with_name(f"{path.stem}.copy{path.suffix}")


def write_with_copy(path: Path, text: str) -> None:
    """Publish ``text``, and then the same as the second copy, so that what was deleted leaves both."""
    atomic_write_text(path, text)
    _write_copy(path, text)


def _write_copy(path: Path, text: str) -> None:
    copy = second_copy(path)
    try:
        atomic_write_text(copy, text)
    except OSError:
        # The store itself is safe. An old copy could bring back what the user deleted.
        logger.warning("The second copy of %s could not be written.", path.name, exc_info=True)
        copy.unlink(missing_ok=True)


def renew_copy(path: Path) -> None:
    """Make the second copy equal again, after a crash between the two writes or in an older version."""
    text = path.read_text(encoding="utf-8")
    copy = second_copy(path)
    if not copy.exists() or copy.read_bytes() != path.read_bytes():
        _write_copy(path, text)


def read_with_copy(path: Path, check: Callable[[Any], T]) -> T | None:
    """Return the checked store, or None when neither it nor its second copy can be used.

    ``check`` raises ValueError for a wrong structure. What is damaged is moved
    aside, and the second copy takes the place of a store that is damaged or gone.
    """
    for place in (path, second_copy(path)):
        try:
            text = place.read_text(encoding="utf-8")
            value = check(json.loads(text))
        except FileNotFoundError:
            continue
        except (ValueError, RecursionError):
            quarantine_corrupt_store(place)
            continue
        if place != path:
            logger.error("%s was brought back from its second copy.", path.name)
            atomic_write_text(path, text)
        return value
    return None
