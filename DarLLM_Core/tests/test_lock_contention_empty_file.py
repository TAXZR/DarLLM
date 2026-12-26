"""Lock acquisition on an empty, contended .lock file.

On Windows, writing to byte 0 of a lock file while another handle holds the
msvcrt byte-range lock raises PermissionError. Every persistent store must
wait for the lock instead of writing before acquiring it.
"""
from __future__ import annotations

import json
import multiprocessing as mp
import os
import threading
from pathlib import Path
from typing import Callable

import pytest

from app.core.file_manager import FileManager
from app.core.image_manager import ImageManager
from app.core.memory import MemoryManager
from app.core.model_system.package_manager import ModelPackageManager
from app.core.model_system.registry import ModelRegistry
from app.core.task_checkpoint import TaskCheckpointStore


def _lock_paths(root: Path) -> dict[str, Path]:
    return {
        "memory": root / "data" / "memory.lock",
        "files": root / "data" / "workspace" / "index.lock",
        "images": root / "data" / "workspace" / "images" / "index.lock",
        "registry": root / "data" / "model_registry.lock",
        "packages": root / "data" / "model_packages.lock",
        "tasks": root / "data" / "tasks.lock",
    }


_FACTORIES: dict[str, Callable[[Path], object]] = {
    "memory": lambda root: MemoryManager(root),
    "files": lambda root: FileManager(root),
    "images": lambda root: ImageManager(root),
    "registry": lambda root: ModelRegistry(root),
    "packages": lambda root: ModelPackageManager(root),
    "tasks": lambda root: TaskCheckpointStore(root / "data").save({"goal": "x", "steps": []}),
}


def _hold_byte_zero(handle) -> None:
    if os.name == "nt":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)


def _release_byte_zero(handle) -> None:
    if os.name == "nt":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@pytest.mark.parametrize("store", sorted(_FACTORIES))
def test_store_waits_for_contended_empty_lock_file(tmp_path: Path, store: str) -> None:
    lock_path = _lock_paths(tmp_path)[store]
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.touch()
    assert lock_path.stat().st_size == 0

    errors: list[BaseException] = []
    finished = threading.Event()

    def contender() -> None:
        try:
            _FACTORIES[store](tmp_path)
        except BaseException as exc:  # recorded for the assertion below
            errors.append(exc)
        finally:
            finished.set()

    with lock_path.open("a+b") as holder:
        _hold_byte_zero(holder)
        worker = threading.Thread(target=contender, daemon=True)
        worker.start()
        # The contender must block while the lock is held, not fail fast.
        assert not finished.wait(0.4), f"{store} did not wait for the lock: {errors!r}"
        _release_byte_zero(holder)
    worker.join(15)
    assert finished.is_set()
    assert errors == []


def _memory_writer(root: str, worker_id: int, count: int, ready) -> None:
    manager = MemoryManager(Path(root))
    ready.wait()
    for index in range(count):
        manager.save(name="", university="", major="", language="", notes=f"{worker_id}-{index}")


def test_memory_store_two_process_writers_on_fresh_lock(tmp_path: Path) -> None:
    ctx = mp.get_context("spawn")
    ready = ctx.Barrier(2)
    processes = [ctx.Process(target=_memory_writer, args=(str(tmp_path), worker, 15, ready)) for worker in range(2)]
    for process in processes:
        process.start()
    for process in processes:
        process.join(60)
        assert process.exitcode == 0
    payload = json.loads((tmp_path / "data" / "memory.json").read_text(encoding="utf-8"))
    assert isinstance(payload, dict) and isinstance(payload.get("profile"), dict)
    # Interleaving may vary, but the final note must be the last write of one worker.
    assert payload["profile"]["notes"] in {"0-14", "1-14"}
    assert not list((tmp_path / "data").glob(".memory.json.*.tmp"))
