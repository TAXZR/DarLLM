"""Failed and concurrent ingests must preserve source bytes and index state."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import shutil
import threading

from PIL import Image
import pytest

from app.core.file_manager import FileManager
from app.core.image_manager import ImageManager


@pytest.fixture(params=[FileManager, ImageManager], ids=["files", "images"])
def ingest_case(request, tmp_path):
    manager = request.param(tmp_path)
    root = tmp_path / "data/workspace"
    sources = []
    for name, value in [("one", "red"), ("two", "blue")]:
        folder = root / name
        folder.mkdir()
        source = folder / ("same.png" if request.param is ImageManager else "same.txt")
        if request.param is ImageManager:
            Image.new("RGB", (2, 2), value).save(source)
        else:
            source.write_text(value)
        sources.append(source)
    return manager, sources, request.param


@pytest.mark.parametrize("failure", ["copy", "publish"])
def test_failed_ingest_cleans_its_copy(ingest_case, monkeypatch, failure):
    manager, sources, _ = ingest_case
    before_disk = manager.index_path.read_bytes()
    before_memory = dict(manager._index)
    root = manager.base_dir
    before_files = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}

    if failure == "copy":
        def fail_copy(source, target):
            Path(target).write_bytes(b"partial")
            raise PermissionError("synthetic copy failure")
        monkeypatch.setattr(shutil, "copy2", fail_copy)
    else:
        original = Path.replace
        def fail_publish(source, target):
            if target == manager.index_path:
                raise PermissionError("synthetic replace failure")
            return original(source, target)
        monkeypatch.setattr(Path, "replace", fail_publish)

    with pytest.raises(PermissionError):
        manager.ingest(sources[0])
    assert manager.index_path.read_bytes() == before_disk
    assert manager._index == before_memory
    assert {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} == before_files


def test_concurrent_ingests_keep_distinct_destination_bytes(ingest_case, monkeypatch):
    manager, sources, factory = ingest_case
    second = factory(manager.base_dir)
    first_copy = threading.Event()
    second_copy = threading.Event()
    original = shutil.copy2

    def coordinated_copy(source, target):
        if Path(source) == sources[0]:
            first_copy.set()
            second_copy.wait(0.5)
        else:
            second_copy.set()
        return original(source, target)

    monkeypatch.setattr(shutil, "copy2", coordinated_copy)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(manager.ingest, sources[0])
        assert first_copy.wait(5)
        other = pool.submit(second.ingest, sources[1])
        records = [first.result(timeout=10), other.result(timeout=10)]
    assert len({item["path"] for item in records}) == 2
    for source, record in zip(sources, records):
        assert Path(record["path"]).read_bytes() == source.read_bytes()
        assert record["sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()


def test_failed_remove_preserves_index_and_payload(ingest_case, monkeypatch):
    manager, sources, _ = ingest_case
    record = manager.ingest(sources[0])
    payload = Path(record["path"])
    before_disk = manager.index_path.read_bytes()
    before_memory = dict(manager._index)
    original = Path.replace

    def fail_publish(source, target):
        if target == manager.index_path:
            raise PermissionError("synthetic remove publish failure")
        return original(source, target)

    monkeypatch.setattr(Path, "replace", fail_publish)
    with pytest.raises(PermissionError):
        manager.remove(record["id"])
    assert manager.index_path.read_bytes() == before_disk
    assert manager._index == before_memory
    assert payload.read_bytes() == sources[0].read_bytes()
