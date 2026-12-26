from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _no_models_of_this_computer(tmp_path_factory, monkeypatch):
    """Tests must not find the engine or the models that the user installed."""
    nothing = tmp_path_factory.mktemp("nothing")
    monkeypatch.setenv("DARLLM_ENGINES_DIR", str(nothing / "engines"))
    monkeypatch.setenv("DARLLM_MODELS_DIR", str(nothing / "models"))
    monkeypatch.setenv("OLLAMA_MODELS", str(nothing / "ollama"))
