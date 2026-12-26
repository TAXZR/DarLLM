import os
from pathlib import Path

import pytest

from app.core import sandbox


@pytest.mark.skipif(os.name != "nt", reason="elsewhere psutil asks with signal 0, which harms nothing")
def test_owner_liveness_does_not_signal_processes(monkeypatch):
    def forbidden(*args):
        raise AssertionError("A liveness probe must never send a signal")

    monkeypatch.setattr(sandbox.os, "kill", forbidden)
    assert sandbox._pid_is_running(sandbox.os.getpid())


def test_build_inputs_and_default_image():
    root = Path(__file__).resolve().parents[1]
    dockerfile = (root / "Dockerfile").read_text()
    inputs = {word for line in dockerfile.splitlines() if line.startswith("COPY ") for word in line.split()[1:-1]}
    assert "requirements-core.txt" in inputs
    assert "image: darllm-sandbox:local" in (root / "docker-compose.sandbox.yml").read_text()

def test_docker_build_context_is_allowlisted():
    root = Path(__file__).resolve().parents[1]
    rules = [line for line in (root / ".dockerignore").read_text().splitlines() if line and not line.startswith("#")]
    assert rules[0] == "**"
    assert set(rules[1:]) == {"!app/", "!app/**", "!pyproject.toml", "!requirements-core.txt", "!README.md", "app/**/__pycache__/", "app/**/*.pyc"}
