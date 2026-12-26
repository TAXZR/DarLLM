"""Writes down what is said in a recording or a video, with whisper.cpp."""
from __future__ import annotations

import json
import logging
import os
import re
import sys
import tempfile
from pathlib import Path

from app.core.file_types import UnreadableFile
from app.core.turn import Turn
from app.media.catalog import MediaProblem
from app.media.programs import run
from app.media.store import MediaModels

logger = logging.getLogger(__name__)

_PROGRESS = re.compile(r"progress =\s*(\d+)%")
_PARAGRAPH = 30  # Seconds. Each one starts with its time, so an answer can name the place.
_WORKER = Path(__file__).with_name("decode_worker.py")


def _suffix() -> str:
    return ".exe" if os.name == "nt" else ""


class Listener:
    def __init__(self, models: MediaModels) -> None:
        self.models = models

    @property
    def model_id(self) -> str:
        """Which model would listen now, or "" when there is none. A better one hears again."""
        model = self.models.current("listening")
        return model.id if model else ""

    def write_down(self, path: Path, turn: Turn) -> str:
        model = self.models.current("listening")
        if model is None:
            raise UnreadableFile(
                "no_listener",
                "This is a recording, and DarLLM has no model for listening yet. "
                "The user can download one from the models screen, under recordings.",
            )
        with self.models.use(model) as (folder, engine), tempfile.TemporaryDirectory(prefix="work-", dir=folder) as work:
            place = Path(work)
            turn.report("listen", 0, 100)
            self._decode(path, place, engine, turn)

            def progress(line: str) -> None:
                found = _PROGRESS.search(line)
                if found:
                    turn.report("listen", min(100, int(found[1])), 100)

            cores = os.cpu_count() or 2
            # The program cannot open a path with Arabic in it on Windows, so every name here is short and plain.
            code, said = run(
                [engine / f"whisper-cli{_suffix()}", "-m", "../model.bin", "-f", "in.wav", "-l", "auto", "-pp",
                 "-oj", "-of", "out", "-t", str(max(min(cores, 4), min(8, cores // 2)))],
                place, turn, engine=engine, on_line=progress,
            )
            result = place / "out.json"
            if code or not result.is_file():
                logger.error("whisper.cpp ended with %s:\n%s", code, said)
                raise MediaProblem("listening_failed", "The engine could not listen to this recording.")
            text = _paragraphs(json.loads(result.read_text(encoding="utf-8", errors="replace")))
        if not text:
            raise UnreadableFile("empty", "No speech was heard in this recording.")
        return text

    def _decode(self, path: Path, place: Path, engine: Path, turn: Turn) -> None:
        library = next(engine.glob("libsndfile*"), engine / "libsndfile_x64.dll")
        code, said = run(
            [sys.executable, "-I", _WORKER, library, path, place / "in.wav"], place, turn, engine=engine
        )
        if code:
            logger.warning("A recording could not be opened (%s): %s", code, said)
            raise UnreadableFile("damaged", "The sound of this file could not be read. It may be damaged, have no sound, "
                                            "or be of a type that this computer cannot play.")


def _paragraphs(result: dict) -> str:
    lines: list[tuple[int, list[str]]] = []
    last = ""
    for segment in result.get("transcription") or []:
        words = " ".join(str(segment.get("text") or "").split())
        # In silence the model sometimes repeats its last sentence.
        if not words or words == last or not any(map(str.isalnum, words)):
            continue
        last = words
        begin = int((segment.get("offsets") or {}).get("from") or 0) // 1000
        if not lines or begin - lines[-1][0] >= _PARAGRAPH:
            lines.append((begin, []))
        lines[-1][1].append(words)
    return "\n".join(f"[{_time(begin)}] {' '.join(words)}" for begin, words in lines)


def _time(seconds: int) -> str:
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02}:{rest % 60:02}" if hours else f"{rest // 60}:{rest % 60:02}"
