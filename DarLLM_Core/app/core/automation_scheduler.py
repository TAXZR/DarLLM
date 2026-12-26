from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

from app.core.automation import AutomationManager


logger = logging.getLogger(__name__)


class AutomationScheduler:
    """Run due occurrences under the automation store's process-owned claim."""

    def __init__(self, manager: AutomationManager, runner: Callable[[dict], object], interval_seconds: float = 5.0) -> None:
        self.manager = manager
        self.runner = runner
        self.interval_seconds = max(1.0, float(interval_seconds))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lifecycle_lock = threading.Lock()

    def start(self) -> None:
        with self._lifecycle_lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="darllm-automation", daemon=True)
            self._thread.start()

    def request_stop(self) -> None:
        self._stop.set()

    def stop(self) -> None:
        with self._lifecycle_lock:
            self.request_stop()
            thread = self._thread
        if thread is threading.current_thread():
            return
        if thread is not None:
            thread.join()
        with self._lifecycle_lock:
            if self._thread is thread:
                self._thread = None

    def tick(self, now_ts: float | None = None) -> int:
        effective_now = time.time() if now_ts is None else float(now_ts)
        count = 0
        for item in self.manager.due(now_ts):
            if self._stop.is_set():
                break
            automation_id = str(item.get("id") or "")
            if not automation_id:
                continue
            try:
                with self.manager.claim_due(item, effective_now) as claimed:
                    if claimed is None:
                        continue
                    claimed["result"] = getattr(self.runner(dict(claimed)), "text", "")
                count += 1
            except Exception:
                logger.exception("Automation %s failed.", automation_id)
        return count

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                logger.exception("Automation scheduler tick failed.")
            self._stop.wait(self.interval_seconds)
