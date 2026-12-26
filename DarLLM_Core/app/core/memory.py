from __future__ import annotations

import logging
import threading
from contextlib import contextmanager

logger = logging.getLogger(__name__)

import json
from pathlib import Path

from app.core.file_lock import file_lock
from app.core.store_recovery import atomic_write_text, quarantine_corrupt_store


_MEMORY_THREAD_LOCK = threading.RLock()
from typing import Any


class MemoryTooLong(ValueError):
    """The user must shorten a field; saving a part of it would lose the rest."""

    def __init__(self, field: str, limit: int) -> None:
        super().__init__(f"The {field} field is longer than {limit} characters.")


class MemoryManager:
    """User-controlled long-term memory.

    Nothing is added automatically.
    The user explicitly edits/saves/clears the memory from Settings.
    """

    MAX_FIELD_CHARS = 200
    MAX_NOTES_CHARS = 4_000
    # Everything that can be saved fits. Only a store from an older version can be longer.
    MAX_PROMPT_CONTEXT_CHARS = 6_000

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir
        self.data_dir = base_dir / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)

        self.store_path = self.data_dir / "memory.json"
        self.lock_path = self.store_path.with_suffix(".lock")

        self._data: dict[str, Any] = {
            "enabled": True,
            "profile": {
                "name": "",
                "university": "",
                "major": "",
                "language": "",
                "notes": "",
            },
        }

        self._load()

    @contextmanager
    def _file_lock(self):
        with _MEMORY_THREAD_LOCK, file_lock(self.lock_path):
            yield

    def _load(self) -> None:
        with self._file_lock():
            self._load_unlocked()

    def _load_unlocked(self) -> None:
        if not self.store_path.exists():
            self._save_unlocked()
            return

        try:
            loaded = json.loads(
                self.store_path.read_text(encoding="utf-8")
            )
            if not isinstance(loaded, dict):
                raise ValueError("Memory store has an invalid structure.")
        except OSError as exc:
            # Unreadable for now (e.g. locked by sync software): keep defaults
            # in memory but never overwrite the file we could not read.
            logger.exception("Memory store could not be read; it was left untouched.", exc_info=exc)
            raise RuntimeError("Memory store could not be read safely.") from exc
        except (ValueError, RecursionError) as exc:
            logger.exception("Memory store is unreadable.", exc_info=exc)
            quarantine_corrupt_store(self.store_path)
            self._save_unlocked()
            return

        profile = loaded.get("profile", {})

        if not isinstance(profile, dict):
            profile = {}

        self._data = {
            "enabled": bool(loaded.get("enabled", True)),
            "profile": {
                "name": str(profile.get("name", "")),
                "university": str(profile.get("university", "")),
                "major": str(profile.get("major", "")),
                "language": str(profile.get("language", "")),
                "notes": str(profile.get("notes", "")),
            },
        }

    def _commit(self, candidate) -> None:
        with self._file_lock():
            previous = self._data
            try:
                self._load_unlocked()
                self._data = candidate
                self._save_unlocked()
            except BaseException:
                self._data = previous
                raise

    def _save_unlocked(self) -> None:
        atomic_write_text(
            self.store_path,
            json.dumps(
                self._data,
                ensure_ascii=False,
                indent=2,
            ),
        )

    def get(self) -> dict[str, Any]:
        return {
            "enabled": self._data["enabled"],
            "profile": dict(self._data["profile"]),
        }

    def save(
        self,
        name: str,
        university: str,
        major: str,
        language: str,
        notes: str,
        enabled: bool = True,
    ) -> None:
        """Save exactly what the user wrote, or refuse it. Nothing is cut silently."""
        def clean(field: str, value: Any, limit: int = self.MAX_FIELD_CHARS) -> str:
            text = str(value or "").strip()
            if len(text) > limit:
                raise MemoryTooLong(field, limit)
            return text

        candidate = {
            "enabled": bool(enabled),
            "profile": {
                "name": clean("name", name),
                "university": clean("university", university),
                "major": clean("major", major),
                "language": clean("language", language),
                "notes": clean("notes", notes, self.MAX_NOTES_CHARS),
            },
        }

        self._commit(candidate)

    def clear(self) -> None:
        candidate = {
            "enabled": True,
            "profile": {
                "name": "",
                "university": "",
                "major": "",
                "language": "",
                "notes": "",
            },
        }

        self._commit(candidate)

    def prompt_context(self) -> str:
        if not self._data.get("enabled", True):
            return ""

        profile = self._data.get("profile", {})

        facts: list[str] = []

        labels = [
            ("name", "Name"),
            ("university", "University"),
            ("major", "Major"),
            ("language", "Preferred language"),
        ]

        for key, label in labels:
            value = str(profile.get(key, "")).strip()
            if value:
                facts.append(f"- {label}: {value}")

        notes = str(profile.get("notes", "")).strip()

        if notes:
            facts.append("- Other saved information: " + notes)

        if not facts:
            return ""

        text = "\n".join(facts)
        if len(text) > self.MAX_PROMPT_CONTEXT_CHARS:
            text = text[: self.MAX_PROMPT_CONTEXT_CHARS - 1].rstrip() + "…"
        return text
