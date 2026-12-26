from pathlib import Path
from datetime import datetime, timedelta

from app.core.automation import AutomationManager
from app.core.automation_scheduler import AutomationScheduler


def test_tick_runs_due_job_once_and_records(tmp_path: Path):
    manager = AutomationManager(tmp_path)
    item = manager.create("Job", "do it", 60)
    due_at = (datetime.fromisoformat(item["next_run_at"]) - timedelta(seconds=1)).timestamp()
    calls = []
    scheduler = AutomationScheduler(manager, calls.append)
    assert scheduler.tick(due_at) == 0
    future = (datetime.fromisoformat(item["next_run_at"]) + timedelta(seconds=1)).timestamp()
    assert scheduler.tick(future) == 1
    assert calls[0]["id"] == item["id"]
    assert manager.get(item["id"])["run_count"] == 1


def test_failed_job_is_not_recorded(tmp_path: Path):
    manager = AutomationManager(tmp_path)
    item = manager.create("Job", "do it", 60)
    due = (datetime.fromisoformat(item["next_run_at"]) + timedelta(seconds=1)).timestamp()

    def fail(_item):
        raise RuntimeError("boom")

    scheduler = AutomationScheduler(manager, fail)
    assert scheduler.tick(due) == 0
    assert manager.get(item["id"])["run_count"] == 0
