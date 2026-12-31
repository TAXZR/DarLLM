"""Finding GGUF models on the computer, without loading any."""
import json

import pytest

from app.core.model_system.gguf import InvalidGGUF, read_metadata
from app.core.model_system.gguf_library import ModelFolder, OllamaStore
from app.providers.llama_cpp import LlamaCppProvider
from app.providers.llama_server import LlamaServer
from tiny_gguf import tiny_model, write_gguf

DIGEST = "sha256:" + "a" * 64


def _projector(path, width):
    return write_gguf(path, {"general.architecture": "clip", "clip.vision.projection_dim": width})


def test_the_header_gives_single_values_and_skips_the_vocabulary(tmp_path):
    info = read_metadata(tiny_model(tmp_path / "a.gguf"))
    assert info["llama.context_length"] == 2048 and info["tokenizer.ggml.add_bos_token"] is True
    assert "user" not in info["general.name"] and "tokenizer.ggml.tokens" not in info


@pytest.mark.parametrize("keep", [0, 3, 10, 40, 200, 3000])
def test_a_file_that_ends_early_is_refused(tmp_path, keep):
    path = tiny_model(tmp_path / "a.gguf")
    path.write_bytes(path.read_bytes()[:keep])
    with pytest.raises(InvalidGGUF):
        read_metadata(path)


def test_a_replaced_file_is_read_again(tmp_path):
    path = tiny_model(tmp_path / "a.gguf", context=512)
    assert read_metadata(path)["llama.context_length"] == 512
    tiny_model(path, context=1024, **{"general.size_label": "tiny"})
    assert read_metadata(path)["llama.context_length"] == 1024


def test_the_folder_lists_models_and_nothing_else(tmp_path):
    tiny_model(tmp_path / "مجلد" / "chat.gguf", context=512)
    write_gguf(tmp_path / "lora.gguf", {"general.architecture": "llama", "general.type": "adapter"})
    (tmp_path / "broken.gguf").write_bytes(b"GGUF")
    (tmp_path / "notes.txt").write_text("no")
    model, = ModelFolder(tmp_path).models()
    assert (model.id, model.name, model.context_length) == ("gguf:مجلد/chat", "chat", 512)
    assert model.capabilities == ["chat"]
    assert ModelFolder(tmp_path / "missing").models() == []


def test_embedding_models_are_not_offered_for_chat(tmp_path):
    tiny_model(tmp_path / "vectors.gguf", **{"llama.pooling_type": 1})
    tiny_model(tmp_path / "nomic-embed-text.gguf")
    assert [m.capabilities for m in ModelFolder(tmp_path).models()] == [["embedding"], ["embedding"]]


def test_only_a_projector_made_for_the_model_gives_it_sight(tmp_path):
    tiny_model(tmp_path / "chat.gguf")
    _projector(tmp_path / "mmproj-other.gguf", 64)
    assert ModelFolder(tmp_path).models()[0].projector is None
    right = _projector(tmp_path / "mmproj-right.gguf", 32)
    model, = ModelFolder(tmp_path).models()
    assert model.projector == right and "vision" in model.capabilities


def test_one_strange_or_damaged_model_does_not_take_the_others_away(tmp_path):
    tiny_model(tmp_path / "good.gguf")
    tiny_model(tmp_path / "strange.gguf", parameters="9B")
    for part in (1, 2):
        tiny_model(tmp_path / f"half-0000{part}-of-00002.gguf")
    (tmp_path / "half-00002-of-00002.gguf").write_bytes(b"GGUF")
    provider = LlamaCppProvider(LlamaServer(tmp_path / "none"), [ModelFolder(tmp_path)])
    counts = {name: provider._info(model).metadata["parameters"] for name, model in provider._find().items()}
    assert counts["gguf:good"] == counts["gguf:strange"] > 0 == counts["gguf:half"]


def test_a_model_in_parts_is_one_model_and_needs_them_all(tmp_path):
    for part in (1, 2):
        tiny_model(tmp_path / f"big-0000{part}-of-00002.gguf")
    model, = ModelFolder(tmp_path).models()
    assert model.name == "big" and len(model.files) == 2 and model.path.name == "big-00001-of-00002.gguf"
    model.files[1].unlink()
    assert ModelFolder(tmp_path).models() == []


def _ollama(root, *layers, name=("registry.ollama.ai", "library", "tiny", "1b"), **extra):
    tiny_model(root / "blobs" / DIGEST.replace(":", "-"), **extra)
    manifest = root.joinpath("manifests", *name)
    manifest.parent.mkdir(parents=True, exist_ok=True)
    kinds = [{"mediaType": f"application/vnd.ollama.image.{kind}", "digest": digest} for kind, digest in layers]
    manifest.write_text(json.dumps({"layers": kinds}))


def test_ollama_models_are_found_without_ollama(tmp_path):
    _ollama(tmp_path, ("model", DIGEST), ("license", "sha256:" + "b" * 64))
    model, = OllamaStore(tmp_path).models()
    assert (model.id, model.name, model.same_as) == ("gguf:ollama/tiny:1b", "tiny:1b", "local:tiny:1b")
    _ollama(tmp_path, ("model", DIGEST), name=("hf.co", "someone", "tiny", "q4"))
    assert "hf.co/someone/tiny:q4" in {m.name for m in OllamaStore(tmp_path).models()}


@pytest.mark.parametrize("layers, extra", [
    ([("model", DIGEST), ("adapter", DIGEST)], {}),
    ([("model", DIGEST), ("projector", "sha256:" + "c" * 64)], {}),  # Not downloaded.
    ([("model", "sha256:../../secret")], {}),
    ([("model", DIGEST)], {"llama.vision.block_count": 1}),  # A format only Ollama reads.
    ([], {}),
])
def test_ollama_models_that_the_engine_cannot_run_are_left_to_ollama(tmp_path, layers, extra):
    _ollama(tmp_path, *layers, **extra)
    assert OllamaStore(tmp_path).models() == []


def test_a_damaged_manifest_does_not_hide_the_others(tmp_path):
    _ollama(tmp_path, ("model", DIGEST))
    for name, text in [("a", "{"), ("b", "[]"), ("c", '{"layers": [3]}'), ("d", '{"layers": 5}')]:
        (tmp_path / "manifests" / "registry.ollama.ai" / "library" / "tiny" / name).write_text(text)
    assert [m.name for m in OllamaStore(tmp_path).models()] == ["tiny:1b"]
