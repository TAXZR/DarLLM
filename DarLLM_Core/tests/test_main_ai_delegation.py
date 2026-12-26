from types import SimpleNamespace

from app.core.brain import MainAI
from app.core.delegation import DelegationHub
from app.core.model_manager import ModelManager
from app.core.models import AIRequest, AIResponse, ModelInfo
from app.core.router import AIRouter
from app.core.runtime_policy import ModelPolicy, model_can_fulfill


class DelegatingProvider:
    def __init__(self) -> None:
        self.calls = []

    def list_models(self):
        return []

    def health(self):
        return True

    def load(self, model_id):
        pass

    def unload(self, model_id):
        pass

    def generate(self, request, model_id):
        self.calls.append(request)
        if request.is_delegated:
            return AIResponse("specialist-result", model_id, "dummy")
        if request.metadata.get("delegation_result"):
            return AIResponse("final-answer", model_id, "dummy")
        return AIResponse(
            '<darllm-delegate>{"type":"specialist","capability":"vision",'
            '"task":"Describe the image briefly."}</darllm-delegate>',
            model_id,
            "dummy",
        )


class SkillProvider(DelegatingProvider):
    def generate(self, request, model_id):
        self.calls.append(request)
        if request.metadata.get("delegation_result"):
            return AIResponse("calculated-final", model_id, "dummy")
        return AIResponse(
            '<darllm-delegate>{"type":"skill","skill_id":"calculator",'
            '"arguments":{"expression":"6*7"}}</darllm-delegate>',
            model_id,
            "dummy",
        )

def make_manager(tmp_path, provider):
    manager = ModelManager(tmp_path)
    main = ModelInfo(
        "model:main",
        "General Brain",
        "dummy",
        "local",
        capabilities=["chat", "reasoning"],
        status="idle",
    )
    vision = ModelInfo(
        "model:vision",
        "Vision Specialist",
        "dummy",
        "local",
        capabilities=["chat", "vision"],
        status="idle",
    )
    manager.models = {main.id: main, vision.id: vision}
    manager.providers["dummy"] = provider
    manager.set_main_model(main.id)
    return manager, main, vision


def test_main_ai_executes_specialist_then_synthesizes(tmp_path):
    provider = DelegatingProvider()
    manager, main, vision = make_manager(tmp_path, provider)
    hub = DelegationHub(manager, lambda *a, **k: "skill-result", lambda q: [])
    brain = MainAI(manager, AIRouter(manager), hub)

    request = AIRequest("describe this image", ["photo.png"])
    response = brain.run(request)

    assert response.text == "final-answer"
    assert response.model_id == main.id
    assert response.metadata["delegations"][0]["result"] == "specialist-result"
    assert len(provider.calls) == 2
    assert provider.calls[0].is_delegated
    assert provider.calls[0].metadata["delegation_model_id"] == vision.id
    assert not provider.calls[1].is_delegated
    assert provider.calls[1].attachments == []
    assert brain.resolve_main_model() == main.id


def test_main_ai_executes_skill_then_synthesizes(tmp_path):
    provider = SkillProvider()
    manager, main, _ = make_manager(tmp_path, provider)
    executed = []
    def run_skill(skill_id, arguments=None, confirmed=False):
        executed.append((skill_id, arguments, confirmed))
        return "42"

    skill = SimpleNamespace(
        id="calculator",
        description="Perform safe arithmetic.",
        permission="safe",
    )
    hub = DelegationHub(
        manager,
        run_skill,
        lambda q: [],
        lambda: [skill],
    )
    brain = MainAI(manager, AIRouter(manager), hub)

    response = brain.run(AIRequest("what is 6*7?"))

    assert response.text == "calculated-final"
    assert executed == [("calculator", {"expression": "6*7"}, False)]
    assert response.metadata["delegations"][0]["status"] == "ok"


def test_invalid_delegate_never_executes(tmp_path):
    provider = DelegatingProvider()
    manager, main, _ = make_manager(tmp_path, provider)
    hub = DelegationHub(manager, lambda *a, **k: "blocked", lambda q: [])
    brain = MainAI(manager, AIRouter(manager), hub)

    directive = brain.parse_delegate(
        '<darllm-delegate>{"type":"shell","command":"dir"}</darllm-delegate>'
    )
    assert directive is None
    assert brain.resolve_main_model() == main.id


def test_image_request_requires_vision_capability(tmp_path):
    manager = ModelManager(tmp_path)
    main = ModelInfo(
        "model:main",
        "Text Brain",
        "dummy",
        "local",
        capabilities=["chat", "reasoning"],
        status="idle",
    )
    manager.models = {main.id: main}
    manager.providers["dummy"] = DelegatingProvider()
    manager.set_main_model(main.id)
    hub = DelegationHub(manager, lambda *a, **k: "unused", lambda q: [])
    brain = MainAI(manager, AIRouter(manager), hub)

    assert ModelPolicy.for_request(["note.txt"]).required_capabilities == ("chat",)
    assert ModelPolicy.for_request(["photo.PNG"]).required_capabilities == ("chat", "vision")
    assert model_can_fulfill(
        main,
        ModelPolicy.for_request(["note.txt"]),
    )
    assert not model_can_fulfill(
        main,
        ModelPolicy.for_request(["photo.PNG"]),
    )

    try:
        brain.run(AIRequest("describe", ["photo.PNG"]))
    except RuntimeError as exc:
        assert "vision" in str(exc).lower()
    else:
        raise AssertionError("Main AI accepted an image request without vision capability.")
