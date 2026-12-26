from app.core.brain import MainAI
from app.core.delegation import DelegationHub
from app.core.model_manager import ModelManager
from app.core.models import ModelInfo
from app.core.router import AIRouter


class DummyProvider:
    def list_models(self):
        return []
    def health(self):
        return True
    def load(self, model_id):
        pass
    def unload(self, model_id):
        pass
    def generate(self, request, model_id):
        from app.core.models import AIResponse
        return AIResponse("OK", model_id, "dummy")


def test_main_ai_is_replaceable_and_separate_from_specialist(tmp_path):
    manager = ModelManager(tmp_path)
    main = ModelInfo("model:main", "General Brain", "dummy", "local", capabilities=["chat", "reasoning"])
    specialist = ModelInfo("model:vision", "Vision Specialist", "dummy", "local", capabilities=["chat", "vision"])
    manager.models = {main.id: main, specialist.id: specialist}
    manager.providers["dummy"] = DummyProvider()
    hub = DelegationHub(manager, lambda *a, **k: "result", lambda q: [])
    brain = MainAI(manager, AIRouter(manager), hub)
    brain.set_main_model(main.id)
    assert brain.resolve_main_model() == main.id
    assert manager.main_model().id == main.id
    assert hub.specialist_models("vision")[0].id == specialist.id
    assert MainAI.clean_visible_text("hello <darllm-delegate>{}</darllm-delegate>") == "hello"


def test_image_request_routes_to_vision_before_non_vision_main(tmp_path):
    from app.core.brain import MainAI
    from app.core.models import AIRequest, AIResponse

    manager = ModelManager(tmp_path)
    main = ModelInfo("model:main", "General Brain", "dummy", "local", capabilities=["chat"])
    vision = ModelInfo("model:vision", "Vision Specialist", "dummy", "local", capabilities=["chat", "vision"])
    manager.models = {main.id: main, vision.id: vision}
    provider = DummyProvider()
    calls = []

    def generate(request, model_id):
        calls.append((model_id, list(request.attachments), request.message))
        text = "blue square on a red background" if model_id == vision.id else "The image contains a blue square on a red background."
        return AIResponse(text, model_id, "dummy")

    provider.generate = generate
    manager.providers["dummy"] = provider
    hub = DelegationHub(manager, lambda *a, **k: "result", lambda q: [])
    brain = MainAI(manager, AIRouter(manager), hub)
    brain.set_main_model(main.id)

    image = tmp_path / "data" / "workspace" / "attachments" / "test.png"
    image.parent.mkdir(parents=True)
    image.write_bytes(b"png")

    response = brain.run(AIRequest("What do you see?", attachments=[str(image)]))

    assert response.text == "The image contains a blue square on a red background."
    assert calls[0][0] == vision.id
    assert calls[0][1] == [str(image)]
    assert calls[1][0] == main.id
    assert calls[1][1] == []
    assert response.metadata["delegations"][0]["status"] == "ok"

    calls.clear()
    def stream_answer(request, model_id):
        calls.append((model_id, list(request.attachments), request.message))
        yield "blue "
        yield "square"
    provider.generate_stream = stream_answer
    assert list(brain.stream(AIRequest("Describe", attachments=[str(image)]))) == ["blue ", "square"]
    assert calls[0][:2] == (vision.id, [str(image)])
    assert calls[1][:2] == (main.id, [])
    assert "blue square on a red background" in calls[1][2]
