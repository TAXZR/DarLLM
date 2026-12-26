from __future__ import annotations

import json
import multiprocessing as mp
from pathlib import Path

from app.core.conversations import ConversationManager


def _conversation_worker(root: str, worker_id: int, count: int, ready: object) -> None:
    manager = ConversationManager(Path(root))
    ready.wait()
    for index in range(count):
        manager.new_conversation(f"race-{worker_id}-{index}")


def test_conversation_persistence_survives_two_process_writers(tmp_path: Path) -> None:
    ctx = mp.get_context("spawn")
    ready = ctx.Barrier(2)
    processes = [
        ctx.Process(target=_conversation_worker, args=(str(tmp_path), worker, 20, ready))
        for worker in range(2)
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join(30)
        assert process.exitcode == 0

    store_path = tmp_path / "data" / "conversations.json"
    payload = json.loads(store_path.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    records = payload.get("conversations")
    assert isinstance(records, list)
    assert len(records) == 40
    assert {item["title"] for item in records} == {
        f"race-{worker}-{index}" for worker in range(2) for index in range(20)
    }
