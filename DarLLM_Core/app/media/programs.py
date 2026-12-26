"""Runs an engine for one job, as a hidden program that ends with the job.

Its memory is free again afterwards, and a fault in it cannot take DarLLM along.
"""
from __future__ import annotations

import os
import subprocess
from collections import deque
from collections.abc import Callable, Sequence
from pathlib import Path

from app.core.turn import Turn
from app.providers.llama_server import end_with_this_program

_KEEP = 60  # The last lines, which say why it failed.


def run(
    command: Sequence[str | Path],
    folder: Path,
    turn: Turn,
    *,
    engine: Path,
    text: bytes = b"",
    on_line: Callable[[str], None] | None = None,
) -> tuple[int, str]:
    """Return the exit code and the last lines. A stopped turn ends the program and raises TurnStopped."""
    turn.check()
    # On Windows a program finds its libraries beside itself. Other systems need to be told.
    env = os.environ if os.name == "nt" else {**os.environ, "LD_LIBRARY_PATH": str(engine)}
    process = subprocess.Popen(
        [str(part) for part in command], cwd=folder, env=env, stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    lines: deque[str] = deque(maxlen=_KEEP)
    try:
        end_with_this_program(process)
        turn.on_stop(process.kill)
        try:
            process.stdin.write(text)
            process.stdin.close()
        except OSError:
            pass  # It ended already. Its lines say why.
        for line in _lines(process):
            lines.append(line)
            if on_line:
                on_line(line)
        code = process.wait()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        process.stdout.close()
    turn.check()
    return code, "\n".join(lines)


def _lines(process: subprocess.Popen):
    """Yield what it writes line by line. Progress ends in a carriage return, not in a new line."""
    left = b""
    while data := process.stdout.read1(4096):
        *whole, left = (left + data).replace(b"\r", b"\n").split(b"\n")
        for line in whole:
            if line.strip():
                yield line.decode("utf-8", errors="replace").rstrip()
    if left.strip():
        yield left.decode("utf-8", errors="replace").rstrip()
