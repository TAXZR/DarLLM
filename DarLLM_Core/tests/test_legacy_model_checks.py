from pathlib import Path
import os
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
LEGACY_CHECKS = [
    "test_model_manager_hardening_v0_21.py",
    "test_model_package_manager.py",
    "test_model_runtime_names.py",
    "test_model_validation_gate.py",
    "test_package_delete_runtime_cleanup.py",
    "test_package_inspector.py",
    "test_package_model_bridge.py",
    "test_package_runtime_bridge.py",
    "test_package_runtime_reuse.py",
    "test_registry_connection.py",
    "test_registry_sync.py",
]


def test_legacy_model_checks():
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    for filename in LEGACY_CHECKS:
        result = subprocess.run([sys.executable, str(ROOT / "tests" / filename)], cwd=ROOT, env=env, capture_output=True, text=True, timeout=180)
        assert result.returncode == 0, f"{filename} failed:\n{result.stdout}\n{result.stderr}"
