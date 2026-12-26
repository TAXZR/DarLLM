from pathlib import Path
from zipfile import ZipFile

from app.core.model_system.package_manager import ModelPackageManager


def make_zip(root: Path, filename: str, payload: bytes) -> Path:
    source = root / filename
    source.write_bytes(payload)
    archive = root / f"{filename}.zip"
    with ZipFile(archive, "w") as zf:
        zf.write(source, arcname=filename)
    return archive


def test_static_model_format_support(tmp_path):
    manager = ModelPackageManager(tmp_path)

    safe = b"\x08\x00\x00\x00\x00\x00\x00\x00{}" + (b"\x00" * 1024)
    safe_zip = make_zip(tmp_path, "model.safetensors", safe)
    safe_record = manager.add_archive(safe_zip)
    assert safe_record["model_info"]["formats"] == ["safetensors"]
    assert safe_record["model_info"]["validator"]["model_format"] == "safetensors"

    onnx_zip = make_zip(tmp_path, "model.onnx", b"\x08\x00\x00\x00" + (b"\x00" * 1024))
    onnx_record = manager.add_archive(onnx_zip)
    assert onnx_record["model_info"]["validator"]["model_format"] == "onnx"

    print("[PASS] SafeTensors packages are accepted by static validation.")
    print("[PASS] ONNX packages are accepted by static validation.")
