from __future__ import annotations

from abc import abstractmethod
from collections.abc import Iterator

from app.core.models import AIRequest, ModelInfo
from app.providers.base import AIProvider


class ModelRuntime(AIProvider):
    """Backend contract for running models independently of model format."""

    runtime_id: str = "unknown"
    supported_formats: frozenset[str] = frozenset()

    @abstractmethod
    def can_handle(self, model: ModelInfo) -> bool:
        raise NotImplementedError

    def cleanup_runtime_memory(self) -> None:
        """Release optional backend-owned memory before another model is loaded."""
        return None

    def generate_stream(
        self,
        request: AIRequest,
        model_id: str,
    ) -> Iterator[str]:
        response = self.generate(request, model_id)
        yield response.text

    def supports_format(self, model_format: str) -> bool:
        return str(model_format).strip().lower() in self.supported_formats
