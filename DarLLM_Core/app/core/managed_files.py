"""Copies of files in a folder of their own, with an index that says what is there."""
from __future__ import annotations

import hashlib
import json
import logging
import shutil
import threading
from collections.abc import Callable
from contextlib import AbstractContextManager, contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from app.core.file_lock import file_lock
from app.core.store_recovery import atomic_write_text, quarantine_corrupt_store

logger = logging.getLogger(__name__)


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


class ManagedFiles:
    """An index and the copies it lists. ``FileManager`` and ``ImageManager`` say what a record holds."""

    KEY: str  # The name of the list in the index.
    LABEL: str  # For messages.
    THREAD_LOCK: AbstractContextManager[Any]  # One for each kind, shared by all managers of that kind.

    def __init__(self, base_dir: Path, folder: Path, copies: Path) -> None:
        self.base_dir = Path(base_dir).resolve()
        self.workspace = self.base_dir / folder
        self._copies = self.base_dir / copies
        self.index_path = self.workspace / "index.json"
        self.lock_path = self.index_path.with_suffix(".lock")
        self._copies.mkdir(parents=True, exist_ok=True)
        self._index: dict[str, Any] = {self.KEY: []}
        self._load()

    def __init_subclass__(cls) -> None:
        cls.THREAD_LOCK = threading.RLock()

    @contextmanager
    def _file_lock(self):
        with self.THREAD_LOCK, file_lock(self.lock_path):
            yield

    def _load(self) -> None:
        with self._file_lock():
            try:
                self._load_unlocked()
            except RuntimeError as exc:
                # Startup stays available; mutations re-read under the lock and
                # fail closed instead of overwriting the unread index.
                logger.exception("%s index is unavailable at startup.", self.LABEL, exc_info=exc)

    def _load_unlocked(self) -> None:
        if not self.index_path.exists():
            self._save_unlocked()
            return
        try:
            data = json.loads(self.index_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get(self.KEY), list):
                raise ValueError(f"{self.LABEL} index has an invalid structure.")
        except OSError as exc:
            # Never overwrite an index that could not be read.
            raise RuntimeError(f"{self.LABEL} index could not be read; existing data was preserved.") from exc
        except (ValueError, RecursionError) as exc:
            logger.exception("%s index is unreadable.", self.LABEL, exc_info=exc)
            quarantine_corrupt_store(self.index_path)
            self._index = {self.KEY: []}
            self._save_unlocked()
            return
        self._index = data

    def _save_unlocked(self) -> None:
        atomic_write_text(self.index_path, json.dumps(self._index, ensure_ascii=False, indent=2))

    def _publish(self, records: list[dict[str, Any]]) -> None:
        previous = self._index
        self._index = {**previous, self.KEY: records}
        try:
            self._save_unlocked()
        except BaseException:
            self._index = previous
            raise

    def _records(self) -> list[dict[str, Any]]:
        return list(self._index.get(self.KEY, []))

    def _add(self, source: Path, describe: Callable[[Path, str], dict[str, Any]]) -> dict[str, Any]:
        """Copy a file and list it. ``describe`` gets the copy and its SHA-256, which is also its id."""
        with self._file_lock():
            self._load_unlocked()
            destination = self._free_place(source)
            with destination.open("xb"):
                pass
            try:
                shutil.copy2(source, destination)
                digest = sha256_of(destination)
                record = {
                    **describe(destination, digest),
                    "ingested_at": datetime.now().isoformat(timespec="seconds"),
                }
                self._publish([*(item for item in self._records() if item.get("id") != digest), record])
            except BaseException:
                try:
                    destination.unlink(missing_ok=True)
                except OSError:
                    logger.exception("Could not clean failed ingest copy %s", destination)
                raise
        return record

    def _free_place(self, source: Path) -> Path:
        name, counter = source.name, 0
        while True:
            place = (self._copies / name).resolve()
            if self._copies.resolve() not in place.parents:
                raise ValueError(f"Invalid {self.LABEL.lower()} destination.")
            if not place.exists():
                return place
            counter += 1
            name = f"{source.stem}_{counter}{source.suffix}"

    def remove(self, item_id: str) -> bool:
        with self._file_lock():
            self._load_unlocked()
            records = self._records()
            removed = [item for item in records if item.get("id") == item_id]
            if not removed:
                return False
            self._publish([item for item in records if item.get("id") != item_id])
            # Publish before deleting payloads. An interruption may leave an
            # unindexed copy, but cannot leave a live record with deleted bytes.
            for item in removed:
                try:
                    Path(item.get("path", "")).unlink(missing_ok=True)
                except OSError:
                    logger.exception("Could not remove unindexed managed copy")
            return True
