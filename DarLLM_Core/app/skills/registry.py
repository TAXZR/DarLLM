from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import importlib
import json
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from app.core.capabilities.schema import validate
from app.skills.user_manifest import manifest_directory, manifest_names, read_manifest
from app.core.sandbox import SandboxPolicy, SandboxRunner, SandboxUnavailableError


class SkillError(RuntimeError):
    pass


class SkillPermissionRequired(SkillError):
    pass


@dataclass(frozen=True)
class SkillDefinition:
    id: str
    name: str
    description: str
    category: str
    module: str
    function: str
    permission: str = "safe"
    enabled: bool = True
    input_schema: dict[str, Any] = field(default_factory=dict)
    output_schema: dict[str, Any] = field(default_factory=dict)
    # Generic capability names this skill fulfils (e.g. "math"), so UI Quick
    # Tools and the capability catalog can find it without knowing its id.
    capabilities: tuple[str, ...] = ()


class SkillRegistry:
    """Dynamic, lazy-loading skill registry.

    Skill metadata is discovered from JSON manifests.
    Skill Python modules are imported only when executed.
    """

    def __init__(self, base_dir: Path | None = None, *, data_dir: Path | None = None) -> None:
        self.base_dir = Path(base_dir or Path.cwd()).resolve()
        self.data_dir = Path(data_dir or self.base_dir).resolve()

        self.user_manifest_dir = self.data_dir / "data" / "skills"
        self.manifest_dirs = [
            Path(__file__).resolve().parent / "manifests",
            self.user_manifest_dir,
        ]

        self.skills: dict[str, SkillDefinition] = {}
        self._loaded_modules: dict[str, Any] = {}
        audit_path = self.data_dir / "data" / "audit" / "skill_execution.jsonl"
        self._sandbox = SandboxRunner(audit_path=audit_path)

        self.discover()

    def discover(self) -> list[SkillDefinition]:
        discovered = {}
        packaged = Path(__file__).resolve().parent / "manifests"

        for directory in self.manifest_dirs:
            builtin = directory == packaged and directory != self.user_manifest_dir
            for text in self._manifest_texts(directory, builtin):
                try:
                    raw = json.loads(text)

                    definition = self._definition_from_manifest(raw)
                    if not builtin and "source" in raw:
                        source = raw["source"]
                        parts = definition.module.split(".")
                        if (len(parts) != 4 or parts[:3] != ["app", "skills", "user"]
                                or not parts[3].isidentifier() or not definition.function.isidentifier()
                                or not isinstance(source, str) or not source.strip()
                                or len(source.encode("utf-8")) > 128 * 1024):
                            continue
                    if not builtin and definition.permission == "safe":
                        definition = replace(definition, permission="confirm")

                    if definition.enabled:
                        previous = discovered.get(definition.id)
                        if builtin or previous is None or (not previous[1] and not previous[2] and raw.get("source")):
                            discovered[definition.id] = (definition, builtin, raw.get("source", ""))

                except Exception:
                    logger.exception("A skill could not be read, so it was left out.")
                    # A broken optional skill must not stop DarLLM.
                    continue

        self._registrations = discovered
        self.skills = {key: entry[0] for key, entry in discovered.items()}
        return list(self.skills.values())

    def _manifest_texts(self, directory, builtin):
        if builtin:
            for path in sorted(directory.glob("*.json")):
                try:
                    yield path.read_text(encoding="utf-8-sig")
                except (OSError, UnicodeError):
                    logger.warning("Unreadable packaged skill manifest")
        elif directory == self.user_manifest_dir:
            try:
                with manifest_directory(self.data_dir) as pinned:
                    for name in manifest_names(pinned):
                        try:
                            yield read_manifest(pinned, name)
                        except (OSError, ValueError):
                            logger.warning("Rejected user skill manifest")
            except FileNotFoundError:
                return
            except (OSError, ValueError):
                logger.warning("User skill directory is unavailable or exceeds its limits")

    def _definition_from_manifest(
        self,
        raw: dict[str, Any],
    ) -> SkillDefinition:
        required = [
            "id",
            "name",
            "description",
            "category",
            "module",
            "function",
        ]

        for key in required:
            if not raw.get(key):
                raise ValueError(
                    f"Skill manifest is missing '{key}'."
                )

        permission = str(
            raw.get("permission", "safe")
        ).lower().strip()

        if permission not in {"safe", "confirm", "blocked"}:
            raise ValueError(
                f"Unsupported permission level: {permission}"
            )

        return SkillDefinition(
            id=str(raw["id"]),
            name=str(raw["name"]),
            description=str(raw["description"]),
            category=str(raw["category"]),
            module=str(raw["module"]),
            function=str(raw["function"]),
            permission=permission,
            enabled=bool(raw.get("enabled", True)),
            input_schema=dict(raw.get("input_schema", {})),
            output_schema=dict(raw.get("output_schema", {})),
            capabilities=self._capabilities_from_manifest(raw.get("capabilities", [])),
        )

    @staticmethod
    def _capabilities_from_manifest(raw: Any) -> tuple[str, ...]:
        if raw is None:
            return ()
        if not isinstance(raw, list) or len(raw) > 16:
            raise ValueError("Skill capabilities must be a list of at most 16 names.")
        names: list[str] = []
        for item in raw:
            if not isinstance(item, str):
                raise ValueError("Skill capability names must be strings.")
            name = item.strip().lower()
            if not name or len(name) > 64 or ":" in name:
                raise ValueError(f"Invalid skill capability name: {item!r}")
            if name not in names:
                names.append(name)
        return tuple(names)

    def list(self) -> list[SkillDefinition]:
        return sorted(
            self.skills.values(),
            key=lambda skill: (
                skill.category.lower(),
                skill.name.lower(),
            ),
        )

    def get(self, skill_id: str) -> SkillDefinition:
        if skill_id not in self.skills:
            raise SkillError(
                f"Skill '{skill_id}' was not found."
            )

        return self.skills[skill_id]

    def search(self, query: str) -> list[SkillDefinition]:
        query_words = {
            word.lower().strip()
            for word in query.split()
            if word.strip()
        }

        scored: list[tuple[int, SkillDefinition]] = []

        for skill in self.skills.values():
            haystack = " ".join([
                skill.id,
                skill.name,
                skill.description,
                skill.category,
            ]).lower()

            hay_words = {
                word.strip(".,!?;:()[]{}")
                for word in haystack.replace("-", " ").split()
                if word.strip()
            }

            score = 0

            for query_word in query_words:
                # Exact match is strongest.
                if query_word in hay_words:
                    score += 3
                    continue

                # Direct substring match.
                if query_word in haystack:
                    score += 2
                    continue

                # Prefix match helps natural variations such as:
                # calculate -> calculations
                if len(query_word) >= 5:
                    prefix = query_word[:6]
                    if any(
                        word.startswith(prefix)
                        for word in hay_words
                    ):
                        score += 1

            if score:
                scored.append((score, skill))

        scored.sort(
            key=lambda item: (
                -item[0],
                item[1].name.lower(),
            )
        )

        return [skill for _, skill in scored]

    def _load_module(self, skill: SkillDefinition) -> Any:
        module = self._loaded_modules.get(skill.id)

        if module is not None:
            return module

        module = importlib.import_module(skill.module)
        self._loaded_modules[skill.id] = module
        return module

    def execute(
        self,
        skill_id: str,
        arguments: dict[str, Any] | None = None,
        confirmed: bool = False,
    ) -> Any:
        try:
            skill, builtin, source = self._registrations[skill_id]
        except KeyError as exc:
            raise SkillError(f"Skill '{skill_id}' was not found.") from exc

        if skill.permission == "blocked":
            raise SkillError(
                f"Skill '{skill_id}' is blocked."
            )

        if skill.permission == "confirm" and not confirmed:
            raise SkillPermissionRequired(
                f"Skill '{skill_id}' requires user confirmation."
            )

        context = {
            "base_dir": str(self.base_dir),
            "data_dir": str(self.data_dir),
            "skill_id": skill.id,
            "category": skill.category,
        }
        normalized = dict(arguments or {})
        try:
            validate(normalized, skill.input_schema)
        except Exception as exc:
            raise SkillError(f"Invalid arguments for skill '{skill_id}': {exc}") from exc

        # Built-in safe skills remain in-process; untrusted/user-installed
        # skills must never execute merely because their manifest says safe.
        if builtin and skill.module.startswith("app.skills.builtin."):
            module = self._load_module(skill)
            runner = getattr(module, skill.function, None)
            if runner is None or not callable(runner):
                raise SkillError(f"Skill '{skill_id}' has no valid runner.")
            return runner(context, normalized)

        try:
            if not isinstance(source, str):
                raise SkillError("A user skill requires a text source artifact.")
            return self._sandbox.execute_module(
                skill.module,
                skill.function,
                {"skill_id": skill.id, "category": skill.category},
                normalized,
                SandboxPolicy(),
                user_source=source,
            )
        except SandboxUnavailableError as exc:
            raise SkillError(str(exc)) from exc

    def execute_chain(
        self,
        steps: list[dict[str, Any]],
        initial_input: Any = None,
        confirmed: bool = False,
    ) -> Any:
        current = initial_input

        for step in steps:
            if not isinstance(step, dict):
                raise SkillError("Invalid skill chain step.")

            skill_id = str(step.get("skill_id", "")).strip()

            if not skill_id:
                raise SkillError(
                    "A skill chain step has no skill_id."
                )

            args = dict(step.get("arguments", {}))

            if current is not None and "input" not in args:
                args["input"] = current

            current = self.execute(
                skill_id,
                args,
                confirmed=confirmed,
            )

        return current

    def unload(self, skill_id: str) -> None:
        """Forget a lazily-loaded module."""
        self._loaded_modules.pop(skill_id, None)

    def loaded_skill_ids(self) -> list[str]:
        return sorted(self._loaded_modules.keys())

