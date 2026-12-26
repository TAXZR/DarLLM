from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from app.core.model_manager import ModelManager


with TemporaryDirectory() as tmp:
    root = Path(tmp)
    archive = root / "Bridge Vision Model.zip"

    with ZipFile(archive, "w") as zf:
        zf.writestr("model.gguf", b"GGUF" + (3).to_bytes(4, "little") + (1).to_bytes(8, "little") + (1).to_bytes(8, "little") + (b"\x00" * (1024 * 1024)))
        zf.writestr("config.json", '{"architectures":["BridgeVision"]}')
        zf.writestr("vision_config.json", "{}")

    manager = ModelManager(root)

    record = manager.package_manager.add_archive(archive)
    package_id = record["id"]

    assert not any(
        model.id == f"package:{package_id}"
        for model in manager.installed()
    )

    manager.package_manager.install(package_id)
    manager.refresh()

    model = manager.get(f"package:{package_id}")

    assert model.provider == "package-local"
    assert model.runtime == "gguf"
    assert model.status == "idle"
    assert "chat" in model.capabilities
    assert "vision" in model.capabilities
    assert model.metadata["package_manager"] is True

    print("--- PACKAGE -> MODEL MANAGER BRIDGE ---")
    print("Model ID:", model.id)
    print("Name:", model.name)
    print("Capabilities:", model.capabilities)
    print("Status:", model.status)
    print("[PASS] Installed model packages appear in Model Manager.")

    manager.package_manager.remove(package_id)
    manager.refresh()

    assert f"package:{package_id}" not in manager.models
    print("[PASS] Removing the package removes its model record.")

def test_script_smoke():
    # The module-level assertions above are the smoke body; this wrapper makes the file an explicit pytest item.
    return None
