import json

import pytest

from app.core.delegation import DelegationHub
from app.skills.registry import SkillRegistry


class _NoRuntimes:
    def all(self):
        return []


class _NoModels:
    runtime_registry = _NoRuntimes()

    def installed(self):
        return []

    def get(self, model_id):
        raise KeyError(model_id)


def _manifest(**extra):
    raw = {
        "id": "demo",
        "name": "Demo",
        "description": "Demo skill",
        "category": "Test",
        "module": "app.skills.builtin.calculator",
        "function": "run",
    }
    raw.update(extra)
    return raw


def test_builtin_calculator_declares_math_capability(tmp_path):
    skill = SkillRegistry(data_dir=tmp_path).get("calculator")
    assert skill.capabilities == ("math",)


def test_manifest_capabilities_are_normalized_and_optional(tmp_path):
    registry = SkillRegistry(data_dir=tmp_path)
    assert registry._definition_from_manifest(_manifest()).capabilities == ()
    parsed = registry._definition_from_manifest(_manifest(capabilities=[" Math ", "math", "units"]))
    assert parsed.capabilities == ("math", "units")


@pytest.mark.parametrize("bad", ["math", [1], [""], ["skill:math"], ["x" * 65], ["c"] * 17])
def test_manifest_rejects_invalid_capabilities(tmp_path, bad):
    registry = SkillRegistry(data_dir=tmp_path)
    with pytest.raises(ValueError):
        registry._definition_from_manifest(_manifest(capabilities=bad))


def test_skill_capabilities_reach_catalog_metadata(tmp_path):
    registry = SkillRegistry(data_dir=tmp_path)
    hub = DelegationHub(
        _NoModels(),
        lambda skill_id, arguments=None, confirmed=False: registry.execute(
            skill_id, arguments=arguments, confirmed=confirmed
        ),
        lambda query: [],
        registry.list,
    )
    hub.refresh_catalog()
    spec = hub.catalog.get("skill:calculator")
    assert spec.metadata["skill_id"] == "calculator"
    assert spec.metadata["capabilities"] == ["math"]
    assert "skill:calculator" in {item.id for item in hub.catalog.find("math")}
    # Specialist-only lookups (used by the brain for delegation) stay unaffected.
    assert hub.resolve("math", kinds={"specialist"}) == []
    assert json.loads(json.dumps(spec.metadata)) == spec.metadata
    assert hub.execute_skill("calculator", {"expression": "(12 + 8) * 3 / 4"}) == "15"
