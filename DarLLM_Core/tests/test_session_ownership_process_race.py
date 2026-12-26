"""Session ownership must not lose another writer's updates.

Two CoreAPI instances (e.g. two Core processes or a restarted Core racing an
old one) share one data directory. Each persists ownership for its own
session; neither may erase the other's ownership records.
"""
from __future__ import annotations

import json
import multiprocessing as mp
from pathlib import Path

from app.core_service.server import CoreAPI

ROOT = Path(__file__).resolve().parents[1]


def _call(api: CoreAPI, method: str, session: str, **params):
    return api.dispatch({"method": method, "params": {"session_id": session, **params}})


def _ownership(data_dir: Path) -> dict[str, list[str]]:
    return json.loads((data_dir / "data" / "session_ownership.json").read_text(encoding="utf-8"))


def test_second_instance_does_not_erase_first_instance_ownership(tmp_path: Path) -> None:
    first = CoreAPI(ROOT, data_dir=tmp_path)
    second = CoreAPI(ROOT, data_dir=tmp_path)  # loaded before `first` wrote anything

    a_id = _call(first, "new_chat", "session-a")["conversation_id"]
    b_id = _call(second, "new_chat", "session-b")["conversation_id"]

    persisted = _ownership(tmp_path)
    assert a_id in persisted.get("session-a", [])
    assert b_id in persisted.get("session-b", [])

    restored = CoreAPI(ROOT, data_dir=tmp_path)
    assert _call(restored, "current_chat", "session-a", conversation_id=a_id)["conversation_id"] == a_id
    assert _call(restored, "current_chat", "session-b", conversation_id=b_id)["conversation_id"] == b_id


def _ownership_worker(root: str, data_dir: str, session: str, count: int, ready) -> None:
    api = CoreAPI(Path(root), data_dir=Path(data_dir))
    ready.wait()
    for _ in range(count):
        _call(api, "new_chat", session)


def test_two_process_ownership_writers_keep_every_record(tmp_path: Path) -> None:
    CoreAPI(ROOT, data_dir=tmp_path)  # prepare layout once
    ctx = mp.get_context("spawn")
    ready = ctx.Barrier(2)
    processes = [
        ctx.Process(target=_ownership_worker, args=(str(ROOT), str(tmp_path), f"s{n}", 6, ready))
        for n in range(2)
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join(120)
        assert process.exitcode == 0
    persisted = _ownership(tmp_path)
    assert len(persisted.get("s0", [])) == 6
    assert len(persisted.get("s1", [])) == 6
    assert not set(persisted["s0"]) & set(persisted["s1"])
    assert not list((tmp_path / "data").glob(".session_ownership.json.*.tmp"))
