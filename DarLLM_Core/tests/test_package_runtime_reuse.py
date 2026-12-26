from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from app.core.orchestrator import Orchestrator


with TemporaryDirectory() as tmp:
    root = Path(tmp)
    archive = root / "Runtime Existence Test.zip"

    with ZipFile(archive, "w") as zf:
        zf.writestr("model.gguf", b"GGUF" + (3).to_bytes(4, "little") + (1).to_bytes(8, "little") + (1).to_bytes(8, "little") + (b"\x00" * (1024 * 1024)))
        zf.writestr(
            "config.json",
            '{"architectures":["RuntimeExistenceTest"]}',
        )

    orchestrator = Orchestrator(root)
    package_manager = orchestrator.model_manager.package_manager

    record = package_manager.add_archive(archive)
    package_id = record["id"]

    runtime = orchestrator.package_local_runtime

    # Stub runtime presence so this unit test does not need to create a
    # real LLM through the local runtime.
    calls = []

    runtime._runtime_exists = lambda name: (
        calls.append(name) or True
    )

    package_manager.install(package_id, validate_runtime=False)
    package_manager.get(package_id)["runtime_validated"] = True

    first = runtime._create_runtime_model(package_id)
    second = runtime._create_runtime_model(package_id)

    assert first == second
    assert first.startswith("darllm-") and first.endswith(":latest")
    assert len(calls) >= 2

    print("--- PACKAGE RUNTIME EXISTENCE TEST ---")
    print("Runtime name:", first)
    print("Existence checks:", len(calls))
    print("[PASS] Existing package runtimes are reused.")

def test_script_smoke():
    # The module-level assertions above are the smoke body; this wrapper makes the file an explicit pytest item.
    return None
