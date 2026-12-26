from zipfile import ZipFile

from app.core.model_manager import ModelManager
from app.core.model_system.package_manager import ModelPackageManager
from app.core.model_system.package_local_runtime import PackageLocalRuntime
from app.core.model_system.transports import ModelTransport


class _DummyTransport(ModelTransport):
    base_url = "dummy://runtime"

    def health(self):
        return True

    def request(self, path, payload=None, timeout=8.0):
        return {"models": []}

    def stream_request(self, path, payload, timeout=300.0):
        yield b""

    def generate_chat_stream(self, payload, timeout=300.0):
        yield b""

    def validate_chat(self, model_name, prompt, timeout=180.0):
        return {"message": {"content": "DARLLM_VALIDATION_OK"}}

    def delete_model(self, model_name, timeout=60.0):
        return None

    def create_model_from_blob(self, model_name, filename, digest, timeout=900.0):
        yield b'{"status":"success"}'

    def list_model_names(self, timeout=8.0):
        return set()

    def list_running_model_names(self, timeout=8.0):
        return set()

    def blob_exists(self, digest, timeout=30.0):
        return False

    def load_model(self, model_name, timeout=120.0):
        return None

    def unload_model(self, model_name, timeout=30.0):
        return None

    def upload_blob(self, digest, source_path, timeout=900.0):
        return 201


def test_model_manager_hardening(tmp_path):
    root = tmp_path
    gguf = root / "model.gguf"

    header = (
        b"GGUF"
        + (3).to_bytes(4, "little")
        + (1).to_bytes(8, "little")
        + (1).to_bytes(8, "little")
    )
    gguf.write_bytes(
        header + (b"\x00" * (1024 * 1024))
    )

    archive = root / "model.zip"

    with ZipFile(
        archive,
        "w",
    ) as zf:
        zf.write(
            gguf,
            arcname="model.gguf",
        )

    manager = ModelPackageManager(root)

    first = manager.add_archive(archive)
    second = manager.add_archive(archive)

    assert second.get("already_exists") is True
    assert second["id"] == first["id"]
    assert len(manager.all()) == 1

    provider = PackageLocalRuntime(manager, _DummyTransport())
    digest = first["model_info"]["validator"]["gguf_sha256"]
    runtime = provider._safe_runtime_name(digest)

    assert provider._is_safe_model_name(runtime)
    assert runtime.endswith(":latest")

    visible = ModelManager(root)

    runtime_model = type(
        "DummyModel",
        (),
        {
            "id": "local:darllm-deadbeef:latest",
            "name": "Internal Runtime",
        },
    )()

    package_model = type(
        "DummyModel",
        (),
        {
            "id": "package:test",
            "name": "Visible Package",
        },
    )()

    visible.models = {
        runtime_model.id: runtime_model,
        package_model.id: package_model,
    }

    models = visible.installed()

    assert all(
        not str(model.id).startswith(
            "local:darllm-"
        )
        for model in models
    )
