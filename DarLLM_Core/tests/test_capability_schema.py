import pytest

from app.core.capabilities.catalog import CapabilityCatalog, CapabilitySpec
from app.core.capabilities.schema import SchemaValidationError, coerce_arguments, validate
from app.core.delegation import DelegationHub


def test_schema_coercion_is_generic():
    schema = {
        "type": "object",
        "required": ["value"],
        "properties": {"value": {"type": "integer"}},
    }
    assert coerce_arguments({"value": "42"}, schema) == {"value": 42}
    assert coerce_arguments({"payload": "42"}, schema) == {"value": 42}


def test_schema_validation_rejects_bad_value():
    schema = {"type": "object", "required": ["value"], "properties": {"value": {"type": "integer"}}}
    with pytest.raises(SchemaValidationError):
        validate({"value": "bad"}, schema)


class DummyMM:
    runtimes = {}

    class RR:
        @staticmethod
        def all():
            return []

    runtime_registry = RR()

    @staticmethod
    def installed():
        return []


def test_delegation_uses_registered_schema():
    catalog = CapabilityCatalog()
    schema = {"type": "object", "required": ["value"], "properties": {"value": {"type": "integer"}}}
    catalog.register(CapabilitySpec(
        id="skill:generic", kind="skill", name="Generic", description="generic",
        input_schema=schema, metadata={"skill_id": "generic"},
    ), executor=lambda **kwargs: kwargs)
    hub = DelegationHub(DummyMM(), lambda *args, **kwargs: None, lambda q: [], lambda: [], None, catalog)
    assert hub.prepare_skill_arguments("generic", {"payload": "42"}) == {"value": 42}

