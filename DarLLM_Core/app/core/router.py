from __future__ import annotations

from typing import Iterator

from app.core.models import AIRequest, AIResponse
from app.core.model_gate import ModelGate
from app.core.model_manager import ModelManager
from app.core.prompt_manager import PromptManager
from app.core.token_budget import PromptTooLong, estimate_tokens, shorten
from app.core.turn import turn_of


def generate_fitted(provider, request: AIRequest, model_id: str) -> AIResponse:
    """Generate an answer, and send a shorter prompt when the runtime refuses its length."""
    for _ in range(AIRouter.MAX_SHORTER_ATTEMPTS):
        try:
            return provider.generate(request, model_id)
        except PromptTooLong:
            request = AIRouter._shorter(request)
    return provider.generate(request, model_id)


class AIRouter:
    """Thin execution adapter kept behind the Main AI brain."""

    MAX_SHORTER_ATTEMPTS = 4

    def __init__(
        self,
        model_manager: ModelManager,
        prompt_manager: PromptManager | None = None,
    ) -> None:
        self.model_manager = model_manager
        self.prompt_manager = prompt_manager
        self.gate = ModelGate()

    def run(self, request: AIRequest, model_id: str) -> AIResponse:
        with self.gate.use(turn_of(request.metadata)):
            return self._run(self._ensure_base_prompt(request), model_id)

    def run_stream(
        self,
        request: AIRequest,
        model_id: str,
    ) -> Iterator[str]:
        with self.gate.use(turn_of(request.metadata)):
            yield from self._stream(self._ensure_base_prompt(request), model_id)

    def _stream(self, request: AIRequest, model_id: str) -> Iterator[str]:
        turn = turn_of(request.metadata)
        model = self.model_manager.get(model_id)
        if model.status not in {"running", "idle", "loaded"}:
            self.model_manager.load(model_id)

        provider = self.model_manager.provider_for(model_id)
        for attempt in range(self.MAX_SHORTER_ATTEMPTS + 1):
            started = False
            try:
                if hasattr(provider, "generate_stream"):
                    for chunk in provider.generate_stream(request, model_id):
                        if turn is not None:
                            turn.check()
                        started = True
                        yield chunk
                else:
                    yield provider.generate(request, model_id).text
                return
            except PromptTooLong:
                # Starting over would repeat the words that were already shown.
                if started or attempt == self.MAX_SHORTER_ATTEMPTS:
                    raise
                request = self._shorter(request)

    @staticmethod
    def _shorter(request: AIRequest) -> AIRequest:
        metadata = dict(request.metadata)
        messages = metadata.get("chat_messages") or [{"role": "user", "content": request.message}]
        context = estimate_tokens(str(metadata.get("system_context") or ""))
        total = context + sum(estimate_tokens(str(item.get("content") or "")) for item in messages)
        metadata["chat_messages"] = shorten(messages, max(500, total * 7 // 10 - context))
        return AIRequest(
            message=request.message,
            attachments=list(request.attachments),
            mode=request.mode,
            metadata=metadata,
        )

    def _ensure_base_prompt(self, request: AIRequest) -> AIRequest:
        if self.prompt_manager is None or request.metadata.get("base_prompt_applied"):
            return request
        metadata = dict(request.metadata)
        metadata["base_prompt_applied"] = True
        metadata["system_context"] = (
            self.prompt_manager.compose()
            + "\n\n"
            + str(metadata.get("system_context") or "")
        )
        return AIRequest(
            message=request.message,
            attachments=list(request.attachments),
            mode=request.mode,
            metadata=metadata,
        )

    def _run(self, request: AIRequest, model_id: str) -> AIResponse:
        model = self.model_manager.get(model_id)
        if model.status not in {"running", "idle", "loaded"}:
            self.model_manager.load(model_id)
        return generate_fitted(self.model_manager.provider_for(model_id), request, model_id)
