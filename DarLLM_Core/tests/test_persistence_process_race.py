from __future__ import annotations

import json
import multiprocessing as mp
from pathlib import Path

from app.core.automation import AutomationManager


def _worker(root: str, worker_id: int, count: int, ready: object) -> None:
    manager = AutomationManager(Path(root))
    ready.wait()
    for index in range(count):
        manager.create(
            name=f"race-{worker_id}-{index}",
            prompt=f"prompt-{worker_id}-{index}",
            interval_seconds=60,
        )


def test_automation_persistence_survives_two_process_writers(tmp_path: Path) -> None:
    ctx = mp.get_context("spawn")
    ready = ctx.Barrier(2)
    processes = [ctx.Process(target=_worker, args=(str(tmp_path), worker, 20, ready)) for worker in range(2)]
    for process in processes:
        process.start()
    for process in processes:
        process.join(30)
        assert process.exitcode == 0

    store_path = tmp_path / "data" / "automations.json"
    payload = json.loads(store_path.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    items = payload.get("items")
    assert isinstance(items, dict)
    records = list(items.values())
    assert len(records) == 40
    assert {item["name"] for item in records} == {f"race-{worker}-{index}" for worker in range(2) for index in range(20)}


def test_automation_persistence_remains_valid_after_process_restart(tmp_path: Path) -> None:
    manager = AutomationManager(tmp_path)
    manager.create(name="restart-check", prompt="ok", interval_seconds=60)
    reloaded = AutomationManager(tmp_path)
    assert [item["name"] for item in reloaded.list()] == ["restart-check"]
