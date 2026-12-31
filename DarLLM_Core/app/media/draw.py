"""Makes a picture from words with stable-diffusion.cpp, on the graphics card or on the processor."""
from __future__ import annotations

import json
import logging
import math
import os
import re
import secrets
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from functools import cache
from importlib.resources import files
from pathlib import Path

from app.core.file_types import UnreadableFile
from app.core.models import AIRequest
from app.core.passages import fold
from app.core.turn import Turn, TurnStopped
from app.media.catalog import MediaModel, MediaProblem
from app.media.programs import run
from app.media.store import MediaModels
from app.reader.box import ReaderStopped
from app.reader.pictures import for_drawing, is_blank

logger = logging.getLogger(__name__)

# Width and height as parts of the side. The number of dots stays about the same.
SHAPES = {"square": (1.0, 1.0), "wide": (1.25, 0.75), "tall": (0.75, 1.25)}
MODES = {"image": "square", **{f"image:{shape}": shape for shape in SHAPES}}
_SLOW_SIDE = 512  # On the processor, where a larger picture would take many minutes.
_LARGEST_SOURCE = 1024
_STEP = re.compile(r"\|\s*(\d+)/(\d+) - .*?(?:s/it|it/s)")
_SAMPLING = "sampling started"
_TRANSLATE_WITH_TEXT = (
    "The user wishes for a picture about a text. Write the description of that picture in English for a program that "
    "draws. The program never sees the text, so say what is in the picture: people, animals, things, place and light. "
    "Take them from the text. Never write \"the project\", \"the text\" or \"the story\", and no names of files or code.\n"
    "Write one English sentence and nothing else.\n\n"
    "Example. Text: an app that orders bread from bakeries near you. Wish: a logo for the app.\n"
    "A simple flat logo of a loaf of bread inside a map pin, on a plain background."
)
# How much of the earlier answer is enough to know what it is about.
_EARLIER = 1500
_BACK = re.compile(
    r"\b(?:هذا|هذه|هذي|هاذا|هاذي|ارسمه|ارسمها|عنه|عنها|السابق|السابقه|(?:اللي|الي) (?:فوق|قبل))\b"
    r"|\b(?:ال|لل|بال|[لب]?هال)(?:مشروع|فكره|قصه|موضوع|كلام|ملخص)\b"
    r"|\bل?(?:مشروع|فكرت|قصت|موضوع)(?:ي|نا)\b"
    r"|\bdraw (?:it|this|that)\b|\bthe above\b|\b(?:the|this|my) (?:project|story|idea|topic)\b"
)
_LORA = re.compile(r"<\s*lora\s*:[^>]*>?", re.IGNORECASE)
_WORD = re.compile(r"[^\W\d_]+")
_STARTS = ("ال", "وال", "بال", "فال", "كال", "ولل", "لل", "و", "ب", "ف", "ل", "ك")
_TRANSLATE = (
    "The user describes a picture, often in Arabic of the Gulf. Translate the description into English for a program "
    "that draws it.\n"
    "Arabic is written without vowels, so one word can have several meanings. Always take the meaning that can be seen "
    "in a picture and that fits the rest.\n"
    "Keep every detail that the user gave, and add none. Leave out words that only ask, such as \"draw me\". "
    "Write one English sentence and nothing else."
)
_TRANSLATE_CHANGE = (
    "The user has a picture and says what to change in it, often in Arabic of the Gulf. Translate this into English for "
    "a program that changes pictures.\n"
    "Arabic is written without vowels, so one word can have several meanings. Always take the meaning that can be seen "
    "in a picture and that fits the rest.\n"
    "Keep every detail that the user gave, and add none. Write one short English command and nothing else, such as "
    "\"Make the car red\" or \"Remove the man on the left\"."
)


def check(models: MediaModels, message: str, pictures: list[str], others: bool, can_translate: bool) -> MediaModel:
    """Return the model that will draw, or say why it cannot. Nothing has begun yet."""
    model = models.current("images")
    if model is None:
        raise MediaProblem("no_image_model", "There is no model for drawing.")
    if others or len(pictures) > 1:
        raise MediaProblem("image_files", "Drawing takes one picture at most, and no other files.")
    if pictures and not model.edits:
        raise MediaProblem("image_no_edit", "This model cannot change a picture.")
    if model.english and not message.isascii() and not can_translate:
        raise MediaProblem("image_english", "This model understands only English, and no chat model can translate for it.")
    return model


def in_english(
    ask: Callable[[AIRequest], Iterator[str]], message: str, turn: Turn, needed: bool, change: bool = False,
    earlier: str = "",
) -> str:
    """Let the chat model put the wish into English. Unless it is ``needed``, the user's own words will do too."""
    instructions = _TRANSLATE_CHANGE if change else _TRANSLATE
    asked, explained = message[:2000], message
    if not change and refers_back(message, earlier):
        instructions = _TRANSLATE_WITH_TEXT
        asked = f"Text:\n{earlier[:_EARLIER]}\n\nWish: {asked}"
        explained = f"{earlier[:_EARLIER]} {message}"
    if meanings := picture_words(explained):
        instructions += "\n\nWhat words of the user mean:\n" + "\n".join(
            f"{word} = {meaning}" for word, meaning in meanings.items()
        )
    aside = Turn()
    turn.on_stop(aside.stop)
    request = AIRequest(message=message, metadata={
        "base_prompt_applied": True, "system_context": instructions,
        "chat_messages": [{"role": "user", "content": asked}], "turn": aside,
    })
    try:
        said = "".join(ask(request)).strip()
    except TurnStopped:
        turn.check()
        raise
    except Exception as exc:
        turn.check()
        if needed:
            raise MediaProblem("image_english", "The chat model could not translate the description.") from exc
        logger.warning("The description of a picture was not translated.", exc_info=True)
        said = ""
    turn.check()
    return " ".join(said.split())[:1000] or message


