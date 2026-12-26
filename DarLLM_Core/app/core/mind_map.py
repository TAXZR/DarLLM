"""Mind maps. The chat model writes the parts as a list, and the screen draws them.

A model that draws pictures cannot do this: it sees no conversation, and its letters are only shapes.
"""
from __future__ import annotations

import re

from app.core.passages import fold

_FENCE = "```mindmap"
_WANTED = re.compile(
    r"\b(?:ال)?(?:خريطه|خرايط|خارطه|مخطط|مخططات)\s+(?:ال)?(?:ذهني|ذهنيه|مفاهيم|شجري|هيكلي)\b"
    r"|\bmind[\s-]?maps?\b|\bconcept maps?\b|\btree diagrams?\b"
)

INSTRUCTIONS = f"""

The user wants a mind map. DarLLM draws it from your text, so never say that you cannot draw. Write one short sentence, then the map in exactly this form, and nothing after it:

{_FENCE}
# Subject in a few words
- First part
  - Detail
  - Detail
- Second part
  - Detail
  - Detail
```

Take the content from this conversation and from the user's files, and invent none. Use 3 to 7 parts with 2 to 6 details each, and at most 7 words in a line. Write in the user's language, but keep names from code as they are."""
CHANGE = f"""

Your last answer had a mind map in a block that starts with {_FENCE}. DarLLM drew it. If the user wants it changed, write the whole map again in the same form, with the change."""


def wanted(message: str) -> bool:
    """Return whether the user asks for a mind map."""
    return bool(_WANTED.search(fold(message)))


def instructions(message: str, last_answer: str) -> str:
    """Return what the model must know about mind maps for this message, or an empty text."""
    if wanted(message):
        return INSTRUCTIONS
    return CHANGE if _FENCE in last_answer else ""
