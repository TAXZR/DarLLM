from types import SimpleNamespace
from app.core.model_system.package_local_runtime import PackageLocalRuntime
from app.core.models import AIRequest


def test_generation_options_reach_transport(monkeypatch):
    monkeypatch.setenv("DARLLM_MODEL_CONTEXT_WINDOW", "4096")
    monkeypatch.setenv("DARLLM_MODEL_MAX_OUTPUT_TOKENS", "123")
    seen = []
    runtime = object.__new__(PackageLocalRuntime)
    runtime._create_runtime_model = lambda _: "synthetic"
    def stream(payload, timeout):
        seen.append(payload)
        yield b'{"message":{"content":"ok"},"done":true}'
    runtime.transport = SimpleNamespace(generate_chat_stream=stream)
    list(runtime.generate_stream(AIRequest("test"), "package:fixture"))
    assert seen[0]["options"]["num_ctx"] == 4096
    assert seen[0]["options"]["num_predict"] == 123
