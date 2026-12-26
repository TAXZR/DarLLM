from zipfile import ZipFile

from app.core.orchestrator import Orchestrator


def test_package_runtime_bridge(tmp_path):
    root = tmp_path
    archive = root / "Runtime Bridge Test.zip"

    with ZipFile(archive, "w") as zf:
        zf.writestr("model.gguf", b"GGUF" + (3).to_bytes(4, "little") + (1).to_bytes(8, "little") + (1).to_bytes(8, "little") + (b"\x00" * (1024 * 1024)))
        zf.writestr(
            "config.json",
            '{"architectures":["RuntimeBridgeTest"]}',
        )

    orchestrator = Orchestrator(root)

    orchestrator.model_manager.register_provider(
        "package-local",
        orchestrator.package_local_runtime,
    )

    record = orchestrator.model_manager.package_manager.add_archive(archive)
    package_id = record["id"]

    orchestrator.model_manager.package_manager.install(package_id, validate_runtime=False)
    orchestrator.model_manager.refresh()

    model_id = f"package:{package_id}"
    model = orchestrator.model_manager.get(model_id)

    assert model.provider == "package-local"
    assert model.runtime == "gguf"
    assert model.source == "local-zip"
    assert model_id in orchestrator.model_manager.models
    assert (
        orchestrator.model_manager.provider_for(model_id)
        is orchestrator.package_local_runtime
    )


    orchestrator.model_manager.package_manager.remove(package_id, remove_runtime=False)
    orchestrator.model_manager.refresh()

    assert model_id not in orchestrator.model_manager.models
    assert model_id not in orchestrator.model_manager.registry.models
