"""The token opens the whole Core API. The programs that Core starts must not get it."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

_TOKEN = "t" * 48
# Core with everything real except the server: it starts programs in the two ways Core does,
# with its own environment (Ollama, nvidia-smi) and with a copy of it (FFmpeg, Whisper, the decoder).
_CORE = """
import os, subprocess, sys
from pathlib import Path
import app.core_service.server as server
import app.main as program

def run_server(root, host, port, token, *rest):
    from app.core.turn import Turn
    from app.media import programs
    show = [sys.executable, "-c", "import os; print('child', sorted(os.environ.items()))"]
    here = Path.cwd()
    code, lines = programs.run(show, here, Turn(), engine=here)
    print("token", token)
    print("code", code, lines)
    print(subprocess.run(show, capture_output=True, text=True, check=True).stdout)

server.run_server = program.run_server = run_server
raise SystemExit({"main": program, "server": server}[sys.argv.pop(1)].main())
"""


def _start(entry, tmp_path, token):
    env = {**os.environ, "DARLLM_CORE_TOKEN": token, "DARLLM_DATA_DIR": str(tmp_path / "profile"), "STAYS": "yes"}
    return subprocess.run([sys.executable, "-B", "-c", _CORE, entry], cwd=Path(__file__).resolve().parents[1],
                          env=env, capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize("entry", ["main", "server"])
def test_programs_that_core_starts_do_not_get_its_token(tmp_path, entry):
    done = _start(entry, tmp_path, _TOKEN)
    assert done.returncode == 0, done.stderr
    assert f"token {_TOKEN}" in done.stdout, "Core itself still needs it"
    children = [line for line in done.stdout.splitlines() if "child [" in line]
    assert len(children) == 2, done.stdout
    for child in children:
        assert "'STAYS', 'yes'" in child, "the rest of the environment is unchanged"
        assert _TOKEN not in child and "DARLLM_CORE_TOKEN" not in child


def test_a_token_that_core_makes_itself_is_not_passed_on_either(tmp_path):
    done = _start("main", tmp_path, "short")
    assert done.returncode == 0, done.stderr
    made = next(line for line in done.stdout.splitlines() if line.startswith("token ")).split()[1]
    assert len(made) >= 32
    assert done.stdout.count(made) == 1 and "DARLLM_CORE_TOKEN" not in done.stdout


def test_the_server_alone_still_refuses_a_short_token(tmp_path):
    done = _start("server", tmp_path, "short")
    assert done.returncode != 0 and "at least 32" in done.stderr
