"""Runs a program that opens a file nobody vouches for.

On Windows it sits in a box (windows_box.py): without a network, with the right to
read the given files and the program itself, and with one folder of its own to
write in. Everywhere it gets a short environment without Core's secrets, and it is
ended when it takes too long. DarLLM's Core runs on Windows only; elsewhere, where
it is developed, there is no wall around the program.
"""
from __future__ import annotations

import logging
import os
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Sequence
from functools import cache
from pathlib import Path

from app.core.file_types import UnreadableFile
from app.core.turn import Turn

logger = logging.getLogger(__name__)

WINDOWS = os.name == "nt"
if WINDOWS:
    from app.reader import windows_box

GB = 1 << 30
_KEEP = 60  # The last lines, which say why it failed.
_LONGEST = 12 * 3600.0  # Even a long video on a slow computer is done by then.
_SPARE = 200 << 20  # So much of the disk is never filled.
_CAPABILITY = "darllmReader"  # The program's own files are open to whoever has it.
_STORE = ";AC)"  # Every such container, as Windows writes it. Windows opens C:\Program Files to it.


class ReaderStopped(UnreadableFile):
    """The program ended before it was done. DarLLM itself goes on."""


def stopped(code: str) -> ReaderStopped:
    return ReaderStopped(code, {
        "reader_crashed": "The separate program that opens files stopped at this file, so nothing was read from it. "
                          "The file may be damaged, or made to do harm. DarLLM itself is fine.",
        "reader_slow": "Opening this file took too long, so it was stopped. DarLLM itself is fine.",
        "reader_memory": "Opening this file needs more memory than a file may take, so it was stopped. DarLLM itself is fine.",
        "reader_disk": "What came out of this file filled the disk, so it was stopped. DarLLM itself is fine.",
        "reader_refused": "Windows did not let DarLLM start the closed-off program that opens files, "
                          "and DarLLM does not open them without it. The log says why.",
    }[code])


