"""Estimate how much of a model's context a text takes, without its tokenizer.

Characters alone mislead: Arabic prose measured 3.7 characters for each token,
while a table of sensor readings measured one. Every model counts differently,
so when a runtime still refuses a prompt, ``shorten`` makes it smaller.
"""
from __future__ import annotations

import re

_PIECES = re.compile(
    r"(?P<symbol>[\U00010000-\U0010ffff]+)"  # Emoji.
    r"|(?P<arabic_digit>[\u0660-\u0669\u06f0-\u06f9]+)"
    r"|(?P<dense>[^\s\u0600-\u06ff\U00010000-\U0010ffff]{25,})"  # Links, keys and encoded data.
    r"|(?P<capitals>[A-Z]{2,})"
    r"|(?P<latin>[A-Za-z]+)"
    r"|(?P<arabic>[\u0620-\u064a]+)"
    r"|(?P<space> +(?!\d))"
)
_COST = {"symbol": 3.0, "arabic_digit": 2.0, "dense": 1.0, "capitals": 0.8, "latin": 0.4, "arabic": 0.5, "space": 0.1}
CUT = "\n… [the middle of this text did not fit] …\n"


class PromptTooLong(RuntimeError):
    """A runtime refused a prompt because it does not fit the model."""


def _cut_point(text: str, limit: float) -> tuple[int, float]:
    """Return how many characters fit in ``limit`` tokens, and what they cost."""
    used, position = 0.0, 0
    for match in _PIECES.finditer(text):
        plain = match.start() - position  # Digits, signs, line ends, other scripts: one each.
        if used + plain > limit:
            return position + int(limit - used), limit
        used += plain
        cost = _COST[match.lastgroup]
        if used + cost * len(match[0]) > limit:
            return match.start() + int((limit - used) / cost), limit
        used += cost * len(match[0])
        position = match.end()
    if used + len(text) - position > limit:
        return position + int(limit - used), limit
    return len(text), used + len(text) - position


def estimate_tokens(text: str) -> int:
    return int(_cut_point(text, float("inf"))[1]) + 1


def fit_start(text: str, tokens: int) -> str:
    """Return the longest beginning that fits."""
    return text[: _cut_point(text, max(0, tokens))[0]]


def fit_ends(text: str, tokens: int) -> str:
    """Shorten from the middle, because a question often comes last."""
    if estimate_tokens(text) <= tokens:
        return text
    half = max(0, tokens - estimate_tokens(CUT)) // 2
    while True:
        result = fit_start(text, half) + CUT + fit_start(text[::-1], half)[::-1]
        # Backwards, some text looks cheaper than it is, so measure what came out.
        if not half or estimate_tokens(result) <= tokens:
            return result
        half = half * 9 // 10


def shorten(messages: list[dict[str, str]], tokens: int) -> list[dict[str, str]]:
    """Return a copy that fits, taking first from the longest messages."""
    messages = [dict(item) for item in messages]
    while True:
        sizes = [estimate_tokens(item["content"]) for item in messages]
        extra = sum(sizes) - tokens
        if extra <= 0:
            return messages
        longest = sizes.index(max(sizes))
        if sizes[longest] > 200:
            kept = max(sizes[longest] // 2, sizes[longest] - extra - 5)
            messages[longest]["content"] = fit_ends(messages[longest]["content"], kept)
        elif len(messages) > 1:
            messages.pop(0)
        else:
            return messages