def refers_back(message: str, earlier: str) -> bool:
    """Return whether the wish needs the answer before it, as in "draw a logo for the project"."""
    return bool(earlier.strip()) and bool(_BACK.search(fold(message)))


@cache
def _dictionary() -> dict[str, str]:
    return json.loads(files("app.resources").joinpath("picture_words.json").read_bytes())


def picture_words(message: str) -> dict[str, str]:
    """The meanings of words that small models get wrong: Gulf words, animals, and words with two readings.

    A model with 4 billion parts took a camel for "sentences" and a wolf for a boy.
    """
    known, words, found, at = _dictionary(), _WORD.findall(fold(message)), {}, 0
    while at < len(words):
        for length in (3, 2, 1):
            phrase = " ".join(words[at:at + length])
            meaning = next((known[form] for form in _forms(phrase) if form in known), None)
            if meaning:
                found[phrase] = meaning
                break
        at += length
    return found


def _forms(phrase: str) -> Iterator[str]:
    """The phrase, then without the small words that Arabic writes in front of it."""
    yield phrase
    for start in _STARTS:
        if phrase.startswith(start) and len(phrase) - len(start) > 1:
            yield phrase[len(start):]
            yield "ال" + phrase[len(start):]


def _plain(prompt: str) -> str:
    """Take out <lora:...>, with which the engine opens any file or network address that it names."""
    while (clean := _LORA.sub(" ", prompt)) != prompt:  # Taking one out can leave another behind.
        prompt = clean
    return prompt


def draw(models: MediaModels, model: MediaModel, prompt: str, shape: str, picture: str | None, target: Path, turn: Turn) -> None:
    """Write the picture to ``target`` as PNG."""
    with models.use(model) as (folder, engine), tempfile.TemporaryDirectory(prefix="darllm-image-") as work:
        place = Path(work)
        source, proportions = None, None
        if picture:
            source = place / "source.png"
            try:
                proportions = for_drawing(Path(picture), source, _LARGEST_SOURCE, turn)
            except ReaderStopped:
                raise
            except UnreadableFile as exc:
                raise MediaProblem("picture_too_large" if exc.code == "too_large" else "image_unreadable", str(exc)) from exc
        program = engine / ("sd-cli.exe" if os.name == "nt" else "sd-cli")
        made = place / "image.png"
        nothing = place / "no-loras"
        nothing.mkdir()
        for number, (backend, side) in enumerate(_ways(program, model)):
            if number:
                logger.warning("The picture failed on the graphics card. Trying the processor.")
            turn.report("draw", 0, 0)
            width, height = _size(shape, side, proportions)
            command = [
                program, *model.arguments, "-W", str(width), "-H", str(height), "-s", str(secrets.randbelow(2**31)),
                "--disable-image-metadata", *backend, *(["-r", source] if source else []), "-o", made,
                "--lora-model-dir", nothing, "-p", _plain(prompt),
            ]
            code, said = run(command, folder, turn, engine=engine, on_line=_progress(turn))
            if not code and made.is_file() and not _failed(made, turn):
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(made.read_bytes())
                return
            logger.error("stable-diffusion.cpp ended with %s:\n%s", code, said)
            made.unlink(missing_ok=True)
    raise MediaProblem("image_failed", "The engine could not make this picture.")


def _failed(made: Path, turn: Turn) -> bool:
    """Return whether the engine wrote a picture without anything in it."""
    try:
        return is_blank(made, turn)
    except ReaderStopped:
        # The picture is there after minutes of work, and only the look at it did not succeed.
        logger.warning("A new picture could not be looked at.", exc_info=True)
        return False


def _ways(program: Path, model: MediaModel) -> list[tuple[list[str], int]]:
    processor = (["--backend", "cpu"], min(model.side, _SLOW_SIDE))
    return [([], model.side), processor] if _has_card(program) else [processor]


def _has_card(program: Path) -> bool:
    """Ask the engine whether it sees any graphics card, of any maker."""
    try:
        listed = subprocess.run(
            [str(program), "--list-devices"], cwd=program.parent, capture_output=True, timeout=30,
            env=None if os.name == "nt" else {**os.environ, "LD_LIBRARY_PATH": str(program.parent)},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout.decode("utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        logger.warning("The image engine could not list the graphics cards.", exc_info=True)
        return False
    names = [line.split("\t")[0].strip() for line in listed.splitlines() if "\t" in line]
    return any(not name.upper().startswith("CPU") for name in names)


def _size(shape: str, side: int, source: tuple[int, int] | None) -> tuple[int, int]:
    if not source:
        across, down = SHAPES[shape]
        return round(side * across / 64) * 64, round(side * down / 64) * 64
    relation = min(2.0, max(0.5, source[0] / source[1]))
    # Models take multiples of 64. Of the sizes with about the same area, the one whose
    # proportions are nearest keeps the picture from being stretched.
    steps = range(64, side * 2 + 1, 64)
    sizes = [(w, h) for w in steps for h in steps if 0.8 <= w * h / side**2 <= 1.1]
    return min(sizes, key=lambda size: (
        round(abs(math.log(size[0] / size[1] / relation)), 3), abs(size[0] * size[1] - side**2)))


def _progress(turn: Turn) -> Callable[[str], None]:
    sampling = False

    def on_line(line: str) -> None:
        nonlocal sampling
        sampling = sampling or _SAMPLING in line  # Loading the files has a bar of its own.
        step = _STEP.search(line)
        if sampling and step:
            turn.report("draw", int(step[1]), int(step[2]))

    return on_line
