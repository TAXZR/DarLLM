"""What the model should know about its own name, given only when a message asks about it.

In every conversation, the meaning slips into answers about other things.
"""
from __future__ import annotations

import re

from app.core.passages import fold

_ASKED = re.compile(
    r"\b(?:و|ب)?اسمك\b|\bتسميتك\b|\b(?:ليش|لماذا|مين|من) سموك\b|\b(?:من|مين|منو) (?:انت|تكون)\b"
    r"|\b(?:معني|معناه|معناها|يعني|تعني|ليش|لماذا|اسم)\b.*\bdar ?llm\b|\bdar ?llm\b.*\b(?:معناه|معناها|يعني|تعني)\b"
    r"|\byour name\b|\bwho are you\b|\bdar ?llm\b.*\b(?:means?|stands? for)\b"
    r"|\b(?:mean|meaning|name|called)\b.*\bdar ?llm\b"
)

INSTRUCTIONS = (
    "\n\nThe user asks about your name. It is DarLLM. In Arabic, say: اسمي DarLLM. "
    "\"Dar\" is Arabic for home (بيت), "
    "because you run on the user's own device, and LLM stands for large language model."
)


def instructions(message: str) -> str:
    """Return what the model must know about its name for this message, or an empty text."""
    return INSTRUCTIONS if _ASKED.search(fold(message)) else ""
