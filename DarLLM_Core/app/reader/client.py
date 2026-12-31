"""Asks the reader, a program of its own, to open files. Nothing here opens one itself.

What comes back is not trusted either: a file could have taken the reader over.
"""
from __future__ import annotations

import json
import logging
import shutil
import sys
from collections.abc import Callable, Iterable, Sequence
from functools import cache
from pathlib import Path
from typing import Any

from app.core.file_types import UnreadableFile
from app.core.turn import Turn
from app.edit.steps import EditProblem
from app.reader.box import GB, WINDOWS, Box, stopped

logger = logging.getLogger(__name__)

MARK = "@darllm "  # Begins a line that is meant for Core. The libraries write lines too.
ANSWER = "answer.json"
_MOST_ANSWER = 256 << 20
CORE = Path(__file__).resolve().parents[2]
_STAGES = frozenset({"pages", "scan", "archive", "edit_files", "edit_pages", "edit_shrink"})
_ERRORS: dict[str, Callable[[str, str], Exception]] = {
    "unreadable": UnreadableFile,
    "edit": lambda _, text: EditProblem(text),
    "value": lambda _, text: ValueError(text),
    "index": lambda _, text: IndexError(text),
    "missing": lambda _, text: FileNotFoundError(text),
    "other": lambda _, text: RuntimeError(text),
}


def ask(
    task: str,
    files: Iterable[str | Path] = (),
    *,
    turn: Turn | None = None,
    folders: Sequence[Path] = (),
    memory: int = 2 * GB,
    quiet: float = 120,
    longest: float = 3600,
    keep: Callable[[Box, Any], Any] | None = None,
    **arguments: Any,
) -> Any:
    """Return what ``task`` of worker.py makes of the files.

    ``folders`` may be read too: parts of DarLLM, such as the languages of the scan
    reader. ``keep`` takes the files that were made out of the box before it is gone.
    """
    turn = turn or Turn()
    python, programs = python_command()

    def hear(line: str) -> None:
        if line.startswith(MARK):
            try:
                stage, done, total = json.loads(line[len(MARK):])
                if stage in _STAGES:
                    turn.report(stage, int(done), int(total))
            except (ValueError, TypeError):
                pass  # Only a sign of life.

    with Box(map(Path, files), programs=[*programs, *folders]) as box:
        job = {"task": task, "files": list(map(str, box.files)), "folder": str(box.folder), "arguments": arguments}
        code, said = box.run(
            [*python, CORE / "app" / "reader" / "worker.py", *_packages()],
            turn, memory=memory, quiet=quiet, longest=longest, text=json.dumps(job).encode(), on_line=hear,
        )
        if code:
            logger.error("The reader ended with %#x at the task %s:\n%s", code & 0xFFFFFFFF, task, said)
            raise stopped("reader_crashed")
        answer = _answer(box)
        if "error" in answer:
            raise _error(answer)
        return keep(box, answer.get("result")) if keep else answer.get("result")


def _answer(box: Box) -> dict[str, Any]:
    raw = box.made(ANSWER, _MOST_ANSWER).read_bytes()
    try:
        answer = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise stopped("reader_crashed") from exc
    if not isinstance(answer, dict):
        raise stopped("reader_crashed")
    return answer


def _error(answer: dict[str, Any]) -> Exception:
    kind, code, text = (str(answer.get(name) or "")[:2000] for name in ("error", "code", "text"))
    if kind == "memory":
        return stopped("reader_memory")
    if kind == "other":
        logger.error("The reader failed:\n%s", text)
    return _ERRORS.get(kind, _ERRORS["other"])(code, text)


def move(box: Box, name: str, target: Path) -> Path:
    """Take a file that the reader made out of its folder."""
    # Copied, so that it gets the rights of its new place and not those of the box.
    shutil.copyfile(box.made(name), target)
    return target


@cache
def python_command() -> tuple[list[str | Path], list[Path]]:
    """Return how to start Python in the box, and the folders that it must be able to read there."""
    # The python.exe of a virtual environment only starts another one, and the box forbids that.
    python = Path(getattr(sys, "_base_executable", "") or sys.executable).resolve() if WINDOWS else Path(sys.executable)
    command = [python, "-I", "-S", "-B", "-X", "utf8"]
    return command, [Path(sys.base_prefix), *map(Path, _packages()), CORE / "app"]


def _packages() -> list[str]:
    return [path for path in sys.path if Path(path).name in {"site-packages", "dist-packages"}]
