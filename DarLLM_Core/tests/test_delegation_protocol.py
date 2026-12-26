

def test_agent_kind_parses_plan_payload():
    from app.core.delegation_protocol import DelegationProtocol

    request = DelegationProtocol.parse('{"kind":"agent","target":"plan","arguments":{"steps":[]}}')
    assert request is not None
    assert request.kind == "agent"
    assert request.target == "plan"


def test_agent_protocol_normalizes_supported_plan_locations():
    import json

    from app.core.delegation_protocol import DelegationProtocol

    plans = [
        {"goal": "nested arguments", "steps": [{"id": "a"}]},
        {"goal": "legacy top-level", "steps": [{"id": "b"}]},
    ]
    envelopes = [
        {"kind": "agent", "target": "plan", "arguments": plans[0]},
        {"kind": "agent", "target": "plan", "plan": plans[0]},
        {"kind": "agent", **plans[1]},
    ]

    for envelope, expected in zip(envelopes, [plans[0], plans[0], plans[1]]):
        request = DelegationProtocol.parse(json.dumps(envelope))
        assert request is not None
        assert request.kind == "agent"
        assert request.target == "plan"
        assert request.arguments == expected
def test_clean_keeps_domain_kind_and_type():
    from app.core.delegation_protocol import DelegationProtocol
    for value in ('{"kind":"invoice","target":"local"}', '{"type":"reading","value":3}'):
        assert DelegationProtocol.clean(value) == value


def test_reordered_and_split_envelopes_are_private():
    from app.core.delegation_protocol import DelegationProtocol as Protocol
    raw = '{"arguments":{"value":"test"},"target":"example","kind":"tool"}'
    for envelope in (raw, "<darllm-delegate>" + raw + "</darllm-delegate>"):
        parts = list(Protocol.stream_parts(iter(envelope)))
        assert parts == [("directive", envelope)]
        assert Protocol.parse(envelope).target == "example"
    assert Protocol.clean('{"target":"example","kind":"tool"') == ""
    assert "".join(chunk for _, chunk in Protocol.stream_parts(iter("ok <darllm-delegate>" + raw + "</darllm-delegate>."))) == "ok ."

def test_inline_marker_suffix_and_malformed_marker():
    from app.core.delegation_protocol import DelegationProtocol as protocol
    for value, expected in [("x <", "x <"), ("x <darllm-delegate attr>hidden", "x ")]:
        visible = "".join(text for mode, text in protocol.stream_parts(iter(value)) if mode == "visible")
        assert visible == expected
        assert visible.strip() == protocol.clean(value)


def test_nonstream_envelope_size_limit():
    from app.core.delegation_protocol import DelegationProtocol as protocol
    value = '{"kind":"skill","target":"demo","reason":"' + "a" * protocol.MAX_ENVELOPE + '"}'
    assert protocol.parse(value) is None
    assert protocol.clean(value) == ""
