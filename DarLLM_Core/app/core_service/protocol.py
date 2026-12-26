from __future__ import annotations

from dataclasses import asdict, is_dataclass
from typing import Any


def public_dict(value: Any) -> Any:
    if is_dataclass(value):
        return public_dict(asdict(value))
    if isinstance(value, list):
        return [public_dict(item) for item in value]
    if isinstance(value, tuple):
        return [public_dict(item) for item in value]
    if isinstance(value, dict):
        return {str(k): public_dict(v) for k, v in value.items()}
    return value
