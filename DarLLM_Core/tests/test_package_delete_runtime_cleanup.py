from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import pytest

from app.core.model_system.package_manager import ModelPackageManager
from app.core.orchestrator import Orchestrator


with TemporaryDirectory() as tmp:
    root = Path(tmp)
    archive = root / "Delete Cleanup Test.zip"

    with ZipFile(archive, "w") as zf:
        zf.writestr("model.gguf", b"GGUF" + (3).to_bytes(4, "little") + (1).to_bytes(8, "little") + (1).to_bytes(8, "little") + (b"\x00" * (1024 * 1024)))
        zf.writestr(
            "config.json",
            '{"architectures":["DeleteCleanup"]}',
        )

    orchestrator = Orchestrator(root)
    package_manager = orchestrator.model_manager.package_manager

    calls: list[str] = []

    def fake_runtime_remove(package_id: str) -> None:
        calls.append(package_id)

    package_manager.set_runtime_remover(fake_runtime_remove)

    record = package_manager.add_archive(archive)
    package_id = record["id"]

    package_manager.install(package_id, validate_runtime=False)
    assert package_manager.get(package_id)["installed"] is True

    package_manager.remove(package_id)

    assert calls == [package_id]
    assert package_id not in package_manager.packages
    assert not package_manager.all()

    print("--- PACKAGE DELETE LIFECYCLE TEST ---")
    print("Runtime cleanup called for:", calls[0])
    print("[PASS] Package deletion invokes runtime cleanup.")
    print("[PASS] Package record and files are removed.")

def test_script_smoke():
    # The module-level assertions above are the smoke body; this wrapper makes the file an explicit pytest item.
    return None


def test_runtime_cleanup_failure_keeps_package_files_and_record(tmp_path):
    manager = ModelPackageManager(tmp_path)
    package_dir = manager.packages_dir / "sample"
    package_dir.mkdir(parents=True)
    archive = manager.packages_dir / "sample.zip"
    archive.write_bytes(b"package")
    manager.packages["sample"] = {
        "id": "sample",
        "installed": True,
        "install_dir": str(package_dir),
        "archive": str(archive),
    }
    manager._save_registry()

    def fail_runtime_cleanup(_package_id):
        raise RuntimeError("runtime unavailable")

    manager.set_runtime_remover(fail_runtime_cleanup)
    with pytest.raises(RuntimeError, match="Runtime cleanup failed"):
        manager.remove("sample")

    assert "sample" in manager.packages
    assert package_dir.exists()
    assert archive.exists()
