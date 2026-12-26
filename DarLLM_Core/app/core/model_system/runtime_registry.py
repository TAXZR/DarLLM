from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

from app.core.models import ModelInfo
from app.core.model_system.runtime import ModelRuntime


class RuntimeRegistry:
    """Selects a compatible runtime without exposing runtime details to callers."""

    def __init__(self) -> None:
        self._runtimes: dict[str, ModelRuntime] = {}

    def register(self, runtime: ModelRuntime) -> None:
        runtime_id = str(runtime.runtime_id).strip().lower()
        if not runtime_id:
            raise ValueError("Runtime ID cannot be empty.")
        self._runtimes[runtime_id] = runtime

    def get(self, runtime_id: str) -> ModelRuntime | None:
        return self._runtimes.get(str(runtime_id).strip().lower())

    def select(self, model: ModelInfo) -> ModelRuntime | None:
        declared = self.get(model.runtime or "")
        if declared is not None and self._handles(declared, model):
            return declared
        return next((runtime for runtime in self._runtimes.values() if self._handles(runtime, model)), None)

    @staticmethod
    def _handles(runtime: ModelRuntime, model: ModelInfo) -> bool:
        try:
            return runtime.can_handle(model)
        except Exception:
            logger.exception("Runtime %s could not say whether it runs %s.", runtime.runtime_id, model.id)
            return False

    def all(self) -> list[ModelRuntime]:
        return list(self._runtimes.values())
