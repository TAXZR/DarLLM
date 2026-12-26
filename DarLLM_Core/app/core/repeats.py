"""What the model is told when a question comes again, or when the user wants more than the last answer.

A small model sees its own answer above and copies it word for word. An instruction at the start of the
conversation does not stop that, so a note goes beside the question, and the engine refuses long copies.
Both come only when needed: as a standing rule they would slip into answers about other things.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import cache
from importlib.resources import files
from typing import Any

from app.core.passages import fold

_WORD = re.compile(r"[^\W_]+")


@dataclass(frozen=True, slots=True)
class Hint:
    kind: str = ""  # question, still (a question for the third time), new, order, more or fresh. Empty when the message is an ordinary one.
    note: str = ""
    # For the engine. Ollama knows only the temperature.
    sampling: dict[str, Any] = field(default_factory=dict)


def hint(message: str, earlier: list[dict[str, Any]]) -> Hint:
    """Say what the model should know about this message. ``earlier`` is the conversation before it."""
    kind = _kind(message, earlier)
    if not kind:
        return Hint()
    rules = _rules()
    # An improved text or program may well keep most of the old one.
    sampling = {} if kind == "order" else dict(rules["no_copying"])
    if kind == "new":
        sampling["temperature"] = rules["temperature_new"]
    return Hint(kind, "\n\n" + rules["notes"][kind], sampling)


def _kind(message: str, earlier: list[dict[str, Any]]) -> str:
    rules, words = _rules(), _words(message)
    if not words or _listed("plain").issuperset(words):
        return ""
    answered = _answered(earlier, len(earlier) - 2)
    # "Do not repeat it, describe". Every word must be of that sort: "do not repeat the test" is about something else.
    known = frozenset().union(*map(_listed, ("plain", "tell", "more", "not", "again", "said")))
    if answered and known.issuperset(words) and all(not _listed(name).isdisjoint(words) for name in ("not", "again")):
        return "fresh"
    questions = [at for at, item in enumerate(earlier) if item["role"] == "user"][-rules["reach"]:]
    times = sum(_words(earlier[at]["content"]) == words and _answered(earlier, at) for at in questions)
    if times:
        question = "question" if times == 1 else "still"
        if words[0] in _listed("question"):
            return question
        if not _listed("new").isdisjoint(words):
            return "new"
        asks = "?" in message or "؟" in message or not _listed("question").isdisjoint(words)
        return question if asks else "order"
    wants_more = (
        len(words) <= rules["longest"]
        and not _listed("tell").isdisjoint(words)
        and not _listed("more").isdisjoint(words)
    )
    return "more" if wants_more and answered else ""


def _answered(earlier: list[dict[str, Any]], at: int) -> bool:
    """Return whether the message at this place got a whole answer. After one that was cut, the question is still open."""
    answer = earlier[at + 1] if 0 <= at < len(earlier) - 1 else {}
    return answer.get("role") == "assistant" and not answer.get("cut")


def _words(text: str) -> list[str]:
    return _WORD.findall(fold(text))


@cache
def _rules() -> dict[str, Any]:
    return json.loads(files("app.resources").joinpath("repeats.json").read_bytes())


@cache
def _listed(name: str) -> frozenset[str]:
    return frozenset(_words(_rules()["words"][name]))
