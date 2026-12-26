from app.core.model_system.runtime import ModelRuntime
from app.core.model_system.transports import ModelTransport
from app.core.models import AIRequest, AIResponse, ModelInfo


class DummyTransport(ModelTransport):
    base_url = "dummy://"

    def health(self):
        return True

    def request(self, path, payload=None, timeout=8.0):
        return {"ok": True, "path": path}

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


class DummyRuntime(ModelRuntime):
    runtime_id = "dummy"
    supported_formats = frozenset({"onnx"})

    def can_handle(self, model):
        return self.supports_format(model.metadata.get("model_format", ""))

    def list_models(self):
        return []

    def health(self):
        return True

    def load(self, model_id):
        pass

    def unload(self, model_id):
        pass

    def generate(self, request, model_id):
        return AIResponse("OK", model_id, self.runtime_id)


def test_runtime_contract_is_format_agnostic():
    runtime = DummyRuntime()
    model = ModelInfo(
        id="package:test",
        name="Test ONNX",
        provider="dummy",
        kind="local-package",
        metadata={"model_format": "onnx"},
    )
    assert runtime.supports_format("ONNX")
    assert runtime.can_handle(model)
    assert list(runtime.generate_stream(AIRequest("hi"), model.id)) == ["OK"]
    print("[PASS] Runtime abstraction is backend-agnostic.")
