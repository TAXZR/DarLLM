import base64
import io
import json

import pytest
from PIL import Image

from app.core.brain import MainAI
from app.core.delegation import DelegationHub
from app.core.model_manager import ModelManager
from app.core.models import AIRequest, ModelInfo
from app.core.router import AIRouter
from app.providers.local_runtime import LocalRuntimeProvider


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("observation", ["green circle", ""])
def test_vision_transport(tmp_path, monkeypatch, stream, observation):
    manager = ModelManager(tmp_path)
    provider = LocalRuntimeProvider("http://127.0.0.1:1")
    monkeypatch.setattr(provider, "ensure_server", lambda: True)
    manager.providers["fixture"] = provider
    for name, capabilities in [("main", ["chat"]), ("vision", ["chat", "vision"])]:
        manager.models[name] = ModelInfo(name, name, "fixture", "local", capabilities=capabilities, status="running")
    brain = MainAI(manager, AIRouter(manager), DelegationHub(manager, lambda *a: "", lambda q: []))
    brain.set_main_model("main")
    payloads = []

    def transport(req, timeout):
        payloads.append(json.loads(req.data))
        content = observation if len(payloads) == 1 else "answer"
        return io.BytesIO(json.dumps({"message": {"content": content}, "done": True}).encode())

    monkeypatch.setattr("urllib.request.urlopen", transport)
    image = tmp_path / "fixture.png"
    Image.new("RGB", (3, 2), "green").save(image)
    history = [{"role": "assistant", "content": "previous turn"}, {"role": "user", "content": "describe"}]
    request = AIRequest("describe", attachments=[str(image)], metadata={"chat_messages": history})

    def answer():
        return "".join(brain.stream(request)) if stream else brain.run(request).text

    if not observation:
        with pytest.raises(RuntimeError, match="empty"):
            answer()
        assert len(payloads) == 1
        return
    assert answer() == "answer"
    [sent] = payloads[0]["messages"][-1]["images"]
    assert Image.open(io.BytesIO(base64.b64decode(sent))).size == (3, 2)
    messages = payloads[1]["messages"]
    assert all("images" not in message for message in messages)
    assert messages[-2] == history[0]
    assert observation in messages[-1]["content"]
    assert "describe" in messages[-1]["content"]
    assert history[-1] == {"role": "user", "content": "describe"}
