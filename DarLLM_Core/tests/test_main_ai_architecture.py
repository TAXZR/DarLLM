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


def test_main_ai_is_a_role_and_delegation_is_separate(tmp_path):
    manager = ModelManager(tmp_path)
    main = ModelInfo(
        id="model:main",
        name="Main Candidate",
        provider="dummy",
        kind="local",
        capabilities=["chat", "reasoning"],
        status="idle",
    )
    vision = ModelInfo(
        id="model:vision",
        name="Vision Specialist",
        provider="dummy",
        kind="local",
        capabilities=["vision", "chat"],
        status="idle",
    )
    manager.models = {main.id: main, vision.id: vision}
    manager.providers["dummy"] = DummyProvider()
    manager.set_main_model(main.id)
    hub = DelegationHub(manager, lambda *a, **k: "skill-result", lambda q: [])
    brain = MainAI(manager, AIRouter(manager), hub)

    assert brain.resolve_main_model() == main.id
    assert manager.main_model().id == main.id
    assert hub.specialist_models("vision") == [vision]
    assert not brain.parse_delegate("hello")
    assert brain.clean_visible_text("hello <darllm-delegate>{}</darllm-delegate>") == "hello"
    print("[PASS] Main AI role, specialist capability, and delegation boundaries are separate.")
