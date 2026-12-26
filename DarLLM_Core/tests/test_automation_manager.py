from pathlib import Path

import pytest

from app.core.automation import AutomationManager, AutomationValidationError


def test_create_persists_and_reload(tmp_path: Path):
    manager = AutomationManager(tmp_path)
    item = manager.create("Daily", "Summarize my day", 3600)
    assert item["enabled"] is True
    assert item["next_run_at"] is not None
    assert manager.get(item["id"])["name"] == "Daily"

    reloaded = AutomationManager(tmp_path)
    assert reloaded.get(item["id"])["prompt"] == "Summarize my day"


def test_validation_and_limits(tmp_path: Path):
    manager = AutomationManager(tmp_path)
    with pytest.raises(AutomationValidationError):
        manager.create("", "prompt", 60)
    with pytest.raises(AutomationValidationError):
        manager.create("name", "", 60)
    with pytest.raises(AutomationValidationError):
        manager.create("name", "prompt", 59)
    with pytest.raises(AutomationValidationError):
        manager.create("name", "prompt", 60, enabled=1)


def test_enable_disable_and_record_run(tmp_path: Path):
    manager = AutomationManager(tmp_path)
    item = manager.create("Job", "Run later", 60, enabled=False)
    assert item["next_run_at"] is None
    enabled = manager.set_enabled(item["id"], True)
    assert enabled["enabled"] is True
    assert enabled["next_run_at"] is not None
    recorded = manager.record_run(item["id"])
    assert recorded["run_count"] == 1
    assert recorded["last_run_at"] is not None
    manager.set_enabled(item["id"], False)
    assert manager.get(item["id"])["next_run_at"] is None


def test_delete_unknown_raises(tmp_path: Path):
    manager = AutomationManager(tmp_path)
    with pytest.raises(KeyError):
        manager.delete("missing")
