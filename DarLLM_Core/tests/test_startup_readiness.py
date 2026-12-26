"""Startup must expose the local API independently of optional model discovery."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.core.orchestrator import Orchestrator


def test_core_becomes_ready_with_silent_runtime(tmp_path):
    root = Path(__file__).resolve().parents[1]
    ready = tmp_path / "ready.json"
    with socket.socket() as stalled:
        stalled.bind(("127.0.0.1", 0))
        stalled.listen()
        env = os.environ.copy()
        env.pop("DARLLM_RUNTIME_REQUEST_TIMEOUT", None)
        env.pop("PYTHONPATH", None)
        env.update(DARLLM_CORE_TOKEN="a" * 48, DARLLM_LOCAL_RUNTIME_URL=f"http://127.0.0.1:{stalled.getsockname()[1]}",
                   APPDATA=str(tmp_path / "roaming"), LOCALAPPDATA=str(tmp_path / "local"),
                   ProgramFiles=str(tmp_path / "programs"), PATH=os.environ.get("SystemRoot", "") + "/System32")
        with (tmp_path / "core.log").open("wb") as log:
            child = subprocess.Popen([sys.executable, "-B", "-m", "app.main", "--port", "0",
                                      "--data-dir", str(tmp_path / "profile"), "--ready-file", str(ready)],
                                     cwd=root, env=env, stdout=log, stderr=log)
            try:
                deadline = time.monotonic() + 15
                while not ready.exists() and child.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.05)
                assert ready.exists(), "Core missed launch deadline while optional endpoint was silent"
                port = json.loads(ready.read_text())["port"]
                request = urllib.request.Request(f"http://127.0.0.1:{port}/api", data=b'{"method":"health"}',
                                                 headers={"Authorization": "Bearer " + env["DARLLM_CORE_TOKEN"]})
                with urllib.request.urlopen(request, timeout=2) as response:
                    assert json.load(response)["healthy"] is True
            finally:
                child.terminate()
                child.wait(timeout=5)


def test_start_registers_providers_without_optional_io(tmp_path, monkeypatch):
    app = Orchestrator(Path(__file__).resolve().parents[1], data_dir=tmp_path)
    calls = []
    monkeypatch.setattr(app.local_runtime, "ensure_server", lambda: calls.append("ensure") or False)
    monkeypatch.setattr(app.local_runtime, "list_models", lambda: calls.append("list") or [])
    monkeypatch.setattr(app.package_local_runtime, "list_models", lambda: [])
    try:
        app.start()
        assert calls == []
        assert "local-runtime" in app.model_manager.providers
        app.refresh_models()
        assert "list" in calls
    finally:
        app.shutdown()


def test_first_automation_discovers_models_before_running(tmp_path, monkeypatch):
    app = Orchestrator(Path(__file__).resolve().parents[1], data_dir=tmp_path)
    calls = []
    monkeypatch.setattr(app.model_manager, "refresh", lambda: calls.append("discover"))
    monkeypatch.setattr(app.brain, "run", lambda req: calls.append("run"))
    try:
        app.start()
        app._run_automation({"id": "synthetic", "prompt": "test"})
        assert calls == ["discover", "run"]
    finally:
        app.shutdown()


@pytest.mark.parametrize("delay", [0, 0.05])
def test_first_model_use_discovers_a_responsive_runtime(tmp_path, monkeypatch, delay):
    calls = []

    class Runtime(BaseHTTPRequestHandler):
        def respond(self):
            calls.append(self.path)
            time.sleep(delay)
            data = {"models": [{"name": "synthetic-chat"}]} if self.path == "/api/tags" else {}
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(data).encode())

        do_GET = do_POST = respond

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Runtime) as server:
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        monkeypatch.setenv("DARLLM_LOCAL_RUNTIME_URL", f"http://127.0.0.1:{server.server_port}")
        app = Orchestrator(Path(__file__).resolve().parents[1], data_dir=tmp_path)
        try:
            app.start()
            assert calls == []
            assert app.ensure_chat_model() == "local:synthetic-chat"
            assert "/api/tags" in calls
        finally:
            app.shutdown()
            server.shutdown()
            worker.join()
