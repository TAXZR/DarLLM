from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from app.core.capabilities.schema import validate


@dataclass(frozen=True, slots=True)
class CapabilitySpec:
    id: str
    kind: str
    name: str
    description: str
    input_schema: dict[str, Any] = field(default_factory=dict)
    output_schema: dict[str, Any] = field(default_factory=dict)
    permission: str = "safe"
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_prompt_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
            "output_schema": self.output_schema,
            "permission": self.permission,
            "metadata": self.metadata,
        }


class CapabilityCatalog:
    """Single registry for skills, tools, engines, and specialist models."""

    VALID_KINDS = {"skill", "tool", "engine", "specialist"}

    def __init__(self) -> None:
        self._items: dict[str, CapabilitySpec] = {}
        self._executors: dict[str, Callable[..., Any]] = {}

    @staticmethod
    def _key(value: str) -> str:
        return str(value).strip().lower()

    def register(self, spec: CapabilitySpec,
                 executor: Callable[..., Any] | None = None) -> None:
        key = self._key(spec.id)
        self._validate_spec(spec)
        if key in self._items:
            raise ValueError(f"Capability already registered: {spec.id}")
        self._items[key] = spec
        if executor is not None:
            self._executors[key] = executor
    def replace(self, spec: CapabilitySpec,
                executor: Callable[..., Any] | None = None) -> None:
        self._validate_spec(spec)
        key = self._key(spec.id)
        self._items[key] = spec
        if executor is None:
            self._executors.pop(key, None)
        else:
            self._executors[key] = executor

    def _validate_spec(self, spec: CapabilitySpec) -> None:
        if self._key(spec.kind) not in self.VALID_KINDS:
            raise ValueError(f"Invalid capability kind: {spec.kind}")
        if spec.permission not in {"safe", "confirm", "blocked"}:
            raise ValueError(f"Invalid permission: {spec.permission}")

    def get(self, capability_id: str) -> CapabilitySpec:
        try:
            return self._items[self._key(capability_id)]
        except KeyError as exc:
            raise KeyError(
                f"Capability '{capability_id}' is not registered."
            ) from exc

    def maybe_get(self, capability_id: str) -> CapabilitySpec | None:
        return self._items.get(self._key(capability_id))

    def remove(self, capability_id: str) -> CapabilitySpec | None:
        key = self._key(capability_id)
        spec = self._items.pop(key, None)
        self._executors.pop(key, None)
        return spec

    def all(self) -> list[CapabilitySpec]:
        # A copy, because another request may register something meanwhile.
        return sorted(list(self._items.values()), key=lambda item: (item.kind, item.id))

    def by_kind(self, kind: str) -> list[CapabilitySpec]:
        wanted = self._key(kind)
        return [item for item in self.all() if self._key(item.kind) == wanted]

    def find(self, capability: str) -> list[CapabilitySpec]:
        wanted = self._key(capability)
        return [
            item for item in self.all()
            if wanted == self._key(item.id)
            or wanted in {self._key(x) for x in item.metadata.get("capabilities", [])}
            or any(
                part == wanted
                for part in self._key(item.id).split(":")
                if part
            )
        ]
    def resolve(self, capability: str, *, kinds: set[str] | None = None) -> list[CapabilitySpec]:
        """Resolve implementations for a capability without selecting an implementation."""
        matches = self.find(capability)
        if kinds is None:
            return matches
        wanted = {self._key(kind) for kind in kinds}
        return [item for item in matches if self._key(item.kind) in wanted]

    def executor_for(self, capability_id: str) -> Callable[..., Any]:
        """Return an explicitly registered executor; never performs routing."""
        executor = self._executors.get(self._key(capability_id))
        if executor is None:
            raise RuntimeError(f"Capability '{capability_id}' has no executor.")
        return executor

    def execute(self, capability_id: str, *,
                confirmed: bool = False, **arguments: Any) -> Any:
        spec = self.get(capability_id)
        if spec.permission == "blocked":
            raise PermissionError(f"Capability '{spec.id}' is blocked.")
        if spec.permission == "confirm" and not confirmed:
            raise PermissionError(
                f"Capability '{spec.id}' requires user confirmation."
            )
        validate(arguments, spec.input_schema)
        executor = self.executor_for(capability_id)
        return executor(__capability_confirmed=confirmed, **arguments)

    def prompt_catalog(self) -> list[dict[str, Any]]:
        return [item.to_prompt_dict() for item in self.all()]

