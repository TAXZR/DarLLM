from pathlib import Path

from app.core.automation import AutomationManager
from app.core.automation_scheduler import AutomationScheduler


def test_start_stop_lifecycle(tmp_path: Path):
    manager = AutomationManager(tmp_path)
    scheduler = AutomationScheduler(manager, lambda _item: None, interval_seconds=1)
    scheduler.start()
    assert scheduler._thread is not None
    assert scheduler._thread.is_alive()
    scheduler.start()
    scheduler.stop()
    assert scheduler._thread is None
