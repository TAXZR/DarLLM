from app.providers.local_runtime import LocalRuntimeProvider


def test_remove_model_uses_delete_http_method(tmp_path):
    provider = LocalRuntimeProvider(base_url="http://127.0.0.1:11434")
    provider.ensure_server = lambda: True
    provider.unload = lambda _model_id: None
    calls = []

    def fake_delete(model_name, timeout=None):
        calls.append((model_name, timeout))

    provider.delete_model = fake_delete
    provider._known_models.add("qwen2.5:0.5b")

    provider.remove_model("local:qwen2.5:0.5b")

    assert calls == [("qwen2.5:0.5b", 60)]
    assert "qwen2.5:0.5b" not in provider._known_models
