import json
import os
from pathlib import Path

import pytest

from app.skills.registry import SkillRegistry


def manifest(root, skill_id, module, **extra):
    directory = root / "data/skills"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "fixture.json"
    path.write_text(json.dumps(dict(id=skill_id, name="sample", description="test",
                                    category="test", module=module, function="run", **extra)))
    return path


def test_user_cannot_replace_packaged_definition(tmp_path):
    original = SkillRegistry(data_dir=tmp_path).get("calculator")
    manifest(tmp_path, original.id, "app.skills.builtin.calculator")
    assert SkillRegistry(data_dir=tmp_path).get(original.id) == original


def test_prefix_spoof_never_imports_on_host(tmp_path, monkeypatch):
    manifest(tmp_path, "spoof", "app.skills.builtin.calculator", source="raise AssertionError()")
    registry = SkillRegistry(data_dir=tmp_path)
    monkeypatch.setattr(registry, "_load_module", lambda *args: pytest.fail("host import"))
    with pytest.raises(RuntimeError):
        registry.execute("spoof", confirmed=True)


def test_user_code_is_delivered_as_data_only(tmp_path, monkeypatch):
    code = "def run(context, arguments): return arguments['value']"
    manifest(tmp_path, "demo", "app.skills.user.demo", source=code)
    registry = SkillRegistry(data_dir=tmp_path)
    calls = []
    monkeypatch.setattr(registry._sandbox, "execute_module", lambda *args, **kwargs: calls.append((args, kwargs)))
    registry.execute("demo", {"value": 3}, confirmed=True)
    args, kwargs = calls.pop()
    assert kwargs["user_source"] == code
    assert "base_dir" not in args[2] and "data_dir" not in args[2]
    assert registry.loaded_skill_ids() == []


def test_linked_manifest_is_not_discovered(tmp_path):
    outside = manifest(tmp_path / "other", "linked", "app.skills.user.demo", source="pass")
    directory = tmp_path / "data/skills"
    directory.mkdir(parents=True)
    os.link(outside, directory / "fixture.json")
    assert "linked" not in SkillRegistry(data_dir=tmp_path).skills


def test_catalog_argument_cannot_redirect_confirmed_target(tmp_path):
    from app.core.orchestrator import Orchestrator
    manifest(tmp_path, "demo", "app.skills.user.demo", source="pass")
    app = Orchestrator(Path(__file__).resolve().parents[1], data_dir=tmp_path)
    app.delegation._skill_executor = lambda target, **kwargs: target
    catalog = app.delegation.refresh_catalog()
    assert catalog.execute("skill:demo", confirmed=True, skill_id="calculator") == "demo"


def test_null_artifact_cannot_select_import_mode(tmp_path, monkeypatch):
    manifest(tmp_path, "spoof", "app.skills.builtin.calculator", source=None)
    registry = SkillRegistry(data_dir=tmp_path)
    def check(*args, **kwargs):
        if kwargs.get("user_source") is None:
            pytest.fail("untrusted skill selected container import mode")
        raise RuntimeError("invalid artifact")
    monkeypatch.setattr(registry._sandbox, "execute_module", check)
    with pytest.raises(RuntimeError):
        registry.execute("spoof", confirmed=True)

def test_user_catalog_rejects_oversized_directory(tmp_path):
    path = manifest(tmp_path, "overbudget", "app.skills.user.demo", source="pass")
    for index in range(128):
        (path.parent / str(index)).touch()
    registry = SkillRegistry(data_dir=tmp_path)
    assert "overbudget" not in registry.skills
    assert "calculator" in registry.skills

@pytest.mark.skipif(os.name != "nt", reason="Windows directory junction")
def test_directory_junction_rejected_before_enumeration(tmp_path, monkeypatch):
    import _winapi
    from app.skills import registry as registry_module
    outside = manifest(tmp_path / "other", "redirected", "app.skills.user.demo", source="pass")
    (tmp_path / "data").mkdir()
    _winapi.CreateJunction(str(outside.parent), str(tmp_path / "data/skills"))
    monkeypatch.setattr(registry_module, "manifest_names", lambda directory: pytest.fail("enumerated junction"))
    assert "redirected" not in SkillRegistry(data_dir=tmp_path).skills

def test_invalid_artifact_cannot_reserve_valid_user_id(tmp_path):
    invalid = manifest(tmp_path, "demo", "app.skills.user.demo", source=None)
    invalid.rename(invalid.with_name("a.json"))
    manifest(tmp_path, "demo", "app.skills.user.demo", source="def run(c, a): return 1")
    registry = SkillRegistry(data_dir=tmp_path)
    assert registry._registrations["demo"][2] == "def run(c, a): return 1"
