"""Turns a recording into a WAV file inside the box. The engine that listens gets only that."""
from __future__ import annotations

import logging
import wave
from pathlib import Path

from app.core.file_types import UnreadableFile
from app.core.turn import Turn
from app.reader.box import GB, Box
from app.reader.client import CORE, python_command

logger = logging.getLogger(__name__)

_WORKER = CORE / "app" / "media" / "decode_worker.py"


def decode(path: Path, target: Path, engine: Path, turn: Turn) -> None:
    """``engine`` is the folder that has libsndfile. What that cannot read goes to the decoders of Windows."""
    library = next(engine.glob("libsndfile*"), engine / "libsndfile_x64.dll")
    python, programs = python_command()
    with Box([path], programs=[*programs, engine]) as box:
        # It says nothing while it works, and three hours of sound take about a minute.
        code, said = box.run(
            [*python, _WORKER, library, box.files[0], box.folder / "in.wav"],
            turn, memory=2 * GB, quiet=1800, libraries=engine,
        )
        if code:
            logger.warning("A recording could not be opened (%#x): %s", code & 0xFFFFFFFF, said)
            raise UnreadableFile("damaged", "The sound of this file could not be read. It may be damaged, have no sound, "
                                            "or be of a type that this computer cannot play.")
        _copy_sound(box.made("in.wav"), target)


def _copy_sound(made: Path, target: Path) -> None:
    """Write only the sound anew. A file that took the reader over could have made anything else."""
    try:
        with wave.open(str(made), "rb") as source, wave.open(str(target), "wb") as output:
            channels, width, rate = source.getnchannels(), source.getsampwidth(), source.getframerate()
            if not (1 <= channels <= 64 and width == 2 and 1000 <= rate <= 768_000):
                raise wave.Error("No sound that was asked for.")
            output.setnchannels(channels)
            output.setsampwidth(width)
            output.setframerate(rate)
            while frames := source.readframes(1 << 16):
                output.writeframes(frames)
    except (wave.Error, EOFError) as exc:
        raise UnreadableFile("damaged", "The sound of this file could not be read.") from exc
