from pathlib import Path

import pytest

from app.core.conversations import ConversationManager
from app.core.user_data import prepare_user_data_dir


def test_stale_writer_preserves_other_writer_and_selected_target(tmp_path):
    first = ConversationManager(tmp_path)
    original = first.new_conversation()
    second = ConversationManager(tmp_path)
    newer = second.new_conversation()
    second.add_message("user", "second writer", newer)
    first.add_message("user", "first writer", original)
    first.select(original)
    assert ConversationManager(tmp_path).history(newer)[0]["content"] == "second writer"
    second.delete(second.current_id())
    restored = ConversationManager(tmp_path)
    assert restored.history(original)[0]["content"] == "first writer"
    assert restored.current_id() == original
    assert [row["id"] for row in restored.conversations()] == [original]


def test_invalid_live_store_is_preserved_on_write(tmp_path):
    manager = ConversationManager(tmp_path)
    manager.new_conversation()
    damaged = b'{"synthetic":'
    manager.store_path.write_bytes(damaged)
    with pytest.raises(RuntimeError):
        manager.new_conversation()
    assert manager.store_path.read_bytes() == damaged


def test_implicit_message_targets_callers_selected_chat(tmp_path):
    first = ConversationManager(tmp_path)
    original = first.new_conversation()
    second = ConversationManager(tmp_path)
    newer = second.new_conversation()
    first.add_message("user", "for original")
    restored = ConversationManager(tmp_path)
    assert restored.history(original)[0]["content"] == "for original"
    assert restored.history(newer) == []
    second.select(original)
    second.delete(second.current_id())
    with pytest.raises(KeyError):
        first.add_message("assistant", "must not be redirected")


def test_incomplete_move_is_not_published_or_reused(tmp_path, monkeypatch):
    import app.core.user_data as storage

    profile = tmp_path / "profile"
    monkeypatch.setenv("APPDATA", str(profile))
    monkeypatch.setenv("XDG_DATA_HOME", str(profile))
    project = tmp_path / "project"
    source = project / "data/memory.json"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"complete")
    def partial_move(src, dst):
        Path(dst).write_bytes(b"part")
        raise OSError("simulated cross-volume copy failure")
    with monkeypatch.context() as patch:
        patch.setattr(storage.shutil, "move", partial_move)
        with pytest.raises(RuntimeError):
            prepare_user_data_dir(project)
    assert source.read_bytes() == b"complete"
    assert not (profile / "DarLLM/data/memory.json").exists()
    with pytest.raises(RuntimeError, match="review"):
        prepare_user_data_dir(project)
    assert source.read_bytes() == b"complete"


def test_failed_replace_preserves_disk_and_memory(tmp_path, monkeypatch):
    manager = ConversationManager(tmp_path)
    original = manager.new_conversation()
    before = manager.store_path.read_bytes()
    replace = Path.replace

    def deny_replace(source, target):
        if target == manager.store_path:
            raise PermissionError("synthetic lock")
        return replace(source, target)

    monkeypatch.setattr(Path, "replace", deny_replace)
    with pytest.raises(PermissionError):
        manager.add_message("user", "unpublished", original)
    assert manager.store_path.read_bytes() == before
    assert manager.history(original) == []


def test_identical_migration_roots_preserve_active_state(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    root = tmp_path / "DarLLM"
    (root / "data").mkdir(parents=True)
    state = root / "data/memory.json"
    state.write_bytes(b"synthetic")
    assert prepare_user_data_dir(root) == root
    assert state.read_bytes() == b"synthetic"
    assert not (root / "legacy_imports").exists()


def test_interrupted_prompt_copy_can_be_retried(tmp_path, monkeypatch):
    import app.core.user_data as storage

    monkeypatch.setenv("APPDATA", str(tmp_path / "profile"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "profile"))
    project = tmp_path / "project"
    prompts = project / "data/prompts"
    prompts.mkdir(parents=True)
    (prompts / "base_prompt.md").write_bytes(b"complete")
    state = project / "data/memory.json"
    state.write_bytes(b"synthetic")
    destination = tmp_path / "profile/DarLLM/data/prompts"

    def interrupt(source, target):
        Path(target).mkdir()
        (Path(target) / "base_prompt.md").write_bytes(b"partial")
        raise OSError("simulated interruption")

    with monkeypatch.context() as patch:
        patch.setattr(storage.shutil, "copytree", interrupt)
        with pytest.raises(RuntimeError):
            prepare_user_data_dir(project)
    assert state.read_bytes() == b"synthetic"
    assert not destination.exists()
    prepare_user_data_dir(project)
    assert (destination / "base_prompt.md").read_bytes() == b"complete"
