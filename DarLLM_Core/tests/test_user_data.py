import os
from pathlib import Path

import pytest

from app.core.user_data import prepare_user_data_dir

windows_only = pytest.mark.skipif(os.name != "nt", reason="APPDATA chooses the folder only on Windows")


@windows_only
def test_prepare_user_data_moves_runtime_state_and_copies_prompt(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    project = tmp_path / "DarLLM_Core"
    legacy = project / "data"
    legacy.mkdir(parents=True)
    (legacy / "conversations.json").write_text("{\"ok\": true}", encoding="utf-8")
    (legacy / "memory.json").write_text("{\"enabled\": true}", encoding="utf-8")
    workspace = legacy / "workspace" / "uploads"
    workspace.mkdir(parents=True)
    (workspace / "note.txt").write_text("private note", encoding="utf-8")
    prompts = legacy / "prompts"
    prompts.mkdir()
    (prompts / "base_prompt.md").write_text("default prompt", encoding="utf-8")

    user_root = prepare_user_data_dir(project)
    user_data = user_root / "data"

    assert (user_data / "conversations.json").read_text(encoding="utf-8") == "{\"ok\": true}"
    assert (user_data / "memory.json").exists()
    assert (user_data / "workspace" / "uploads" / "note.txt").exists()
    assert not (legacy / "conversations.json").exists()
    assert not (legacy / "workspace").exists()
    assert (legacy / "prompts" / "base_prompt.md").exists()
    assert (user_data / "prompts" / "base_prompt.md").exists()


@windows_only
def test_prepare_user_data_preserves_existing_appdata_and_archives_conflict(tmp_path, monkeypatch):
    roaming = tmp_path / "roaming"
    monkeypatch.setenv("APPDATA", str(roaming))
    project = tmp_path / "DarLLM_Core"
    legacy = project / "data"
    legacy.mkdir(parents=True)
    (legacy / "memory.json").write_text("legacy", encoding="utf-8")
    current = roaming / "DarLLM" / "data"
    current.mkdir(parents=True)
    (current / "memory.json").write_text("current", encoding="utf-8")

    prepare_user_data_dir(project)

    assert (current / "memory.json").read_text(encoding="utf-8") == "current"
    assert not (legacy / "memory.json").exists()
    archived = roaming / "DarLLM" / "legacy_imports" / "memory.json"
    assert archived.read_text(encoding="utf-8") == "legacy"


def test_builtin_file_skill_uses_isolated_data_root(tmp_path):
    project_root = Path(__file__).resolve().parents[1]
    workspace = tmp_path / "data" / "workspace"
    workspace.mkdir(parents=True)
    item = workspace / "note.txt"
    item.write_text("fixture", encoding="utf-8")

    from app.core.orchestrator import Orchestrator

    orchestrator = Orchestrator(project_root, data_dir=tmp_path)
    result = orchestrator.run_skill("file_info", {"path": str(item)})
    assert result["name"] == "note.txt"

    outside = tmp_path / "outside.txt"
    outside.write_text("blocked", encoding="utf-8")
    try:
        orchestrator.run_skill("file_info", {"path": str(outside)})
    except PermissionError:
        pass
    else:
        raise AssertionError("file skill escaped the managed workspace")


def test_prepare_user_data_rolls_back_partial_move(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    project = tmp_path / "DarLLM_Core"
    legacy = project / "data"
    legacy.mkdir(parents=True)
    (legacy / "conversations.json").write_text("legacy", encoding="utf-8")
    (legacy / "memory.json").write_text("legacy-memory", encoding="utf-8")

    import app.core.user_data as user_data
    real_move = user_data.shutil.move
    calls = {"count": 0}

    def fail_second_move(source, destination):
        calls["count"] += 1
        if calls["count"] == 2:
            raise OSError("simulated locked file")
        return real_move(source, destination)

    monkeypatch.setattr(user_data.shutil, "move", fail_second_move)
    with pytest.raises(RuntimeError, match="Failed to migrate user data"):
        prepare_user_data_dir(project)

    assert (legacy / "conversations.json").read_text(encoding="utf-8") == "legacy"
    assert (legacy / "memory.json").read_text(encoding="utf-8") == "legacy-memory"