class Box:
    """One job: the files that may be read, and a folder that is gone afterwards.

    with Box([path]) as box:
        box.run([program, box.files[0]], turn, ...)
    """

    def __init__(self, files: Iterable[Path] = (), *, programs: Iterable[Path] = ()) -> None:
        self._given = [Path(path).absolute() for path in files]
        self._programs = [Path(path).absolute() for path in programs]
        self.files: list[Path] = []
        self._opened: list[Path] = []
        self._container: windows_box.Container | None = None

    def __enter__(self) -> Box:
        # The name cannot be guessed, and no other box may look into the folder.
        self.folder = Path(tempfile.gettempdir()).resolve() / f"darllm-reader-{secrets.token_hex(16)}"
        self.folder.mkdir(mode=0o700)
        try:
            if WINDOWS:
                self._container = _new_container()
                windows_box.allow(self.folder, self._container.sid, windows_box.CHANGE)
                for program in self._programs:
                    _open_program(program)
            for number, path in enumerate(self._given):
                self.files.append(self._readable(path, number))
        except BaseException as exc:
            self.__exit__()
            if WINDOWS and isinstance(exc, windows_box.BoxError):
                logger.error("The box for a file could not be built.", exc_info=exc)
                raise stopped("reader_refused") from exc
            raise
        return self

    def _readable(self, path: Path, number: int) -> Path:
        if not path.is_file():
            raise FileNotFoundError(path.name)
        if WINDOWS:
            try:
                windows_box.allow(path, self._container.sid)
                self._opened.append(path)
            except windows_box.BoxError:
                # A disk without rights, such as a USB stick with exFAT. The copy is on one that has them.
                logger.info("A file is copied for the reader, because its disk knows no rights.", exc_info=True)
                home = self.folder / f"in-{number}"
                home.mkdir()
                return Path(shutil.copyfile(path, home / path.name))
        return path

    def __exit__(self, *_: object) -> None:
        for path in self._opened:
            try:
                windows_box.forbid(path, self._container.sid)
            except OSError:
                # Nobody will ever have this container's name again.
                logger.info("A right that was given for one job is still there.", exc_info=True)
        self._opened.clear()
        if self._container:
            self._container.delete()
            self._container = None
        shutil.rmtree(self.folder, ignore_errors=True)

    def made(self, name: str, most: int | None = None) -> Path:
        """Return a file that the program wrote, and never what lies behind a link that it left instead.

        ``most`` is for a file that Core reads into its own memory.
        """
        path = self.folder / name
        if Path(name).name != name or name in {"", ".", ".."}:
            raise stopped("reader_crashed")
        try:
            about = path.lstat()
        except OSError as exc:
            raise stopped("reader_crashed") from exc
        # On Windows a hard link needs rights to its target, which the program does not have.
        if not stat.S_ISREG(about.st_mode) or getattr(about, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise stopped("reader_crashed")
        if most is not None and about.st_size > most:
            raise stopped("reader_memory")
        return path

    def run(
        self,
        command: Sequence[str | Path],
        turn: Turn,
        *,
        memory: int,
        quiet: float,
        longest: float = _LONGEST,
        text: bytes = b"",
        on_line: Callable[[str], None] | None = None,
        libraries: Path | None = None,
    ) -> tuple[int, str]:
        """Return the exit code and the last lines.

        It may be silent for ``quiet`` seconds, and take ``longest`` in all. A stopped
        turn ends the program and raises TurnStopped.
        """
        turn.check()
        process = self._start(command, memory, _environment(self.folder, libraries))
        lines: deque[str] = deque(maxlen=_KEEP)
        watch = _Watch(process.kill, quiet, longest, self.folder)
        try:
            turn.on_stop(process.kill)
            watch.start()
            try:
                process.stdin.write(text)
                process.stdin.close()
            except OSError:
                pass  # It ended already. Its lines say why.
            for line in read_lines(process.stdout):
                watch.heard()
                lines.append(line)
                if on_line:
                    on_line(line)
            code = process.wait()
        finally:
            watch.stop()
            _close(process)
        turn.check()
        if watch.late:
            logger.warning("A program that opens files was ended (%s):\n%s", watch.late, "\n".join(lines))
            raise stopped(watch.late)
        if WINDOWS and code == windows_box.OUT_OF_MEMORY:
            raise stopped("reader_memory")
        return code, "\n".join(lines)

    def _start(self, command: Sequence[str | Path], memory: int, env: dict[str, str]):
        if WINDOWS:
            try:
                return windows_box.Boxed(
                    command, self.folder, env, container=self._container.sid,
                    capabilities=[windows_box.capability(_CAPABILITY)], memory=memory,
                )
            except windows_box.BoxError as exc:
                logger.error("Windows did not start the program that opens files.", exc_info=exc)
                raise stopped("reader_refused") from exc
        process = subprocess.Popen(
            [str(part) for part in command], cwd=self.folder, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        if sys.platform == "linux":
            import resource

            resource.prlimit(process.pid, resource.RLIMIT_DATA, (memory, memory))
        return process


class _Watch:
    """Ends a program that says nothing for too long, goes on for too long, or fills the disk."""

    def __init__(self, end: Callable[[], None], quiet: float, longest: float, folder: Path) -> None:
        self.late = ""  # Then the code that says why.
        self._folder = folder
        self._least = min(_SPARE, shutil.disk_usage(folder).free // 2)
        self._end, self._quiet = end, quiet
        self._last = time.monotonic()
        self._limit = self._last + longest
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._look, name="darllm-reader-watch", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def heard(self) -> None:
        self._last = time.monotonic()

    def stop(self) -> None:
        self._done.set()

    def _look(self) -> None:
        why = "reader_slow"
        while (left := min(self._last + self._quiet, self._limit) - time.monotonic()) > 0:
            if self._done.wait(min(left, 2)):
                return
            if shutil.disk_usage(self._folder).free < self._least:
                why = "reader_disk"
                break
        if not self._done.is_set():
            self.late = why
            self._end()


def _close(process) -> None:
    if WINDOWS:
        process.close()
        return
    if process.poll() is None:
        process.kill()
        process.wait()
    process.stdout.close()


def read_lines(output):
    """Yield what a program writes line by line. Progress ends in a carriage return, not in a new line."""
    left = b""
    while data := output.read1(4096):
        *whole, left = (left + data).replace(b"\r", b"\n").split(b"\n")
        for line in whole:
            if line.strip():
                yield line.decode("utf-8", errors="replace").rstrip()
        left = left[-65_536:]  # A line without end must not fill the memory of Core.
    if left.strip():
        yield left.decode("utf-8", errors="replace").rstrip()


def _environment(folder: Path, libraries: Path | None) -> dict[str, str]:
    """Only what a program needs to start. Core's own settings, tokens and keys are not in it."""
    if WINDOWS:
        root = os.environ.get("SystemRoot", r"C:\Windows")
        return {
            "PATH": rf"{root}\System32", "SystemDrive": os.environ.get("SystemDrive", "C:"), "SystemRoot": root,
            # Windows gives the container places of its own for these three, but wants to see them.
            "LOCALAPPDATA": str(folder), "TEMP": str(folder), "TMP": str(folder), "windir": root,
        }
    env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": str(folder), "TMPDIR": str(folder)}
    return {**env, "LD_LIBRARY_PATH": str(libraries)} if libraries else env


def _new_container() -> windows_box.Container:
    _tidy()
    return windows_box.Container()


@cache
def _tidy() -> None:
    windows_box.delete_old_containers()


@cache
def _open_program(path: Path) -> None:
    """Let the box read a part of DarLLM itself. Done once in each run, because an update brings new files."""
    path = path.resolve()  # The rights of a link do not reach what it leads to.
    who = windows_box.capability(_CAPABILITY)
    if not windows_box.names(path, who) and not windows_box.names(path, _STORE):
        windows_box.allow(path, who)
