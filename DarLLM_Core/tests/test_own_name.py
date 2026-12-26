import json
from pathlib import Path

import pytest

from app.core.own_name import INSTRUCTIONS, instructions

# The phone's core is tested with the same messages: DarLLM_App/src-tauri/src/phone/prompt.rs.
MESSAGES = json.loads((Path(__file__).parent / "data" / "own_name.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("message", MESSAGES["asked"])
def test_a_question_about_the_name_brings_its_meaning(message):
    assert instructions(message) == INSTRUCTIONS


@pytest.mark.parametrize("message", MESSAGES["other"])
def test_other_messages_do_not(message):
    assert instructions(message) == ""
