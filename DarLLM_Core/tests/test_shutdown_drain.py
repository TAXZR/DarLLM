import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from contextlib import nullcontext
from types import SimpleNamespace

from app.core.automation_scheduler import AutomationScheduler


def test_scheduler_stop_waits_for_active_runner_and_does_not_claim_more():
    entered, release = threading.Event(), threading.Event()
    calls = []
    jobs = [{"id": "one"}, {"id": "two"}]
    manager = SimpleNamespace(due=lambda _: jobs, claim_due=lambda item, now: nullcontext(item))

    def run(job):
        calls.append(job["id"])
        entered.set()
        release.wait(5)

    scheduler = AutomationScheduler(manager, run)
    scheduler.start()
    try:
        assert entered.wait(2)
        stopper = threading.Thread(target=scheduler.stop)
        stopper.start()
        stopper.join(2.2)
        assert stopper.is_alive(), "stop must not forget a running job"
    finally:
        release.set()
        scheduler.stop()
    stopper.join(3)
    assert calls == ["one"]


def test_parent_pipe_eof_stops_real_core_orderly(tmp_path):
    ready = tmp_path / "ready.json"
    env = os.environ.copy()
    env.update(DARLLM_PARENT_PIPE="1", APPDATA=str(tmp_path / "roaming"), LOCALAPPDATA=str(tmp_path / "local"),
               ProgramFiles=str(tmp_path / "programs"), PATH=os.environ.get("SystemRoot", "") + "/System32",
               DARLLM_DATA_DIR=str(tmp_path / "profile"), DARLLM_LOCAL_RUNTIME_URL="http://127.0.0.1:1")
    root = Path(__file__).resolve().parents[1]
    with (tmp_path / "core.log").open("wb") as log:
        child = subprocess.Popen([sys.executable, "-B", "-m", "app.main", "--port", "0", "--ready-file", str(ready)],
                                 cwd=root, env=env, stdin=subprocess.PIPE, stdout=log, stderr=log)
        try:
            deadline = time.monotonic() + 10
            while not ready.exists() and child.poll() is None and time.monotonic() < deadline:
                time.sleep(0.03)
            assert ready.exists()
            child.stdin.close()
            assert child.wait(timeout=4) == 0
            assert not ready.exists()
        finally:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=5)
