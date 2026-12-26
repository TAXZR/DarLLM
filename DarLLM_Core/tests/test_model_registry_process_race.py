from __future__ import annotations

import json
import multiprocessing as mp
from pathlib import Path

from app.core.model_system.registry import ModelRegistry
from app.core.models import ModelInfo


def _registry_worker(root: str, worker_id: int, count: int, ready: object) -> None:
    registry = ModelRegistry(Path(root))
    ready.wait()
    for index in range(count):
        model = ModelInfo(
            id=f"race-{worker_id}-{index}",
            name=f"Race {worker_id}-{index}",
            provider="test",
            kind="chat",
        )
        registry.register(model)


def test_model_registry_persistence_survives_two_process_writers(tmp_path: Path) -> None:
    ctx = mp.get_context("spawn")
    ready = ctx.Barrier(2)
    processes = [
        ctx.Process(target=_registry_worker, args=(str(tmp_path), worker, 20, ready))
        for worker in range(2)
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join(30)
        assert process.exitcode == 0

    path = tmp_path / "data" / "model_registry.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    assert set(payload) == {f"race-{worker}-{index}" for worker in range(2) for index in range(20)}
