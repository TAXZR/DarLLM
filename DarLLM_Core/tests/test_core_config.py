import pytest

from app.core.config import CoreConfig


@pytest.mark.parametrize("value", ["nan", "inf", "-inf", "3601"])
def test_core_config_rejects_nonfinite_and_unbounded_timeouts(value, monkeypatch):
    monkeypatch.setenv("DARLLM_RUNTIME_STREAM_TIMEOUT", value)
    with pytest.raises(ValueError, match="finite"):
        CoreConfig.from_env()


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("DARLLM_CORE_PORT", "65536"),
        ("DARLLM_MAX_SESSIONS", "257"),
        ("DARLLM_CONTEXT_MAX_CHARS", "1000001"),
    ],
)
def test_core_config_rejects_unbounded_integer_limits(name, value, monkeypatch):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match="between"):
        CoreConfig.from_env()


def test_core_config_accepts_default_resource_limits():
    config = CoreConfig.from_env()
    assert config.max_sessions == 16
    assert config.log_max_bytes == 10_000_000
