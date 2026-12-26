"""Reads an answer aloud, one short piece at a time."""
from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
from pathlib import Path

from app.core.turn import Turn
from app.media.catalog import MediaProblem
from app.media.programs import run
from app.media.speech_text import language, pieces
from app.media.store import MediaModels

logger = logging.getLogger(__name__)

_WORKER = Path(__file__).with_name("speak_worker.py")


def speak(models: MediaModels, text: str, part: int, turn: Turn) -> tuple[bytes, int]:
    """Return a WAV file with one piece of the text, and how many pieces there are."""
    model = models.current("voices")
    if model is None:
        raise MediaProblem("no_voice_model", "There is no model for reading aloud.")
    said = pieces(text)
    if not said:
        raise MediaProblem("nothing_to_say", "This text has nothing that can be read aloud.")
    if not 0 <= part < len(said):
        raise IndexError(part)
    job = {"text": said[part], "lang": language(said[part]), "voice": 0, "threads": max(1, min(4, (os.cpu_count() or 2) // 2))}
    with models.use(model) as (folder, engine), tempfile.TemporaryDirectory(prefix="darllm-voice-") as work:
        library = next(engine.glob("*sherpa-onnx-c-api.*"))
        target = Path(work) / "out.wav"
        code, reason = run([sys.executable, "-I", _WORKER, library, target], folder, turn, engine=engine, text=json.dumps(job).encode())
        if code or not target.is_file():
            logger.error("The voice engine ended with %s:\n%s", code, reason)
            raise MediaProblem("voice_failed", "The engine could not read this aloud.")
        return target.read_bytes(), len(said)
