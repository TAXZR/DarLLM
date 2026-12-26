from __future__ import annotations


def run(context: dict, arguments: dict) -> dict:
    text = str(
        arguments.get("text")
        or arguments.get("input")
        or ""
    )

    return {
        "characters": len(text),
        "words": len(text.split()),
        "lines": len(text.splitlines()) if text else 0,
        "non_whitespace_characters": sum(
            1 for char in text if not char.isspace()
        ),
    }
