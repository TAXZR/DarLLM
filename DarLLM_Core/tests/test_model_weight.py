"""Whether the chat model is too heavy for the device, also a file that the user added."""
from pathlib import Path

import pytest
from tiny_gguf import tiny_model, write_gguf

from app.core.model_offers import ModelOffers
from app.core.model_system.catalog import GB, load_catalog
from app.core.model_system.gguf import read_metadata
from app.core.model_system.gguf_library import LocalModel, ModelFolder
from app.core.orchestrator import Orchestrator
from app.core_service.server import CoreAPI
from app.services.device_specs import DeviceSpecs

CORE = Path(__file__).resolve().parents[1]
GIB = 1024**3


def offers(tmp_path, device: DeviceSpecs | None):
    made = ModelOffers(tmp_path / "models", tmp_path / "no-engine", tmp_path / "data", lambda: None)
    if device:
        made.allow(True)
        made._specs = device
    return made


def added(tmp_path, gigabytes: float, *, experts=False, **more) -> LocalModel:
    """A file of the user, as large as asked. The disk only holds its header."""
    extra = {"llama.expert_count": 100, "llama.expert_used_count": 2, "llama.expert_feed_forward_length": 1200} if experts else {}
    path = write_gguf(tmp_path / "models" / "mine.gguf", {
        "general.architecture": "llama", "llama.block_count": 40, "llama.embedding_length": 4096,
        "llama.attention.head_count": 32, "llama.attention.head_count_kv": 4, "llama.context_length": 8192, **extra, **more,
    })
    with path.open("r+b") as stream:
        stream.truncate(int(gigabytes * GB))
    [model] = ModelFolder(tmp_path / "models").models()
    return model


NO_CARD, CARD = DeviceSpecs(16 * GIB, None, 0), DeviceSpecs(16 * GIB, "Card", 16 * GIB)


@pytest.mark.parametrize("size, device, state", [
    (3, NO_CARD, "fine"),
    (9, NO_CARD, "slow"),  # It has the memory, but the processor needs all of it for each word.
    (16, NO_CARD, "too_big"),
    (9, CARD, "fine"),
    (40, CARD, "too_big"),
    (3, None, "fine"),
    (16, None, "maybe"),
])
def test_a_file_of_the_user_is_weighed(tmp_path, size, device, state):
    said = offers(tmp_path, device).weigh(added(tmp_path, size))
    assert (said["state"], said["model_id"]) == (state, "gguf:mine")
    # The file, what it remembers of 8192 words, and 0.7 GB to work with.
    assert said["memory"] == pytest.approx(size * GB + 40 * 2 * 4 * 128 * 2 * 8192 + 0.7 * GB, rel=0.01)
    assert (said["room"] is None) == (device is None)


def test_a_mixture_of_experts_is_not_called_slow(tmp_path):
    assert offers(tmp_path, NO_CARD).weigh(added(tmp_path, 9, experts=True))["state"] == "fine"


def test_a_header_with_nothing_in_it_only_counts_the_file(tmp_path):
    model = added(tmp_path, 9, **{"llama.block_count": 0})
    assert offers(tmp_path, NO_CARD).weigh(model)["state"] == "fine"
    assert offers(tmp_path, DeviceSpecs(8 * GIB, None, 0)).weigh(model)["state"] == "too_big"


def test_a_model_of_the_list_uses_what_was_measured(tmp_path):
    known = next(model for model in load_catalog() if model.id == "qwen3.6-27b")
    path = tiny_model(tmp_path / "x.gguf")
    for model_id in (known.model_id, f"gguf:ollama/{known.ollama}"):
        said = offers(tmp_path, NO_CARD).weigh(LocalModel(model_id, "x", path, "models-folder", (path,)))
        assert (said["state"], said["memory"]) == ("too_big", known.memory)


def test_lists_in_a_header_are_only_given_when_asked(tmp_path):
    path = write_gguf(tmp_path / "a.gguf", {"general.architecture": "llama", "llama.attention.head_count_kv": [4, 0, 4]})
    for _ in range(2):  # From the file, and then from memory.
        assert "llama.attention.head_count_kv" not in read_metadata(path)
        assert read_metadata(path, lists=True)["llama.attention.head_count_kv"] == [4, 0, 4]


def test_core_weighs_the_model_that_answers(tmp_path, monkeypatch):
    engine = tmp_path / "engines" / "llama.cpp"
    engine.mkdir(parents=True)
    for name in ("llama-server", "llama-server.exe"):
        (engine / name).write_bytes(b"")
    monkeypatch.setenv("DARLLM_ENGINES_DIR", str(tmp_path / "engines"))
    monkeypatch.setenv("DARLLM_MODELS_DIR", str(tmp_path / "models"))
    monkeypatch.setenv("OLLAMA_MODELS", str(tmp_path / "none"))
    monkeypatch.setenv("DARLLM_LOCAL_RUNTIME_URL", "http://127.0.0.1:1")
    app = Orchestrator(CORE, data_dir=tmp_path / "data")
    try:
        app.start()
        weigh = lambda: CoreAPI.METHODS["model_weight"](type("Api", (), {"app": app})(), {})["weight"]
        assert weigh() is None  # No model.
        added(tmp_path, 16)
        app.refresh_models()
        app.set_main_model("gguf:mine")
        assert weigh()["state"] == "maybe"
        app.model_offers.allow(True)
        app.model_offers._specs = NO_CARD
        assert weigh()["state"] == "too_big"
    finally:
        app.shutdown()
