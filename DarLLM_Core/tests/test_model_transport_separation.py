from app.core.model_system.package_local_runtime import PackageLocalRuntime
import threading

from app.core.model_system.transports import ModelTransport
from app.core.models import AIRequest, ModelInfo


class FakeTransport(ModelTransport):
    base_url = "fake://runtime"

    def health(self):
        return True

    def request(self, path, payload=None, timeout=8.0):
        return {"models": []}

    def stream_request(self, path, payload, timeout=300.0):
        yield b'{"message":{"content":"OK"},"done":true}'

    def generate_chat_stream(self, payload, timeout=300.0):
        yield b'{"message":{"content":"OK"},"done":true}'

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


def test_package_runtime_generation_runs_transport_on_worker_thread(monkeypatch):
    runtime = PackageLocalRuntime.__new__(PackageLocalRuntime)
    runtime.package_manager = None
    runtime._known_models = set()
    runtime._running_models = set()
    started = threading.Event()
    release = threading.Event()

    class SlowTransport(FakeTransport):
        def generate_chat_stream(self, payload, timeout=300.0):
            started.set()
            release.wait(2)
            yield b'{"message":{"content":"OK"},"done":true}'

    runtime.transport = SlowTransport()
    runtime._create_runtime_model = lambda package_id: "darllm-test:latest"
    stream = runtime.generate_stream(AIRequest("hello"), "package:test")
    values = []
    worker = threading.Thread(target=lambda: values.append(next(stream)))
    worker.start()
    assert started.wait(1)
    assert worker.is_alive()
    release.set()
    worker.join(2)
    assert values == ["OK"]


def test_package_runtime_accepts_injected_transport_without_provider_inheritance():
    transport = FakeTransport()
    runtime = PackageLocalRuntime.__new__(PackageLocalRuntime)
    runtime.package_manager = None
    runtime.transport = transport
    runtime._known_models = set()
    runtime._running_models = set()

    model = ModelInfo(
        id="package:test",
        name="Test GGUF",
        provider="package-local",
        kind="local-package",
        runtime="gguf",
        metadata={"model_formats": ["gguf"]},
    )

    assert runtime.can_handle(model)
    assert runtime.health() is True
    assert runtime.transport is transport


def test_transport_contract_is_backend_neutral():
    assert isinstance(FakeTransport(), ModelTransport)
    assert FakeTransport().base_url == "fake://runtime"


def test_real_local_transport_can_perform_blob_upload_without_nameerror(tmp_path):
    from app.providers.local_runtime import LocalRuntimeProvider

    source = tmp_path / "model.gguf"
    source.write_bytes(b"GGUF-test")
    provider = LocalRuntimeProvider.__new__(LocalRuntimeProvider)
    provider._base_url = "http://127.0.0.1:65530"

    class _Connection:
        def __init__(self, host, port, timeout):
            self.host = host
            self.port = port
            self.timeout = timeout
            self.sent = False

        def putrequest(self, method, path):
            self.method = method
            self.path = path

        def putheader(self, key, value):
            pass

        def endheaders(self):
            pass

        def send(self, chunk):
            self.sent = True

        def getresponse(self):
            class _Response:
                status = 201
                def read(self):
                    return b""
            return _Response()

        def close(self):
            pass

    import app.providers.local_runtime as local_runtime_module
    original = local_runtime_module.HTTPConnection
    local_runtime_module.HTTPConnection = _Connection
    try:
        assert provider.upload_blob("a" * 64, source) == 201
    finally:
        local_runtime_module.HTTPConnection = original


def test_local_provider_status_normalizes_model_id():
    from app.providers.local_runtime import LocalRuntimeProvider

    provider = LocalRuntimeProvider.__new__(LocalRuntimeProvider)
    provider._running_models = {"qwen3.5:4b"}
    provider._known_models = {"qwen3.5:4b"}

    assert provider.status("local:qwen3.5:4b") == "running"
    provider._running_models.clear()
    assert provider.status("local:qwen3.5:4b") == "idle"
