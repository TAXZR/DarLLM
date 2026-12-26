"""What the chat model is, so that it can say so. Without this it makes something up, or calls it a secret."""
from __future__ import annotations

from app.core.models import ModelInfo


def about(model: ModelInfo) -> str:
    known = model.metadata
    name = known.get("title") or model.name.removesuffix(" • Local")
    maker = f" from {known['maker']}" if known.get("maker") else ""
    return f"\n\nThe model behind you is {name}{maker}{_size(known)}. Tell the user when they ask."


def _size(known: dict) -> str:
    count = known.get("parameters")
    if isinstance(count, int) and count > 0:
        said = f"{count / 1e9:.1f} billion" if count >= 10**9 else f"{max(1, count // 10**6)} million"
    else:
        said = str(known.get("parameter_size") or "")  # What the file or Ollama says, such as "9.7B".
    return f", and it has about {said} parameters" if said else ""
