from app.core.agent_service import AgentService


def test_service_enforces_max_steps():
    service = AgentService(max_steps=1)
    try:
        service.parse_plan({"steps": [
            {"id": "a", "action": "tool", "target": "x"},
            {"id": "b", "action": "tool", "target": "y"},
        ]})
    except ValueError as exc:
        assert "maximum step count" in str(exc)
    else:
        raise AssertionError("expected max-step validation")


def test_service_rejects_unknown_step_reference():
    service = AgentService()
    try:
        service.prepare_plan({"steps": [
            {"id": "a", "action": "tool", "target": "x", "arguments": {"value": "$step:nope.result"}}
        ]})
    except ValueError as exc:
        assert "Unknown step result reference" in str(exc)
    else:
        raise AssertionError("expected unknown reference validation")


def test_service_rejects_reference_without_dependency():
    service = AgentService()
    try:
        service.prepare_plan({"steps": [
            {"id": "b", "action": "tool", "target": "use", "arguments": {"value": "$step:a.result"}},
            {"id": "a", "action": "tool", "target": "produce"},
        ]})
    except ValueError as exc:
        assert "does not declare it in depends_on" in str(exc)
    else:
        raise AssertionError("expected dependency/reference validation")


def test_service_rejects_self_reference():
    service = AgentService()
    try:
        service.prepare_plan({"steps": [
            {"id": "a", "action": "tool", "target": "use", "arguments": {"value": "$step:a.result"}},
        ]})
    except ValueError as exc:
        assert "cannot reference its own result" in str(exc)
    else:
        raise AssertionError("expected self-reference validation")


def test_service_accepts_reference_with_dependency():
    service = AgentService()
    plan = service.prepare_plan({"steps": [
        {"id": "a", "action": "tool", "target": "produce"},
        {"id": "b", "action": "tool", "target": "use", "depends_on": ["a"], "arguments": {"value": "$step:a.result"}},
    ]})
    assert service.referenced_steps(plan) == {"a"}


def test_service_collects_nested_references():
    service = AgentService()
    plan = service.prepare_plan({"steps": [
        {"id": "a", "action": "tool", "target": "x"},
        {"id": "b", "action": "tool", "target": "y", "depends_on": ["a"], "arguments": {"payload": ["$step:a.result"]}},
    ]})
    assert service.referenced_steps(plan) == {"a"}
