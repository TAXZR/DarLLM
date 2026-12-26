from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from app.core.turn import Turn


class ModelTransport(ABC):
    """Backend-neutral model service boundary used by runtimes."""

    @property
    @abstractmethod
    def base_url(self) -> str:
        """Optional human-readable endpoint for diagnostics."""
        raise NotImplementedError

    @abstractmethod
    def health(self) -> bool:
        raise NotImplementedError

    @abstractmethod
    def request(
        self,
        path: str,
        payload: dict[str, Any] | None = None,
        timeout: float = 8.0,
    ) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def stream_request(
        self,
        path: str,
        payload: dict[str, Any],
        timeout: float = 300.0,
    ) -> Iterator[bytes]:
        raise NotImplementedError

    @abstractmethod
    def generate_chat_stream(
        self,
        payload: dict[str, Any],
        timeout: float = 300.0,
        turn: Turn | None = None,
    ) -> Iterator[bytes]:
        """Yield the reply line by line, and end early when ``turn`` is stopped."""
        raise NotImplementedError

    def validate_chat(
        self,
        model_name: str,
        prompt: str,
        timeout: float = 180.0,
    ) -> dict[str, Any]:
        """Optional probe used during package validation."""
        return self.request(
            "/chat",
            {"model": model_name, "prompt": prompt},
            timeout=timeout,
        )

    @abstractmethod
    def delete_model(self, model_name: str, timeout: float = 60.0) -> None:
        raise NotImplementedError

    @abstractmethod
    def create_model_from_blob(
        self,
        model_name: str,
        filename: str,
        digest: str,
        timeout: float = 900.0,
    ) -> Iterator[bytes]:
        raise NotImplementedError

    @abstractmethod
    def list_model_names(self, timeout: float = 8.0) -> set[str]:
        raise NotImplementedError

    @abstractmethod
    def list_running_model_names(self, timeout: float = 8.0) -> set[str]:
        raise NotImplementedError

    @abstractmethod
    def load_model(self, model_name: str, timeout: float = 120.0) -> None:
        raise NotImplementedError

    @abstractmethod
    def unload_model(self, model_name: str, timeout: float = 30.0) -> None:
        raise NotImplementedError

    @abstractmethod
    def blob_exists(self, digest: str, timeout: float = 30.0) -> bool:
        raise NotImplementedError

    @abstractmethod
    def upload_blob(self, digest: str, source_path: Path | str, timeout: float = 900.0) -> int:
        raise NotImplementedError
