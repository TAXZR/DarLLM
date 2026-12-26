from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from app.core.model_system.package_validator import ModelPackageValidator
from app.core.orchestrator import Orchestrator


with TemporaryDirectory() as tmp:
    root = Path(tmp)
    valid_zip = root / "valid.zip"
    invalid_zip = root / "invalid.zip"
    evil_zip = root / "evil.zip"

    # Minimal structurally valid GGUF header for static validation.
    header = (
        b"GGUF"
        + (3).to_bytes(4, "little")
        + (1).to_bytes(8, "little")
        + (1).to_bytes(8, "little")
    )
    fake_gguf = header + (b"\x00" * (1024 * 1024))

    with ZipFile(valid_zip, "w") as zf:
        zf.writestr("model.gguf", fake_gguf)

    with ZipFile(invalid_zip, "w") as zf:
        zf.writestr("model.txt", b"not-a-model")

    with ZipFile(evil_zip, "w") as zf:
        zf.writestr("../escape.txt", b"bad")

    validator = ModelPackageValidator()
    report = validator.validate_archive(valid_zip)

    assert report["valid"] is True
    assert report["model_format"] == "gguf"
    assert report["gguf"]["version"] == 3

    for path in (invalid_zip, evil_zip):
        try:
            validator.validate_archive(path)
        except ValueError:
            pass
        else:
            raise AssertionError(
                f"Invalid package was accepted: {path.name}"
            )

    # Verify the integration is actually wired into Orchestrator.
    orchestrator = Orchestrator(root)
    hook = orchestrator.model_manager.package_manager._runtime_validator

    assert callable(hook)
    assert getattr(hook, "__self__", None) is orchestrator.package_local_runtime
    assert getattr(hook, "__func__", None) is (
        orchestrator.package_local_runtime.validate_package.__func__
    )

    print("--- MODEL VALIDATION GATE TEST ---")
    print("Static validation:", report["valid"])
    print("Format:", report["model_format"])
    print("GGUF version:", report["gguf"]["version"])
    print("[PASS] Invalid package types are rejected.")
    print("[PASS] ZIP path traversal is rejected.")
    print("[PASS] Live runtime validator is wired correctly.")

    # Verify installation refuses a package that doesn't pass live validation.
    package_manager = orchestrator.model_manager.package_manager

    package_record = package_manager.add_archive(valid_zip)

    package_manager.set_runtime_validator(
        lambda package_id: (_ for _ in ()).throw(
            RuntimeError("intentional smoke-test failure")
        )
    )

    try:
        package_manager.install(package_record["id"])
    except RuntimeError as exc:
        assert "intentional smoke-test failure" in str(exc)
    else:
        raise AssertionError(
            "A package that fails runtime validation was accepted."
        )

    assert package_manager.get(package_record["id"])["installed"] is False
    print("[PASS] Failed runtime validation rolls the package back.")

def test_script_smoke():
    # The module-level assertions above are the smoke body; this wrapper makes the file an explicit pytest item.
    return None
