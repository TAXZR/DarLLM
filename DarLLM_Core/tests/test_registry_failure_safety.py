from pathlib import Path
import json
import pytest
from app.core.model_system.package_manager import ModelPackageManager
from app.core.model_system.registry import ModelRegistry

@pytest.mark.parametrize("factory,filename", [(ModelPackageManager,"model_packages.json"),(ModelRegistry,"model_registry.json")])
def test_registry_permission_failure_is_not_empty_state(tmp_path,monkeypatch,factory,filename):
    path=tmp_path/"data"/filename
    path.parent.mkdir()
    path.write_text('{"existing":{}}')
    read=Path.read_text
    def denied(self,*args,**kwargs):
        if self==path:raise PermissionError("synthetic")
        return read(self,*args,**kwargs)
    monkeypatch.setattr(Path,"read_text",denied)
    with pytest.raises(RuntimeError):
        factory(tmp_path)
    monkeypatch.undo()
    assert path.read_text()=='{"existing":{}}'
    assert not list(path.parent.glob("*.corrupt-*"))

def test_package_failed_replace_cleans_temp(tmp_path,monkeypatch):
    manager=ModelPackageManager(tmp_path)
    manager._save_registry()
    before=manager.registry_path.read_bytes()
    replace=Path.replace
    def deny(self,target):
        if target==manager.registry_path:raise PermissionError("synthetic")
        return replace(self,target)
    monkeypatch.setattr(Path,"replace",deny)
    with pytest.raises(PermissionError):manager._save_registry()
    assert manager.registry_path.read_bytes()==before
    assert not list(manager.registry_path.parent.glob(".*.tmp"))

def test_stale_package_writer_preserves_other_writer(tmp_path):
    first=ModelPackageManager(tmp_path)
    stale=ModelPackageManager(tmp_path)
    first.packages["one"]={"id":"one"}
    first._save_registry()
    stale.packages["two"]={"id":"two"}
    with pytest.raises(RuntimeError,match="changed"):
        stale._save_registry()
    assert json.loads(first.registry_path.read_text())=={"one":{"id":"one"}}

def test_package_changed_to_corruption_after_load_is_preserved(tmp_path):
    manager=ModelPackageManager(tmp_path)
    manager._save_registry()
    manager.registry_path.write_bytes(b"invalid")
    with pytest.raises(RuntimeError,match="changed"):
        manager._save_registry()
    assert manager.registry_path.read_bytes()==b"invalid"
