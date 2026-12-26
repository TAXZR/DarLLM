"""Unreadable stores are preserved, never silently erased.

Also covers stale in-process writers: builtin skills construct their own
FileManager/ImageManager, so each mutation must refresh under the file lock.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.file_manager import FileManager
from app.core.image_manager import ImageManager
from app.core.memory import MemoryManager
from app.core.model_system.package_manager import ModelPackageManager
from app.core.model_system.registry import ModelRegistry

DAMAGED = [b'{"synthetic":', b"[]"]


def _backups(path: Path) -> list[Path]:
    return sorted(path.parent.glob(f"{path.stem}.corrupt-*{path.suffix}"))


def _seed(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)


@pytest.mark.parametrize("damaged", DAMAGED)
def test_memory_preserves_unreadable_store(tmp_path: Path, damaged: bytes) -> None:
    store = tmp_path / "data" / "memory.json"
    _seed(store, damaged)
    manager = MemoryManager(tmp_path)
    assert manager.get()["profile"]["name"] == ""
    backups = _backups(store)
    assert len(backups) == 1 and backups[0].read_bytes() == damaged
    assert json.loads(store.read_text(encoding="utf-8"))["enabled"] is True


@pytest.mark.parametrize("damaged", DAMAGED)
def test_file_index_preserves_unreadable_store(tmp_path: Path, damaged: bytes) -> None:
    index = tmp_path / "data" / "workspace" / "index.json"
    _seed(index, damaged)
    manager = FileManager(tmp_path)
    assert manager.list_files() == []
    backups = _backups(index)
    assert len(backups) == 1 and backups[0].read_bytes() == damaged


@pytest.mark.parametrize("damaged", DAMAGED)
def test_image_index_preserves_unreadable_store(tmp_path: Path, damaged: bytes) -> None:
    index = tmp_path / "data" / "workspace" / "images" / "index.json"
    _seed(index, damaged)
    ImageManager(tmp_path)
    backups = _backups(index)
    assert len(backups) == 1 and backups[0].read_bytes() == damaged


@pytest.mark.parametrize("damaged", DAMAGED)
def test_model_registry_preserves_unreadable_store_before_write(tmp_path: Path, damaged: bytes) -> None:
    from app.core.models import ModelInfo

    path = tmp_path / "data" / "model_registry.json"
    _seed(path, damaged)
    registry = ModelRegistry(tmp_path)
    registry.register(ModelInfo(id="m1", name="M1", provider="local", kind="text"))
    backups = _backups(path)
    assert len(backups) == 1 and backups[0].read_bytes() == damaged
    assert "m1" in json.loads(path.read_text(encoding="utf-8"))


def test_model_registry_preserves_store_corrupted_after_load(tmp_path: Path) -> None:
    from app.core.models import ModelInfo

    registry = ModelRegistry(tmp_path)
    registry.register(ModelInfo(id="m1", name="M1", provider="local", kind="text"))
    damaged = b'{"m1": {"id": '
    registry.path.write_bytes(damaged)
    registry.register(ModelInfo(id="m2", name="M2", provider="local", kind="text"))
    backups = _backups(registry.path)
    assert len(backups) == 1 and backups[0].read_bytes() == damaged


@pytest.mark.parametrize("damaged", DAMAGED)
def test_package_registry_preserves_unreadable_store_before_write(tmp_path: Path, damaged: bytes) -> None:
    path = tmp_path / "data" / "model_packages.json"
    _seed(path, damaged)
    manager = ModelPackageManager(tmp_path)
    assert manager.all() == []
    manager._save_registry()
    backups = _backups(path)
    assert len(backups) == 1 and backups[0].read_bytes() == damaged


def test_stale_file_manager_does_not_erase_other_instance_ingest(tmp_path: Path) -> None:
    first = FileManager(tmp_path)
    second = FileManager(tmp_path)  # e.g. Orchestrator vs builtin skill instance
    for name in ("a.txt", "b.txt"):
        (first.workspace / name).write_text(name, encoding="utf-8")
    first.ingest(first.workspace / "a.txt")
    second.ingest(second.workspace / "b.txt")
    names = {item["name"] for item in FileManager(tmp_path).list_files()}
    assert names == {"a.txt", "b.txt"}


def test_failed_file_index_replace_leaves_no_temp_and_preserves_disk(tmp_path: Path, monkeypatch) -> None:
    manager = FileManager(tmp_path)
    before = manager.index_path.read_bytes()
    (manager.workspace / "c.txt").write_text("c", encoding="utf-8")
    original_replace = Path.replace

    def deny(source: Path, target: Path):
        if Path(target) == manager.index_path:
            raise PermissionError("synthetic lock")
        return original_replace(source, target)

    monkeypatch.setattr(Path, "replace", deny)
    with pytest.raises(PermissionError):
        manager.ingest(manager.workspace / "c.txt")
    monkeypatch.undo()
    assert manager.index_path.read_bytes() == before
    assert not list(manager.workspace.glob("*.tmp")) and not list(manager.workspace.glob(".index.json.*"))
