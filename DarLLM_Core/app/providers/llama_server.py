"""Runs llama.cpp's llama-server as a hidden child process, with one model at a time.

The process starts when a model is first needed, moves to another model on
request, and stops after a while without work, so the memory is free again.
"""
from __future__ import annotations

import logging
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

from app.core.errors import ModelLoadFailed, RuntimeUnavailable
from app.core.turn import Turn
from app.providers.llama_placement import LOG_LEVEL, Placement, PlacementLog, spilled
from app.services.card_memory import card_memory

logger = logging.getLogger(__name__)

# The server writes this once the model is loaded and questions are welcome.
_READY = re.compile(r"listening on (http://127\.0\.0\.1:\d+)")
_WINDOWS_DLL_MISSING = 0xC0000135


@dataclass(frozen=True, slots=True)
class Loaded:
    """What the process is started with. Any difference needs a new process."""

    model: Path
    context: int
    projector: Path | None = None


class _Process:
    def __init__(self, executable: Path, loaded: Loaded, *, gpu: bool, cache_mb: int) -> None:
        self.loaded = loaded
        self.gpu = gpu
        self.key = secrets.token_urlsafe(32)
        self.url: str | None = None
        self.lines: deque[str] = deque(maxlen=60)
        self.placement = PlacementLog(gpu)
        command = [
            str(executable), "--model", str(loaded.model), "--host", "127.0.0.1", "--port", "0",
            "--ctx-size", str(loaded.context), "--parallel", "1", "--cache-ram", str(cache_mb),
            "--reasoning", "off", "--no-ui", "--offline", "--log-verbosity", LOG_LEVEL, "--log-colors", "off",
        ]
        if loaded.projector:
            command += ["--mmproj", str(loaded.projector)]
        if not gpu:
            command += ["--device", "none", "--no-mmproj-offload"]
        # Settings meant for another llama.cpp on this computer must not change this one.
        env = {name: value for name, value in os.environ.items() if not name.upper().startswith("LLAMA_")}
        env["LLAMA_API_KEY"] = self.key  # Not an argument: other programs can read those.
        self.process = subprocess.Popen(
            command,
            cwd=executable.parent,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        end_with_this_program(self.process)
        self._reader = threading.Thread(target=self._read, name="darllm-llama-log", daemon=True)
        self._reader.start()

    def _read(self) -> None:
        # Always read to the end: a full pipe would freeze the server.
        for raw in self.process.stdout:
            line = raw.decode("utf-8", errors="replace").rstrip()
            self.lines.append(line)
            if self.url is None:
                self.placement.read(line)
            ready = _READY.search(line)
            if ready:
                self.url = ready[1]

    @property
    def alive(self) -> bool:
        return self.process.poll() is None

    def failure(self) -> str:
        self._reader.join(timeout=2)
        errors = [line for line in self.lines if re.search(r"\bE\b|error|failed", line)]
        return "\n".join(errors[-8:] or list(self.lines)[-8:])

    def stop(self) -> None:
        if self.alive:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        self._reader.join(timeout=2)
        if not self._reader.is_alive():
            self.process.stdout.close()


class LlamaServer:
    def __init__(
        self,
        executable: Path,
        *,
        idle_seconds: float = 600.0,
        start_timeout: float = 600.0,
        cache_mb: int = 1024,
    ) -> None:
        self.executable = Path(executable)
        self.idle_seconds = idle_seconds
        self.start_timeout = start_timeout
        self.cache_mb = cache_mb
        self._changed = threading.Condition()
        self._starting = threading.Lock()
        self._current: _Process | None = None
        self._wanted: Loaded | None = None  # What the present users need.
        self._users = 0
        self._idle_since = 0.0
        self._timer: threading.Timer | None = None
        self._closed = False

    @property
    def installed(self) -> bool:
        return self.executable.is_file()

    def loaded(self) -> Loaded | None:
        """Return what is in memory now."""
        current = self._current
        return current.loaded if current and current.url and current.alive else None

    def placement(self, *, look: bool = True) -> Placement | None:
        """Return where the model in memory is, once it is loaded.

        Without ``look`` it is only how the engine divided the model: no name of the card, and Windows is not asked.
        """
        current = self._current
        place = current.placement.result() if current and current.url and current.alive else None
        if place and not look:
            return replace(place, card=None)
        if place and place.card_bytes:
            return replace(place, spilled_bytes=spilled(card_memory(current.process.pid)))
        if place and place.held_bytes and (counted := card_memory(current.process.pid)):
            return replace(place, held_bytes=counted[0])  # Better than what the engine expected to need.
        return place

    @contextmanager
    def use(self, wanted: Loaded, turn: Turn | None = None) -> Iterator[tuple[str, str]]:
        """Yield the address and key of a server that has this model loaded.

        Another model leaves only when nobody uses it. A stopped turn ends the
        wait but not the loading, because the next question needs the same model.
        """
        with self._changed:
            while self._users and self._wanted != wanted:
                self._changed.wait(0.2)
                if turn is not None:
                    turn.check()
            self._wanted = wanted
            self._users += 1
        try:
            yield self._ready(wanted, turn)
        finally:
            with self._changed:
                self._users -= 1
                if not self._users:
                    self._rest()
                self._changed.notify_all()

    def _ready(self, wanted: Loaded, turn: Turn | None) -> tuple[str, str]:
        while not self._starting.acquire(timeout=0.2):
            if turn is not None:
                turn.check()
        try:
            current = self._current
            if not (current and current.alive and current.loaded == wanted):
                current = self._start(wanted, gpu=True)
            while True:
                if self._wait(current, turn):
                    return str(current.url), current.key
                reason = current.failure()
                if self._closed:
                    raise RuntimeUnavailable("DarLLM is closing.")
                if not current.gpu:
                    logger.error("llama.cpp could not load %s:\n%s", wanted.model, reason)
                    cause = re.search(r"error loading model: (.+)", reason)
                    raise ModelLoadFailed(f"The built-in engine could not load this model: {cause[1] if cause else reason[-300:]}")
                # A weak or broken graphics driver must not leave the user without an answer.
                logger.warning("llama.cpp did not start; trying without the graphics card:\n%s", reason)
                if turn is not None:
                    turn.report("load_cpu", 0)
                current = self._start(wanted, gpu=False)
        finally:
            self._starting.release()

    def _start(self, wanted: Loaded, *, gpu: bool) -> _Process:
        if not self.installed:
            raise RuntimeUnavailable("The built-in engine is not installed.")
        with self._changed:
            if self._closed:
                raise RuntimeUnavailable("DarLLM is closing.")
            if self._current:
                self._current.stop()
                self._current = None
            try:
                self._current = _Process(self.executable, wanted, gpu=gpu, cache_mb=self.cache_mb)
            except OSError as exc:
                raise RuntimeUnavailable(f"The built-in engine did not start: {exc}") from exc
            return self._current

    def _wait(self, current: _Process, turn: Turn | None) -> bool:
        """Return whether the server is ready; False means that it ended."""
        deadline = time.monotonic() + self.start_timeout
        while current.alive:
            if current.url:
                return True
            if turn is not None:
                turn.check()
            if time.monotonic() > deadline:
                current.stop()
                raise ModelLoadFailed("The model took too long to load.")
            time.sleep(0.05)
        if (current.process.returncode or 0) & 0xFFFFFFFF == _WINDOWS_DLL_MISSING:
            raise RuntimeUnavailable("The built-in engine needs the Microsoft Visual C++ runtime.")
        return False

    def _rest(self) -> None:
        self._idle_since = time.monotonic()
        if self._timer is None and self._current and not self._closed:
            self._watch(self.idle_seconds)

    def _watch(self, seconds: float) -> None:
        self._timer = threading.Timer(seconds, self._stop_if_idle)
        self._timer.daemon = True
        self._timer.start()

    def _stop_if_idle(self) -> None:
        with self._changed:
            self._timer = None
            if self._users or self._closed or not self._current:
                return
            left = self._idle_since + self.idle_seconds - time.monotonic()
            if left > 0:
                self._watch(left)
                return
            self._current.stop()
            self._current = None

    def discard(self, url: str) -> None:
        """Drop a server that broke off. Windows still calls it alive for a moment after a crash."""
        with self._changed:
            if self._current and self._current.url == url:
                self._current.stop()
                self._current = None

    def unload(self, model: Path) -> None:
        """Free the memory, unless an answer still needs it."""
        with self._changed:
            if self._current and self._current.loaded.model == model and not self._users:
                self._current.stop()
                self._current = None

    def free(self) -> None:
        """Free the memory of any model that nobody uses, also of one that is still loading after a stop."""
        with self._changed:
            if self._current and not self._users:
                self._current.stop()
                self._current = None

    def stop(self) -> None:
        with self._changed:
            self._closed = True
            if self._timer:
                self._timer.cancel()
            if self._current:
                self._current.stop()


_job = None


def end_with_this_program(process: subprocess.Popen) -> None:
    """Make Windows close the server with Core, even when Core crashes, so no memory stays taken."""
    global _job
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes

    class Limits(ctypes.Structure):
        # JOBOBJECT_EXTENDED_LIMIT_INFORMATION. Only the flags matter here.
        _fields_ = [
            ("times", ctypes.c_int64 * 2),
            ("flags", wintypes.DWORD),
            ("working_set", ctypes.c_size_t * 2),
            ("active_processes", wintypes.DWORD),
            ("affinity", ctypes.c_size_t),
            ("classes", wintypes.DWORD * 2),
            ("io", ctypes.c_uint64 * 6),
            ("memory", ctypes.c_size_t * 4),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    if _job is None:
        job = kernel.CreateJobObjectW(None, None)
        limits = Limits(flags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not job or not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            logger.warning("Windows refused a job for the engine (error %s).", ctypes.get_last_error())
            return
        _job = job  # Windows closes it, and ends the server, when this program ends.
    if not kernel.AssignProcessToJobObject(_job, int(process._handle)):
        logger.warning("The engine is not tied to this program (error %s).", ctypes.get_last_error())
