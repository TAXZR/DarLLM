from __future__ import annotations

import json
import hashlib
import os
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from app.core.file_lock import file_lock


class AutomationValidationError(ValueError):
    pass


class AutomationClaimConflict(AutomationValidationError):
    pass


class AutomationManager:
    MAX_AUTOMATIONS = 128
    MAX_NAME_CHARS = 128
    MAX_PROMPT_CHARS = 4096
    MAX_INTERVAL_SECONDS = 365 * 24 * 60 * 60
    MIN_INTERVAL_SECONDS = 60
    MAX_RESULT_CHARS = 4_000

    def __init__(self, data_dir: Path) -> None:
        self.path = Path(data_dir).resolve() / "data" / "automations.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock_path = self.path.with_suffix(".lock")
        self._lock = threading.RLock()
        self._items: dict[str, dict] = {}

    @contextmanager
    def _file_lock(self):
        with self._lock, file_lock(self.lock_path):
            yield

    def _refresh_unlocked(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self._items = {}
            return
        items = raw.get("items") if isinstance(raw, dict) else None
        if not isinstance(items, dict) or any(
            not isinstance(item, dict) or item.get("id") != key for key, item in items.items()
        ):
            raise AutomationValidationError("Invalid automation store; preserve it for recovery.")
        self._items = items

    def _save_unlocked(self) -> None:
        payload = {"items": self._items}
        tmp = self.path.with_name(f".{self.path.name}.{uuid4().hex}.tmp")
        try:
            with tmp.open("w", encoding="utf-8") as stream:
                json.dump(payload, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            tmp.replace(self.path)
        finally:
            tmp.unlink(missing_ok=True)

    @classmethod
    def _validate(cls, name: str, prompt: str, interval_seconds: int) -> tuple[str, str, int]:
        name = str(name or "").strip()
        prompt = str(prompt or "").strip()
        if not name or len(name) > cls.MAX_NAME_CHARS:
            raise AutomationValidationError("Automation name must be non-empty and bounded.")
        if not prompt or len(prompt) > cls.MAX_PROMPT_CHARS:
            raise AutomationValidationError("Automation prompt must be non-empty and bounded.")
        if isinstance(interval_seconds, bool) or not isinstance(interval_seconds, int):
            raise AutomationValidationError("Interval must be an integer number of seconds.")
        if not cls.MIN_INTERVAL_SECONDS <= interval_seconds <= cls.MAX_INTERVAL_SECONDS:
            raise AutomationValidationError("Interval is outside the supported range.")
        return name, prompt, interval_seconds

    def list(self) -> list[dict]:
        with self._file_lock():
            self._refresh_unlocked()
            return [dict(item) for item in self._items.values()]

    def get(self, automation_id: str) -> dict:
        with self._file_lock():
            self._refresh_unlocked()
            item = self._items.get(str(automation_id))
            if item is None:
                raise KeyError("Automation not found.")
            return dict(item)

    def create(self, name: str, prompt: str, interval_seconds: int, enabled: bool = True) -> dict:
        if not isinstance(enabled, bool):
            raise AutomationValidationError("Enabled must be a boolean.")
        name, prompt, interval_seconds = self._validate(name, prompt, interval_seconds)
        with self._lock, self._file_lock():
            self._refresh_unlocked()
            if len(self._items) >= self.MAX_AUTOMATIONS:
                raise AutomationValidationError("Maximum number of automations reached.")
            now = datetime.now().astimezone().isoformat()
            item = {
                "id": uuid4().hex,
                "name": name,
                "prompt": prompt,
                "interval_seconds": interval_seconds,
                "enabled": bool(enabled),
                "created_at": now,
                "updated_at": now,
                "last_run_at": None,
                "next_run_at": None,
                "run_count": 0,
                "last_result": "",
                "last_error": "",
            }
            if item["enabled"]:
                item["next_run_at"] = datetime.fromtimestamp(time.time() + interval_seconds).astimezone().isoformat()
            self._items[item["id"]] = item
            self._save_unlocked()
            return dict(item)

    def set_enabled(self, automation_id: str, enabled: bool) -> dict:
        with self._lock, self._file_lock():
            self._refresh_unlocked()
            item = self._items.get(str(automation_id))
            if item is None:
                raise KeyError("Automation not found.")
            if enabled and item.get("run_state") == "running":
                raise AutomationClaimConflict("Automation claim is unresolved; wait for completion or recovery.")
            item["enabled"] = bool(enabled)
            if enabled and item.get("run_state") == "uncertain":
                item["run_state"] = "scheduled"
            item["updated_at"] = datetime.now().astimezone().isoformat()
            item["next_run_at"] = (
                datetime.fromtimestamp(time.time() + int(item["interval_seconds"])).astimezone().isoformat()
                if item["enabled"] else None
            )
            self._save_unlocked()
            return dict(item)

    def delete(self, automation_id: str) -> None:
        with self._lock, self._file_lock():
            self._refresh_unlocked()
            if self._items.pop(str(automation_id), None) is None:
                raise KeyError("Automation not found.")
            self._save_unlocked()

    def due(self, now_ts: float | None = None) -> list[dict]:
        now_ts = time.time() if now_ts is None else float(now_ts)
        now = datetime.fromtimestamp(now_ts).astimezone()
        with self._file_lock():
            self._refresh_unlocked()
            due_items = []
            for item in self._items.values():
                if item.get("run_state") == "running":
                    due_items.append(dict(item))
                    continue
                if not item.get("enabled"):
                    continue
                next_run = item.get("next_run_at")
                if not isinstance(next_run, str):
                    continue
                try:
                    due_at = datetime.fromisoformat(next_run).timestamp()
                except ValueError:
                    continue
                if due_at <= now.timestamp():
                    due_items.append(dict(item))
            return due_items

    @contextmanager
    def _execution_lock(self, automation_id: str):
        directory = self.path.parent / "automation-locks"
        directory.mkdir(exist_ok=True)
        name = hashlib.sha256(automation_id.encode()).hexdigest()
        with file_lock(directory / name, wait=False) as acquired:
            yield acquired

    @contextmanager
    def claim_due(self, candidate: dict, now_ts: float):
        """Yield the claimed job, or None. Its ``result``, if set, is kept for the user."""
        job_id = candidate["id"]
        with self._execution_lock(job_id) as acquired:
            job = self._begin_run(candidate, now_ts) if acquired else None
            if job is None:
                yield None
                return
            try:
                yield job
            except BaseException as exc:
                self._finish_run(job_id, job["claim_id"], error=str(exc) or type(exc).__name__)
                raise
            else:
                self._finish_run(job_id, job["claim_id"], result=str(job.get("result") or ""))

    @staticmethod
    def _suspend(item: dict, error: str) -> None:
        item.update(run_state="uncertain", enabled=False, next_run_at=None, last_error=error)
        item.pop("claim_id", None)

    def _begin_run(self, candidate: dict, now_ts: float) -> dict | None:
        with self._file_lock():
            self._refresh_unlocked()
            item = self._items.get(candidate["id"])
            if item is None:
                return None
            if item.get("run_state") == "running":
                # We hold the OS lock, so the owner exited without publishing its outcome.
                self._suspend(item, "DarLLM closed before this run finished.")
                self._save_unlocked()
                return None
            due_at = item.get("next_run_at")
            if (not item["enabled"] or not due_at or due_at != candidate.get("next_run_at")
                    or datetime.fromisoformat(due_at).timestamp() > now_ts):
                return None
            item.update(run_state="running", claim_id=uuid4().hex)
            self._save_unlocked()
            return dict(item)

    def record_run(self, automation_id: str) -> dict:
        return self._finish_run(automation_id, None)

    def _finish_run(self, automation_id: str, claim_id: str | None, *, result: str = "", error: str = "") -> dict:
        with self._lock, self._file_lock():
            self._refresh_unlocked()
            item = self._items.get(str(automation_id))
            if item is None:
                raise KeyError("Automation not found.")
            if item.get("claim_id") != claim_id:
                raise AutomationValidationError("Automation claim changed before completion.")
            if error:
                self._suspend(item, error[: self.MAX_RESULT_CHARS])
                self._save_unlocked()
                return dict(item)
            item.pop("claim_id", None)
            item["run_state"] = "completed"
            item["last_error"] = ""
            item["last_result"] = result if len(result) <= self.MAX_RESULT_CHARS else result[: self.MAX_RESULT_CHARS] + "…"
            now_ts = time.time()
            now = datetime.fromtimestamp(now_ts).astimezone()
            item["last_run_at"] = now.isoformat()
            item["run_count"] = int(item.get("run_count", 0)) + 1
            item["next_run_at"] = (
                datetime.fromtimestamp(now_ts + int(item["interval_seconds"])).astimezone().isoformat()
                if item.get("enabled") else None
            )
            item["updated_at"] = now.isoformat()
            self._save_unlocked()
            return dict(item)
