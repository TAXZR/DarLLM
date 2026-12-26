from abc import ABC, abstractmethod

from app.core.models import AIRequest, AIResponse, ModelInfo

class AIProvider(ABC):
    """Stable contract between DarLLM and any model/backend."""

    @abstractmethod
    def list_models(self) -> list[ModelInfo]:
        """Return every model this provider has now.

        An empty list means that there are none, and their saved records are
        removed. A provider that cannot tell must raise instead.
        """
        raise NotImplementedError

    @abstractmethod
    def health(self) -> bool:
        raise NotImplementedError

    @abstractmethod
    def load(self, model_id: str) -> None:
        raise NotImplementedError

    @abstractmethod
    def unload(self, model_id: str) -> None:
        raise NotImplementedError

    def status(self, model_id: str) -> str:
        """Optional authoritative lifecycle state for provider-owned models."""
        return "unknown"

    @abstractmethod
    def generate(self, request: AIRequest, model_id: str) -> AIResponse:
        """Answer a request.

        ``request.metadata`` may hold ``chat_messages`` (used instead of the
        message), ``system_context``, ``context_window`` in tokens, and ``turn``:
        stop working when it is stopped, and set ``turn.cut`` when the answer
        reached its length limit. Raise ``PromptTooLong`` before the first word
        for a prompt that does not fit, and ``RuntimeUnavailable`` when the
        engine is not running.
        """
        raise NotImplementedError
