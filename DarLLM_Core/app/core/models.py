from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class ModelInfo:
    id: str
    name: str
    provider: str
    kind: str
    status: str = "unloaded"
    capabilities: list[str] = field(default_factory=list)
    vram_gb: float | None = None
    ram_gb: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    runtime: str | None = None
    source: str | None = None
    location: str | None = None
    version: str | None = None

    @property
    def cloud(self) -> bool:
        """Whether what it reads leaves the device. Only the user chooses such a model."""
        return bool(self.metadata.get("cloud"))


@dataclass(slots=True)
class AIRequest:
    message: str
    attachments: list[str] = field(default_factory=list)
    mode: str = "auto"
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def is_delegated(self) -> bool:
        return bool(self.metadata.get("delegated"))

    def turns(self) -> list[dict[str, str]]:
        """Return the system context, then the conversation or else only the message, as the engines take them."""
        history = self.metadata.get("chat_messages")
        if isinstance(history, list) and history:
            turns = [
                {"role": str(item.get("role", "user")), "content": str(item.get("content", ""))}
                for item in history if isinstance(item, dict) and item.get("content")
            ]
        else:
            turns = [{"role": "user", "content": self.message}]
        system_context = str(self.metadata.get("system_context") or "").strip()
        if system_context:
            turns.insert(0, {"role": "system", "content": system_context})
        return turns


@dataclass(slots=True)
class ExecutionResult:
    status: str
    text: str = ""
    data: Any = None
    capability_id: str | None = None
    error_type: str | None = None
    retryable: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "text": self.text,
            "data": self.data,
            "capability_id": self.capability_id,
            "error_type": self.error_type,
            "retryable": self.retryable,
            "metadata": self.metadata,
        }


@dataclass(slots=True)
class AIResponse:
    text: str
    model_id: str
    provider: str
    metadata: dict[str, Any] = field(default_factory=dict)
