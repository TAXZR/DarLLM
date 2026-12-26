import pytest

from app.core.capabilities.catalog import CapabilityCatalog, CapabilitySpec
from app.core.capabilities.schema import SchemaValidationError
from app.core.delegation_protocol import DelegationProtocol


def test_json_delegation_protocol_is_primary():
    request = DelegationProtocol.parse(
        '{"kind":"specialist","target":"vision",'
        '"arguments":{"task":"describe image"}}'
    )
    assert request is not None
    assert request.kind == "specialist"
    assert request.target == "vision"
    assert request.arguments["task"] == "describe image"


def test_legacy_xml_delegation_remains_parseable():
    request = DelegationProtocol.parse(
        '<darllm-delegate>{"type":"skill","skill_id":"calculator",'
        '"arguments":{"expression":"6*7"}}</darllm-delegate>'
    )
    assert request is not None
    assert request.kind == "skill"
    assert request.target == "calculator"


def test_capability_schema_is_enforced_before_execution():
    catalog = CapabilityCatalog()
    catalog.register(
        CapabilitySpec(
            id="skill:test", kind="skill", name="Test", description="test",
            input_schema={
                "type": "object", "required": ["value"],
                "properties": {"value": {"type": "string"}},
            },
        ),
        lambda **kwargs: kwargs["value"],
    )
    assert catalog.execute("skill:test", value="ok") == "ok"
    with pytest.raises(SchemaValidationError):
        catalog.execute("skill:test", value=123)


def test_confirmation_is_application_enforced():
    catalog = CapabilityCatalog()
    catalog.register(
        CapabilitySpec(
            id="tool:danger", kind="tool", name="Danger",
            description="requires confirmation", permission="confirm",
        ),
        lambda **kwargs: "ran",
    )
    with pytest.raises(PermissionError):
        catalog.execute("tool:danger")
    assert catalog.execute("tool:danger", confirmed=True) == "ran"


def test_catalog_resolves_without_selecting_implementation():
    catalog = CapabilityCatalog()
    for model_id in ("m1", "m2"):
        catalog.register(
            CapabilitySpec(
                id=f"specialist:vision:{model_id}", kind="specialist",
                name="Vision", description="vision implementation",
                metadata={"capabilities": ["vision"], "model_id": model_id},
            )
        )
    matches = catalog.resolve("vision", kinds={"specialist"})
    assert {item.id for item in matches} == {
        "specialist:vision:m1", "specialist:vision:m2"
    }


def test_engine_capability_has_explicit_execution_boundary():
    from app.core.delegation import DelegationHub

    class Runtime:
        runtime_id = "fake-runtime"
        supported_formats = {"gguf"}
        def health(self): return True

    class Registry:
        def all(self): return [Runtime()]

    class Model:
        id = "m1"
        name = "Model"
        provider = "fake"
        runtime = "fake-runtime"
        cloud = False
        capabilities = ["chat", "vision"]

    class Manager:
        runtime_registry = Registry()
        runtimes = {"fake-runtime": Runtime()}
        def installed(self): return [Model()]
        def get(self, model_id): return Model()

    hub = DelegationHub(Manager(), lambda *a, **k: None, lambda q: [])
    hub.refresh_catalog()
    engine = hub.catalog.get("engine:fake-runtime")
    assert engine.input_schema["properties"]["operation"]["enum"] == ["health"]
    assert hub.catalog.execute("engine:fake-runtime", operation="health") == {
        "runtime_id": "fake-runtime", "operation": "health", "healthy": True,
    }
    hub.model_manager.runtimes = {}
    hub.model_manager.runtime_registry = type(
        "EmptyRegistry", (), {"all": lambda self: []}
    )()
    hub.refresh_catalog()
    assert hub.catalog.maybe_get("engine:fake-runtime") is None


def test_main_ai_resolves_specialists_through_registry(tmp_path):
    from app.core.brain import MainAI
    from app.core.delegation import DelegationHub
    from app.core.model_manager import ModelManager
    from app.core.models import ModelInfo
    from app.core.router import AIRouter

    manager = ModelManager(tmp_path)
    main = ModelInfo("main", "Main", "dummy", "local", status="idle", capabilities=["chat", "reasoning"])
    v1 = ModelInfo("v1", "Vision A", "dummy", "local", status="idle", capabilities=["chat", "vision"])
    v2 = ModelInfo("v2", "Vision B", "dummy", "local", status="idle", capabilities=["chat", "vision"])
    manager.models = {x.id: x for x in (main, v1, v2)}
    hub = DelegationHub(manager, lambda *a, **k: None, lambda q: [])
    brain = MainAI(manager, AIRouter(manager), hub)
    assert [x.id for x in hub.resolve("vision", kinds={"specialist"})] == [
        "specialist:vision:v1", "specialist:vision:v2"
    ]
    assert brain._run_specialist(
        __import__("app.core.models", fromlist=["AIRequest"]).AIRequest("describe", []),
        {"capability": "vision", "model_id": "bad-model", "task": "describe"},
    )["status"] == "error"


def test_main_ai_rejects_non_delegable_capabilities(tmp_path):
    from app.core.brain import MainAI
    from app.core.delegation import DelegationHub
    from app.core.model_manager import ModelManager
    from app.core.models import AIRequest, ModelInfo
    from app.core.router import AIRouter

    manager = ModelManager(tmp_path)
    main = ModelInfo("main", "Main", "dummy", "local", status="idle", capabilities=["chat", "reasoning"])
    manager.models = {main.id: main}
    hub = DelegationHub(manager, lambda *a, **k: None, lambda q: [])
    brain = MainAI(manager, AIRouter(manager), hub)
    result = brain._run_specialist(AIRequest("hi", []), {"capability": "chat"})
    assert result["status"] == "error"
    assert "not delegable" in result["text"]
