from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from app.core.model_system import ModelPackageInspector

with TemporaryDirectory() as tmp:
    root = Path(tmp)
    package = root / "sample-qwen-vl.zip"
    with ZipFile(package, "w") as zf:
        zf.writestr("model.gguf", b"test")
        zf.writestr("config.json", "{\"architectures\":[\"TestVisionModel\"]}")
        zf.writestr("vision_config.json", "{}")

    info = ModelPackageInspector().inspect(package)
    assert info["valid_zip"] is True
    assert info["package_kind"] == "single-file-gguf"
    assert "gguf" in info["formats"]
    assert "vision" in info["capabilities"]
    assert info["config"]["architectures"] == ["TestVisionModel"]
    print("--- PACKAGE INSPECTOR TEST ---")
    print("kind:", info["package_kind"])
    print("formats:", info["formats"])
    print("capabilities:", info["capabilities"])
    print("[PASS] ZIP inspection works without extraction.")

def test_script_smoke():
    # The module-level assertions above are the smoke body; this wrapper makes the file an explicit pytest item.
    return None
