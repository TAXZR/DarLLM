import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.capabilities.catalog import CapabilitySpec


class FakeModel:
    def __init__(self, model_id, capabilities, runtime=None):
        self.id = model_id
        self.capabilities = capabilities
        self.name = model_id
        self.provider = "fake-provider"
        self.runtime = runtime


class FakeRuntime:
    runtime_id = "fake-runtime"
    supported_formats = frozenset({"gguf"})

    def can_handle(self, model):
        return str(getattr(model, "runtime", "")) == self.runtime_id


class FakeRuntimeRegistry:
    def __init__(self, runtimes):
        self._runtimes = runtimes

    def all(self):
        return list(self._runtimes)


class FakeManager:
    def __init__(self, models):
        self.models = {model.id: model for model in models}
        self.runtime_registry = FakeRuntimeRegistry([FakeRuntime()])

    def installed(self):
        return list(self.models.values())

    def get(self, model_id):
        return self.models[model_id]


class FakeSkill:
    id = "calculator"
    name = "Calculator"
    description = "Arithmetic"
    permission = "safe"
    input_schema = {"type": "object", "required": ["expression"]}
    output_schema = {"type": "object"}


class FakeHub:
    pass


# Import lazily so this script can run without the optional GUI stack.
from app.core.delegation import DelegationHub


def main():
    calls = []
    manager = FakeManager([
        FakeModel("m1", ["chat", "vision"], runtime="fake-runtime"),
        FakeModel("m2", ["chat", "vision"]),
    ])
    hub = DelegationHub(
        manager,
        lambda skill_id, arguments=None, confirmed=False: calls.append((skill_id, arguments, confirmed)) or {"ok": True},
        lambda query: [],
        lambda: [FakeSkill()],
    )
    hub.refresh_catalog()
    specialists = hub.specialist_models("vision")
    assert {m.id for m in specialists} == {"m1", "m2"}
    catalog_ids = {spec.id for spec in hub.catalog.by_kind("specialist")}
    assert catalog_ids == {"specialist:vision:m1", "specialist:vision:m2"}
    engine = hub.catalog.get("engine:fake-runtime")
    assert engine.metadata["supported_formats"] == ["gguf"]
    assert "vision" in engine.metadata["capabilities"]
    assert hub.catalog.get("skill:calculator").input_schema["required"] == ["expression"]
    assert hub.execute_skill("calculator", {"expression": "2+2"}) == {"ok": True}
    assert calls == [("calculator", {"expression": "2+2"}, False)]

    def confirmed_executor(**kwargs):
        return kwargs.get("value")

    hub.catalog.register(
        CapabilitySpec(
            id="test:confirm", kind="tool", name="Confirm", description="Confirmation gate.",
            input_schema={"type": "object", "required": ["value"], "properties": {"value": {"type": "string"}}},
            permission="confirm",
        ),
        confirmed_executor,
    )
    try:
        hub.catalog.execute("test:confirm", value="blocked")
    except PermissionError:
        pass
    else:
        raise AssertionError("Confirmation gate was bypassed")
    assert hub.catalog.execute("test:confirm", confirmed=True, value="allowed") == "allowed"

    manager.models.pop("m2")
    hub.refresh_catalog()
    assert hub.specialist_models("vision")[0].id == "m1"
    assert all(spec.metadata.get("model_id") != "m2" for spec in hub.catalog.by_kind("specialist"))
    print("CAPABILITY_REGISTRY_OK")


if __name__ == "__main__":
    main()

