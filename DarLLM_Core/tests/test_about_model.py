"""What the model is told about itself, and how that reaches people who had an earlier version."""
from pathlib import Path

import pytest

from app.core.about_model import about
from app.core.models import ModelInfo
from app.core.prompt_manager import is_former_prompt
from app.core.turn import Turn
from app.core_service.server import CoreAPI

CORE = Path(__file__).resolve().parents[1]
SHIPPED = CORE / "app" / "resources" / "base_prompt.md"
OLD = CORE / "tests" / "data"


def model(name="m • Local", **known):
    return ModelInfo(id="m", name=name, provider="p", kind="chat", capabilities=["chat"], metadata=known)


@pytest.mark.parametrize("known, said", [
    ({"title": "Gemma 4", "maker": "Google", "parameters": 4_540_000_000}, "Gemma 4 from Google, and it has about 4.5 billion parameters."),
    ({"parameters": 752_000_000}, "is m, and it has about 752 million parameters."),
    ({"parameter_size": "9.7B"}, "is m, and it has about 9.7B parameters."),
    ({"parameters": 0}, "is m. Tell"),
])
def test_it_says_only_what_is_known(known, said):
    assert said in about(model(**known))


def test_the_model_is_told_with_every_message(tmp_path, monkeypatch):
    app = CoreAPI(CORE, data_dir=tmp_path).app
    app.model_manager.models["m"] = model(maker="Us", parameters=7 * 10**9)
    monkeypatch.setattr(app, "ensure_chat_model", lambda: "m")
    request = app._begin_turn("hi", None, "auto", app.new_chat(), False, Turn())
    assert "The model behind you is m from Us, and it has about 7.0 billion parameters." in request.metadata["system_context"]


def test_both_copies_of_the_prompt_are_the_same_and_new():
    copy = CORE / "data" / "prompts" / "base_prompt.md"
    assert SHIPPED.read_text(encoding="utf-8") == copy.read_text(encoding="utf-8")
    assert not is_former_prompt(SHIPPED)  # Only the hashes of older ones belong in _FORMER.


@pytest.mark.parametrize("ending", ["\n", "\r\n"])
@pytest.mark.parametrize("name", ["former_base_prompt.md", "former_base_prompt_1.0.0.md"])
def test_an_untouched_old_prompt_is_replaced_and_a_changed_one_stays(tmp_path, ending, name):
    place = tmp_path / "data" / "prompts" / "base_prompt.md"
    place.parent.mkdir(parents=True)
    old = (OLD / name).read_bytes().replace(b"\r\n", b"\n").replace(b"\n", ending.encode())
    place.write_bytes(old)
    CoreAPI(CORE, data_dir=tmp_path).shutdown()
    assert place.read_text(encoding="utf-8") == SHIPPED.read_text(encoding="utf-8")
    place.write_bytes(old + b"My own rule.")
    CoreAPI(CORE, data_dir=tmp_path).shutdown()
    assert place.read_bytes() == old + b"My own rule."
