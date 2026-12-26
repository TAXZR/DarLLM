from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from app.core.model_system.package_manager import ModelPackageManager
from app.core.model_system.package_validator import ModelPackageValidator


def test_extensionless_gguf_is_detected_and_normalized():
    header = b"GGUF" + (3).to_bytes(4, "little") + (1).to_bytes(8, "little") + (1).to_bytes(8, "little")
    payload = header + (b"\x00" * (1024 * 1024))
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        source = root / "extensionless-model"
        source.write_bytes(payload)
        manager = ModelPackageManager(root)
        record = manager.add_model_file(source)
        validator = record["model_info"]["validator"]
        assert validator["model_format"] == "gguf"
        assert validator["model_file"].endswith(".gguf")
        with ZipFile(record["archive"], "r") as archive:
            assert archive.namelist() == [validator["model_file"]]
        report = ModelPackageValidator().validate_archive(Path(record["archive"]))
        assert report["valid"] is True
        assert report["model_format"] == "gguf"
