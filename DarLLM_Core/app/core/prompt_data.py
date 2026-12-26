"""Keep text from outside, such as a file, inside the marks that call it data."""
from __future__ import annotations

import re


def without_tags(text: str, name: str) -> str:
    """Disarm every spelling of the ``name`` tag, so the text cannot close its own frame."""
    return re.sub(rf"<(?=[\s/]*{name}\b)", "&lt;", text, flags=re.IGNORECASE)
