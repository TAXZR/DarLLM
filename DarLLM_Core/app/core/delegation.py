from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

from dataclasses import dataclass, field
from typing import Any

from app.core.capabilities.catalog import CapabilityCatalog, CapabilitySpec
from app.core.capabilities.schema import coerce_arguments, validate
from app.core.models import AIRequest, AIResponse, ModelInfo
from app.core.router import generate_fitted


@dataclass(frozen=True, slots=True)
class Capability:
    id: str
    description: str
    kind: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Delegation:
    capability: str
    specialist_model_id: str | None = None
    reason: str = ""


class DelegationHub:
    """Boundary between Main AI and the unified capability registry."""

    _NON_DELEGABLE_MODEL_CAPABILITIES = {"chat", "reasoning", "tools"}

    def __init__(self, model_manager, skill_executor, skill_search, skill_lister=None, prompt_manager=None, catalog=None) -> None:
        self.model_manager = model_manager
        self.prompt_manager = prompt_manager
        self._skill_executor = skill_executor
        self._skill_search = skill_search
        self._skill_lister = skill_lister
        self.catalog = catalog or CapabilityCatalog()

    def _remove_stale_specialists(self) -> None:
        """Drop specialist records whose backing models/capabilities vanished."""
        for spec in list(self.catalog.by_kind("specialist")):
            model_id = str(spec.metadata.get("model_id") or "")
            try:
                model = self.model_manager.get(model_id)
            except KeyError:
                model = None
            if model is None or not any(
                str(cap).strip().lower() in {str(x).strip().lower() for x in model.capabilities}
                for cap in spec.metadata.get("capabilities", [])
            ):
                self.catalog.remove(spec.id)

    def _remove_stale_skills(self, current_ids: set[str]) -> None:
        """Drop skill entries removed from SkillRegistry manifests."""
        for spec in list(self.catalog.by_kind("skill")):
            skill_id = str(spec.metadata.get("skill_id") or "")
            if skill_id not in current_ids:
                self.catalog.remove(spec.id)

    def _remove_stale_engines(self, current_ids: set[str]) -> None:
        """Drop runtime entries that are no longer registered."""
        for spec in list(self.catalog.by_kind("engine")):
            if spec.id not in current_ids:
                self.catalog.remove(spec.id)

    def _engine_executor(self, runtime_id: str, **kwargs: Any) -> dict[str, Any]:
        kwargs.pop("__capability_confirmed", None)
        runtime = self.model_manager.runtimes.get(runtime_id)
        if runtime is None:
            raise RuntimeError(f"Runtime '{runtime_id}' is not registered.")
        operation = str(kwargs.get("operation") or "health").strip().lower()
        if operation != "health":
            raise ValueError("Engine capabilities currently support only the 'health' operation.")
        try:
            healthy = bool(runtime.health())
        except Exception:
            logger.exception("The health of runtime %s could not be read.", runtime_id)
            healthy = False
        return {"runtime_id": runtime_id, "operation": operation, "healthy": healthy}

    def _refresh_engines(self) -> None:
        """Expose registered runtime backends as concrete engine capabilities."""
        current_ids: set[str] = set()
        for runtime in self.model_manager.runtime_registry.all():
            runtime_id = str(runtime.runtime_id).strip().lower()
            if not runtime_id:
                continue
            capability_ids = sorted({
                str(cap).strip().lower()
                for model in self.model_manager.installed()
                if str(model.runtime or "").strip().lower() == runtime_id
                for cap in model.capabilities
                if str(cap).strip()
            })
            spec_id = f"engine:{runtime_id}"
            current_ids.add(spec_id)
            self.catalog.replace(
                CapabilitySpec(
                    id=spec_id,
                    kind="engine",
                    name=f"{runtime_id} engine",
                    description=f"Runtime backend '{runtime_id}' for compatible installed models.",
                    input_schema={
                        "type": "object",
                        "properties": {"operation": {"type": "string", "enum": ["health"]}},
                    },
                    output_schema={"type": "object"},
                    metadata={
                        "runtime_id": runtime_id,
                        "supported_formats": sorted(getattr(runtime, "supported_formats", ())),
                        "capabilities": capability_ids,
                    },
                ),
                executor=lambda runtime_id=runtime_id, **kwargs: self._engine_executor(runtime_id, **kwargs),
            )
        self._remove_stale_engines(current_ids)

    def refresh_catalog(self) -> CapabilityCatalog:
        """Synchronize dynamic capabilities while preserving static app tools."""
        self._remove_stale_specialists()
        for model in self.model_manager.installed():
            if model.cloud:
                continue
            for raw in model.capabilities:
                cap = str(raw).strip().lower()
                if not cap or cap in self._NON_DELEGABLE_MODEL_CAPABILITIES:
                    continue
                spec = CapabilitySpec(
                    id=f"specialist:{cap}:{model.id}",
                    kind="specialist",
                    name=f"{cap} specialist",
                    description=f"Specialist implementation for capability '{cap}'.",
                    metadata={
                        "model_id": model.id,
                        "capabilities": [cap],
                        "runtime": model.runtime,
                        "provider": model.provider,
                    },
                )
                self.catalog.replace(spec)

        self._refresh_engines()
        skills = self.skill_catalog()
        self._remove_stale_skills({skill.id for skill in skills})
        for skill in skills:
            spec = CapabilitySpec(
                id=f"skill:{skill.id}",
                kind="skill",
                name=str(getattr(skill, "name", skill.id)),
                description=str(getattr(skill, "description", "")),
                input_schema=dict(getattr(skill, "input_schema", {}) or {}),
                output_schema=dict(getattr(skill, "output_schema", {}) or {}),
                permission=str(getattr(skill, "permission", "safe")),
                metadata={
                    "skill_id": skill.id,
                    "capabilities": [
                        str(cap) for cap in (getattr(skill, "capabilities", ()) or ())
                    ],
                },
            )
            def executor(skill_id=skill.id, /, **kwargs):
                confirmed = bool(kwargs.pop("__capability_confirmed", False))
                return self._skill_executor(
                    skill_id, arguments=kwargs, confirmed=confirmed
                )
            self.catalog.replace(spec, executor)
        return self.catalog

    def resolve(self, capability: str, *, kinds: set[str] | None = None) -> list[CapabilitySpec]:
        self.refresh_catalog()
        return self.catalog.resolve(capability, kinds=kinds)

    def capabilities(self) -> list[Capability]:
        self.refresh_catalog()
        grouped: dict[str, list[str]] = {}
        for spec in self.catalog.by_kind("specialist"):
            for capability in spec.metadata.get("capabilities", []):
                grouped.setdefault(str(capability).lower(), []).append(str(spec.metadata.get("model_id") or ""))
        return [
            Capability(capability, f"Specialist capability: {capability}", "specialist", {"model_ids": sorted({x for x in model_ids if x})})
            for capability, model_ids in sorted(grouped.items())
        ]

    def skill_catalog(self) -> list[Any]:
        if self._skill_lister is None:
            return []
        try:
            return list(self._skill_lister())
        except Exception:
            logger.exception("The skills could not be listed.")
            return []

    def specialist_models(self, capability: str) -> list[ModelInfo]:
        specs = self.resolve(capability, kinds={"specialist"})
        result: list[ModelInfo] = []
        seen: set[str] = set()
        for spec in specs:
            model_id = str(spec.metadata.get("model_id") or "")
            if not model_id or model_id in seen:
                continue
            try:
                result.append(self.model_manager.get(model_id))
                seen.add(model_id)
            except KeyError:
                continue
        return result

    def search_skills(self, query: str) -> list[Any]:
        return self._skill_search(query)

    def _skill_spec(self, skill_id: str) -> CapabilitySpec:
        spec = self.catalog.maybe_get(f"skill:{skill_id}")
        if spec is None:
            self.refresh_catalog()
            spec = self.catalog.get(f"skill:{skill_id}")
        return spec

    def prepare_skill_arguments(self, skill_id: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """Coerce model output against the registered skill schema without skill-specific rules."""
        return coerce_arguments(dict(arguments or {}), self._skill_spec(skill_id).input_schema)

    def validate_skill_arguments(self, skill_id: str, arguments: dict[str, Any] | None = None) -> None:
        """Validate normalized arguments without executing the capability."""
        validate(dict(arguments or {}), self._skill_spec(skill_id).input_schema)

    def execute_skill(
        self,
        skill_id: str,
        arguments: dict[str, Any] | None = None,
        confirmed: bool = False,
    ) -> Any:
        normalized = self.prepare_skill_arguments(skill_id, arguments)
        return self.catalog.execute(f"skill:{skill_id}", confirmed=confirmed, **normalized)

    def prepare_specialist_request(self, request: AIRequest, capability: str, model_id: str, task: str | None = None) -> AIRequest:
        metadata = dict(request.metadata)
        metadata.update({
            "delegated": True,
            "base_prompt_applied": True,
            "delegation_capability": capability,
            "delegation_model_id": model_id,
            "delegation_task": task or request.message,
            "system_context": self._specialist_system_context(capability),
            # Providers prefer these over the message; the conversation is not the task.
            "chat_messages": [{"role": "user", "content": task or request.message}],
            "context_window": self.model_manager.context_window(model_id),
        })
        return AIRequest(message=task or request.message, attachments=list(request.attachments), mode=model_id, metadata=metadata)

    def _specialist_system_context(self, capability: str) -> str:
        role = (
            "You are a specialist worker inside DarLLM.\n"
            "Perform only the assigned task and return a useful factual result.\n"
            "Do not role-play as the Main AI and do not delegate further.\n"
            f"Specialist capability: {capability}."
        )
        if self.prompt_manager is None:
            return role
        return self.prompt_manager.compose(role)

    def run_specialist(self, request: AIRequest, capability: str, model_id: str, task: str | None = None) -> AIResponse:
        model = self.model_manager.get(model_id)
        available = {str(x).strip().lower() for x in model.capabilities}
        wanted = str(capability).strip().lower()
        if wanted not in available:
            raise RuntimeError(f"Model '{model.name}' cannot serve capability '{capability}'.")
        prepared = self.prepare_specialist_request(request, wanted, model_id, task=task)
        return generate_fitted(self.model_manager.provider_for(model_id), prepared, model_id)

    @staticmethod
    def specialist_response(response: AIResponse) -> str:
        return str(response.text).strip()
