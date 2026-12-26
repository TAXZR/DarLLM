from __future__ import annotations

import json
import logging
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from app.core.file_lock import file_lock
from app.core.store_recovery import atomic_write_text

logger = logging.getLogger(__name__)


class TaskCheckpointStore:
    """Durable, atomic storage for resumable Agent plans."""

    MAX_RECORDS = 100
    MAX_JSON_CHARS = 200_000
    MAX_RESULT_CHARS = 2_000  # Of one step, once the whole plan is too large to keep.

    def __init__(self, data_dir: Path) -> None:
        self.path = Path(data_dir).resolve() / "tasks.json"
        self.lock_path = self.path.with_suffix(".lock")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    @contextmanager
    def _file_lock(self) -> Iterator[None]:
        """Serialize checkpoint access across threads and processes."""
        with file_lock(self.lock_path):
            yield

    def _load_unlocked(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"tasks": {}}
        try:
            payload = self.path.read_text(encoding="utf-8")
            if len(payload) > self.MAX_JSON_CHARS:
                raise ValueError("Task checkpoint file exceeds the configured size limit.")
            value = json.loads(payload)
        except (OSError, ValueError) as exc:
            logger.exception("Task checkpoint state could not be read.", exc_info=exc)
            raise RuntimeError("Task checkpoint state is unreadable; existing data was preserved.") from exc
        if not isinstance(value, dict) or not isinstance(value.get("tasks"), dict):
            raise RuntimeError("Task checkpoint state has an invalid structure; existing data was preserved.")
        return value

    @classmethod
    def _shorten_results(cls, plan: dict[str, Any]) -> None:
        """Keep what was done and drop bulk. ``AgentService.resume`` refuses such a plan."""
        for step in plan.get("steps") or []:
            contract = step.get("result_contract") or {}
            for holder, key in ((step, "result"), (contract, "data")):
                value = holder.get(key)
                text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
                if len(text) > cls.MAX_RESULT_CHARS:
                    holder[key] = text[: cls.MAX_RESULT_CHARS] + "…"
        plan["metadata"]["results_shortened"] = True

    def save(self, plan: dict[str, Any]) -> str:
        with self._lock, self._file_lock():
            task_id = str(plan.get("metadata", {}).get("task_id") or uuid.uuid4())
            plan = json.loads(json.dumps(plan, ensure_ascii=False, default=str))
            plan.setdefault("metadata", {})["task_id"] = task_id
            # A long result, such as a book's text, must not end the work. Half the
            # limit leaves room for the indentation of the store.
            if len(json.dumps(plan, ensure_ascii=False)) > self.MAX_JSON_CHARS // 2:
                self._shorten_results(plan)
            state = self._load_unlocked()
            tasks = state.setdefault("tasks", {})
            tasks[task_id] = plan
            while len(tasks) > self.MAX_RECORDS:
                tasks.pop(next(iter(tasks)))
            serialized = json.dumps(state, ensure_ascii=False, indent=2)
            while len(serialized) > self.MAX_JSON_CHARS and len(tasks) > 1:
                oldest_id = next((item_id for item_id in tasks if item_id != task_id), None)
                if oldest_id is None:
                    break
                tasks.pop(oldest_id)
                serialized = json.dumps(state, ensure_ascii=False, indent=2)
            if len(serialized) > self.MAX_JSON_CHARS:
                raise ValueError("Task checkpoint store is too large.")
            atomic_write_text(self.path, serialized)
            return task_id

    def load(self, task_id: str) -> dict[str, Any] | None:
        with self._lock, self._file_lock():
            value = self._load_unlocked().get("tasks", {}).get(str(task_id))
            if not isinstance(value, dict):
                return None
            return value

    def remove_conversation(self, conversation_id: str) -> None:
        """Remove the plans of a conversation that is gone, and those that name none (before 0.4.6)."""

        def stays(plan: Any) -> bool:
            owner = (plan.get("metadata") or {}).get("conversation_id") if isinstance(plan, dict) else None
            return bool(owner) and owner != conversation_id

        with self._lock, self._file_lock():
            state = self._load_unlocked()
            left = {task_id: plan for task_id, plan in state["tasks"].items() if stays(plan)}
            if left != state["tasks"]:
                atomic_write_text(self.path, json.dumps({**state, "tasks": left}, ensure_ascii=False, indent=2))

    def remove(self, task_id: str) -> None:
        with self._lock, self._file_lock():
            state = self._load_unlocked()
            tasks = state.get("tasks", {})
            if str(task_id) in tasks:
                tasks.pop(str(task_id), None)
                atomic_write_text(self.path, json.dumps(state, ensure_ascii=False, indent=2))
