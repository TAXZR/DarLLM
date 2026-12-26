from pathlib import Path
import pytest
from app.core.memory import MemoryManager
from app.core.task_checkpoint import TaskCheckpointStore
from app.core_service.server import CoreAPI

@pytest.mark.parametrize("action", ["save", "clear"])
def test_memory_preserves_corruption_after_load(tmp_path, action):
    manager = MemoryManager(tmp_path)
    damaged = b'{"broken":'
    manager.store_path.write_bytes(damaged)
    if action == "save":
        manager.save("new", "", "", "", "")
    else:
        manager.clear()
    assert any(p.read_bytes() == damaged for p in manager.store_path.parent.glob("memory.corrupt-*.json"))

def test_memory_io_error_blocks_save(tmp_path, monkeypatch):
    manager = MemoryManager(tmp_path)
    before = manager.store_path.read_bytes()
    original = Path.read_text
    def deny(path, *args, **kwargs):
        if path == manager.store_path:
            raise PermissionError("synthetic busy")
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", deny)
    with pytest.raises(RuntimeError):
        manager.save("new", "", "", "", "")
    assert manager.store_path.read_bytes() == before
    assert manager.get()["profile"]["name"] == ""

@pytest.mark.parametrize("store", ["task", "ownership"])
def test_partial_temp_write_cleanup(tmp_path, monkeypatch, store):
    if store == "task":
        manager = TaskCheckpointStore(tmp_path)
        write = lambda: manager.save({"steps": []})
    else:
        manager = CoreAPI(Path(__file__).resolve().parents[1], data_dir=tmp_path)
        write = manager._save_session_ownership
    def partial(number):
        assert list(tmp_path.rglob("*.tmp"))
        raise PermissionError("synthetic partial write")
    monkeypatch.setattr("app.core.store_recovery.os.fsync", partial)
    with pytest.raises(PermissionError):
        write()
    assert not list(tmp_path.rglob("*.tmp"))

def test_live_peer_accepts_same_session_ownership(tmp_path):
    root = Path(__file__).resolve().parents[1]
    first, second = CoreAPI(root, data_dir=tmp_path), CoreAPI(root, data_dir=tmp_path)
    cid = first.dispatch({"method":"new_chat", "params":{"session_id":"shared"}})["conversation_id"]
    assert second.dispatch({"method":"current_chat", "params":{"session_id":"shared","conversation_id":cid}})["conversation_id"] == cid
