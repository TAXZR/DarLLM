from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from app.core.model_system.package_manager import ModelPackageManager


with TemporaryDirectory() as tmp:
    root = Path(tmp)
    archive = root / "My Test Vision Model.zip"

    with ZipFile(archive, "w") as zf:
        zf.writestr("model.gguf", b"GGUF" + (3).to_bytes(4, "little") + (1).to_bytes(8, "little") + (1).to_bytes(8, "little") + (b"\x00" * (1024 * 1024)))
        zf.writestr("config.json", '{"architectures":["TestVision"]}')
        zf.writestr("vision_config.json", "{}")

    manager = ModelPackageManager(root)

    record = manager.add_archive(archive)

    assert record["installed"] is False
    assert Path(record["archive"]).exists()
    assert record["model_info"]["formats"] == ["gguf"]
    assert "vision" in record["model_info"]["capabilities"]

    installed = manager.install(record["id"])

    install_dir = Path(installed["install_dir"])
    assert install_dir.exists()
    assert (install_dir / "model.gguf").exists()
    assert installed["installed"] is True

    model = manager.model_info(record["id"])
    assert model.id.startswith("package:")
    assert "vision" in model.capabilities

    manager.remove(record["id"])

    assert not install_dir.exists()
    assert not Path(record["archive"]).exists()
    assert manager.all() == []

    print("--- MODEL PACKAGE MANAGER TEST ---")
    print("Package:", record["name"])
    print("Archive owned:", record["archive"])
    print("Installed:", installed["installed"])
    print("Capabilities:", model.capabilities)
    print("[PASS] Add / inspect / install / remove works.")

def test_script_smoke():
    # The module-level assertions above are the smoke body; this wrapper makes the file an explicit pytest item.
    return None
