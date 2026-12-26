from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.config import get_config
from app.core.file_types import IMAGE_EXTENSIONS


DEFAULT_LOCAL_RUNTIME_URL = get_config().local_runtime_url
DEFAULT_CONTEXT_CHARS = get_config().context_max_chars


@dataclass(frozen=True, slots=True)
class ModelPolicy:
    """Capability-first policy; model names are optional metadata only."""
    required_capabilities: tuple[str, ...]

    @staticmethod
    def for_request(attachments: list[str]) -> "ModelPolicy":
        video_extensions = {".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v"}
        vision = any(Path(str(path)).suffix.lower() in IMAGE_EXTENSIONS for path in attachments)
        video = any(Path(str(path)).suffix.lower() in video_extensions for path in attachments)
        if video:
            return ModelPolicy(("chat", "video"))
        if vision:
            return ModelPolicy(("chat", "vision"))
        return ModelPolicy(("chat",))


def model_can_fulfill(model: Any, policy: ModelPolicy) -> bool:
    available = {str(x).strip().lower() for x in getattr(model, "capabilities", [])}
    return set(policy.required_capabilities).issubset(available)
