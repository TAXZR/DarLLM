import subprocess
import sys
import json
from types import SimpleNamespace
import pytest
from app.services.resource_monitor import ResourceMonitor


@pytest.mark.parametrize("reply,expected", [("AMD Radeon Test", "AMD Radeon Test"), ("", None),
                                           (PermissionError(), None), (subprocess.TimeoutExpired("probe", 2), None)])
def test_optional_windows_adapter_probe(monkeypatch, reply, expected):
    import app.services.resource_monitor as module
    monkeypatch.setattr(module.shutil, "which", lambda _: None)
    monkeypatch.setattr(sys, "platform", "win32")
    if hasattr(module, "_windows_gpu"):
        module._windows_gpu.cache_clear()
    def run(cmd, **kwargs):
        assert kwargs["timeout"] <= 2
        assert kwargs["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if isinstance(reply, Exception): raise reply
        return SimpleNamespace(returncode=0, stdout=json.dumps({"name": reply, "percent": None}))
    monkeypatch.setattr(subprocess, "run", run)
    metrics = ResourceMonitor._gpu_metrics()
    assert metrics["gpu_name"] == expected
    assert all(value is None for key, value in metrics.items() if key != "gpu_name")


def test_nvidia_metrics_are_preserved(monkeypatch):
    import app.services.resource_monitor as module
    monkeypatch.setattr(module.shutil, "which", lambda _: "nvidia-smi")
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=0, stdout="GPU, 50, 512, 2048, 60"))
    assert ResourceMonitor._gpu_metrics()["gpu_memory_used_gb"] == 0.5
