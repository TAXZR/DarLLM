"""Independent spawned interpreters share just a synthetic profile and synchronization events."""
from datetime import datetime
import multiprocessing
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app.core.automation import AutomationManager
from app.core.automation_scheduler import AutomationScheduler


def run_tick(profile, when, arrived, begin, entered, release, crash):
    scheduler = AutomationScheduler(AutomationManager(profile), lambda job: effect(job))
    def effect(job):
        (profile / ("effect-" + str(os.getpid()))).write_text(job["id"])
        entered.set()
        if crash:
            os._exit(71)
        assert release.wait(15)
    arrived.set()
    assert begin.wait(15)
    scheduler.tick(when)


def due_time(job):
    return datetime.fromisoformat(job["next_run_at"]).timestamp() + 0.01


def test_two_processes_one_occurrence_and_no_expired_takeover(tmp_path):
    manager = AutomationManager(tmp_path)
    job = manager.create("synthetic", "test", 60)
    ctx = multiprocessing.get_context("spawn")
    begin, entered, release = (ctx.Event() for _ in range(3))
    ready = [ctx.Event(), ctx.Event()]
    workers = [ctx.Process(target=run_tick, args=(tmp_path, due_time(job), event, begin, entered, release, False))
               for event in ready]
    try:
        for child in workers:
            child.start()
        assert all(event.wait(10) for event in ready)
        begin.set()
        assert entered.wait(10)
        # While the winner is paused, even a far-future clock may not steal it.
        overlaps = []
        assert AutomationScheduler(AutomationManager(tmp_path), overlaps.append).tick(due_time(job) + 86400) == 0
        assert overlaps == []
    finally:
        release.set()
        begin.set()
        for child in workers:
            child.join(12)
            if child.is_alive():
                child.terminate()
                child.join(5)
    assert all(child.exitcode == 0 for child in workers)
    assert len(list(tmp_path.glob("effect-*"))) == 1
    assert AutomationManager(tmp_path).get(job["id"])["run_count"] == 1


def test_crash_after_effect_requires_explicit_rearm(tmp_path):
    manager = AutomationManager(tmp_path)
    job = manager.create("synthetic", "test", 60)
    ctx = multiprocessing.get_context("spawn")
    signal = ctx.Event()
    signal.set()
    # Named, because Linux removes an event that nobody holds before the child opened it.
    ready, entered = ctx.Event(), ctx.Event()
    child = ctx.Process(target=run_tick, args=(tmp_path, due_time(job), ready, signal, entered, signal, True))
    child.start()
    child.join(12)
    assert child.exitcode == 71
    assert len(list(tmp_path.glob("effect-*"))) == 1
    restored = AutomationManager(tmp_path)
    calls = []
    schedule = AutomationScheduler(restored, calls.append)
    assert schedule.tick(due_time(job) + 86400) == 0
    recovered = restored.get(job["id"])
    assert recovered["enabled"] is False
    assert recovered["run_state"] == "uncertain"
    assert recovered["run_count"] == 0
    next_job = restored.set_enabled(job["id"], True)
    assert schedule.tick(due_time(next_job)) == 1
    assert len(calls) == 1


def test_failed_handler_is_not_replayed_on_restart(tmp_path):
    manager = AutomationManager(tmp_path)
    job = manager.create("synthetic", "test", 60)
    calls = []
    def fail(_):
        calls.append("effect")
        raise RuntimeError("synthetic failure after effect")
    assert AutomationScheduler(manager, fail).tick(due_time(job)) == 0
    assert AutomationScheduler(AutomationManager(tmp_path), fail).tick(due_time(job) + 86400) == 0
    assert calls == ["effect"]


def test_cannot_rearm_an_unresolved_claim(tmp_path):
    manager = AutomationManager(tmp_path)
    job = manager.create("synthetic", "test", 60)
    observer = AutomationManager(tmp_path)
    with manager.claim_due(job, due_time(job)) as claimed:
        assert claimed
        observer.set_enabled(job["id"], False)
        with pytest.raises(ValueError, match="unresolved"):
            observer.set_enabled(job["id"], True)
    assert not observer.get(job["id"])["enabled"]


def test_corrupt_automation_data_does_not_block_core_health(tmp_path):
    from app.core_service.server import CoreAPI

    data = tmp_path / "profile"
    path = data / "data/automations.json"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"broken synthetic fixture")
    api = CoreAPI(Path(__file__).resolve().parents[1], data_dir=data)
    try:
        api.start()
        assert api.dispatch({"method":"health"})["healthy"]
        with pytest.raises(ValueError):
            api.app.automation.create("synthetic", "test", 60)
        assert path.read_bytes() == b"broken synthetic fixture"
    finally:
        api.shutdown()


@pytest.mark.skipif(os.name != "nt", reason="Windows mandatory byte-range lock")
@pytest.mark.parametrize("store", ["automations", "conversations"])
def test_contended_empty_lock_waits_without_writing_to_locked_byte(tmp_path, store):
    import msvcrt
    from app.core.conversations import ConversationManager

    directory = tmp_path / "data"
    directory.mkdir()
    entered = threading.Event()

    def writer():
        entered.set()
        if store == "automations":
            return AutomationManager(tmp_path).create("fixture", "test", 60)["id"]
        return ConversationManager(tmp_path).new_conversation()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with (directory / (store + ".lock")).open("a+b") as handle:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            future = pool.submit(writer)
            try:
                assert entered.wait(2)
                time.sleep(0.15)
            finally:
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        assert future.result(timeout=4)
