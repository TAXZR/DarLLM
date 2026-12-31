"""Lets the user's phone use the chat model of this computer.

The phone keeps its conversations, its memory and its instructions, and sends what the
model should read. Nothing of that is stored here, and nothing of this computer goes
back but the answer: no conversations, files, tools or memory. The window decides which
phone may ask (DarLLM_App/src-tauri/src/lending).
"""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from app.core.about_model import about
from app.core.config import get_config
from app.core.errors import CloudModel, ModelBusy
from app.core.models import AIRequest, ModelInfo
from app.core.turn import Turn, TurnStopped

MAX_MESSAGES = 2000
MAX_CHARS = 1_000_000
# How the phone may steer an answer: the settings of repeats.json, and a short answer for a web search.
SAMPLING = {
    "temperature": (0.0, 2.0),
    "max_tokens": (1, 4096),
    "dry_multiplier": (0.0, 2.0),
    "dry_base": (1.0, 4.0),
    "dry_allowed_length": (1, 100),
    "dry_penalty_last_n": (0, 32768),
}


def checked_messages(raw: Any) -> tuple[str, list[dict[str, str]]]:
    """Return the instructions and the conversation, which ends with a question."""
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_MESSAGES:
        raise ValueError("messages must be a bounded list.")
    messages = []
    for item in raw:
        role, content = (item.get("role"), item.get("content")) if isinstance(item, dict) else (None, None)
        if role not in {"system", "user", "assistant"} or not isinstance(content, str) or not content.strip():
            raise ValueError("Each message needs a known role and a text.")
        messages.append({"role": role, "content": content})
    if sum(len(item["content"]) for item in messages) > MAX_CHARS:
        raise ValueError("The messages are too long.")
    system = messages.pop(0)["content"] if messages[0]["role"] == "system" else ""
    if not messages or messages[-1]["role"] != "user" or any(item["role"] == "system" for item in messages):
        raise ValueError("The messages must end with a question, with the instructions only at the start.")
    return system, messages


def checked_sampling(raw: Any) -> dict[str, Any]:
    """Return only settings that are known, within their limits."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("sampling must be an object.")
    sampling: dict[str, Any] = {}
    for name, value in raw.items():
        if name == "dry_sequence_breakers":
            if not isinstance(value, list) or len(value) > 8 or any(not isinstance(v, str) or len(v) > 40 for v in value):
                raise ValueError("dry_sequence_breakers must be a few short texts.")
        elif name not in SAMPLING:
            raise ValueError("An unknown sampling setting.")
        else:
            low, high = SAMPLING[name]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
                raise ValueError(f"{name} is out of its limits.")
            if isinstance(low, int) and not isinstance(value, int):
                raise ValueError(f"{name} must be a whole number.")
        sampling[name] = value
    return sampling


class Lending:
    def __init__(self, app) -> None:
        self.app = app

    def _model(self) -> ModelInfo:
        model = self.app.model(self.app.ensure_chat_model())
        if model.cloud:
            # The phone was told that its words stay at home.
            raise CloudModel("The chosen model runs on the servers of another company.")
        return model

    def status(self) -> dict[str, Any]:
        """Say which model would answer, and how many tokens the phone may send it."""
        model = self._model()
        window = self.app.model_manager.context_window(model.id)
        return {"model": model.name.removesuffix(" • Local"), "room": get_config().prompt_tokens(window)}

    def stream(self, messages: Any, sampling: Any, turn: Turn) -> Iterator[str]:
        """Check the request now, and answer while the result is read."""
        system, chat = checked_messages(messages)
        sampling = checked_sampling(sampling)
        model = self._model()
        if self.app.router.gate.drawing:
            raise ModelBusy("The computer is making a picture.")
        request = AIRequest(
            message=chat[-1]["content"],
            metadata={
                "chat_messages": chat,
                "system_context": system + about(model) if system else "",
                "sampling": sampling,
                "turn": turn,
                "base_prompt_applied": True,  # The phone has its own.
            },
        )
        return self._answer(request, model.id, turn)

    def _answer(self, request: AIRequest, model_id: str, turn: Turn) -> Iterator[str]:
        if self.app.model_manager.status(model_id) != "running":
            turn.report("load", 0)
        try:
            yield from self.app.router.run_stream(request, model_id)
        except TurnStopped:
            pass  # The phone hung up.
