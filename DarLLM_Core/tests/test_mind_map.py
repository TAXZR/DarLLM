import base64
import io
from pathlib import Path

import pytest
from PIL import Image

from app.core import mind_map
from app.core_service.server import CoreAPI, CoreAPIRequestError
from app.media import draw
from app.core.turn import Turn


@pytest.mark.parametrize("message", [
    "سوي خريطه ذهنيه للمشروع", "ابي خريطة ذهنية", "الخريطة الذهنية للدرس", "مخطط شجري للفصول", "make a mind map", "a mindmap of Java",
])
def test_a_mind_map_is_recognized(message):
    assert mind_map.wanted(message)


@pytest.mark.parametrize("message", ["ارسم خريطة السعودية", "مخطط بيت دورين", "a map of Riyadh", "وش رايك"])
def test_other_drawings_are_not_mind_maps(message):
    assert not mind_map.wanted(message)


def test_a_change_to_the_last_map_is_explained():
    assert "whole map again" in mind_map.instructions("زد فرع للدفع", "```mindmap\n# مشروع\n- جزء\n```")
    assert mind_map.instructions("زد فرع للدفع", "أهلاً") == ""


@pytest.fixture
def api(tmp_path):
    api = CoreAPI(tmp_path, tmp_path / "data")
    yield api
    api.shutdown()


def test_the_drawing_button_does_not_send_a_mind_map_to_the_picture_model(api, monkeypatch):
    app, seen = api.app, []
    chat = app.new_chat()
    app.conversations.add_message("assistant", "ملخص المشروع", chat)
    monkeypatch.setattr(app, "ensure_chat_model", lambda: "chat")
    monkeypatch.setattr(app, "_fit_prompt", lambda *_: [])
    monkeypatch.setattr(app.file_answers, "draw", lambda *_: pytest.fail("a picture was drawn"))
    monkeypatch.setattr(app.brain, "stream", lambda request: seen.append(request) or iter(["```mindmap\n# مشروع\n```"]))
    assert "".join(app.chat_stream("سوي خريطه ذهنيه للمشروع", mode="image:square", conversation_id=chat))
    assert "```mindmap" in seen[0].metadata["system_context"]
    assert "drawing button" not in seen[0].metadata["system_context"]
    assert [item["content"] for item in seen[0].metadata["chat_messages"]][0] == "ملخص المشروع"


@pytest.mark.parametrize("message, wanted", [
    ("ارسم شعار للمشروع", True), ("ارسم صورة لهالقصه", True), ("ارسم شعار لمشروعي", True), ("draw a logo for the project", True), ("صورة عن هذا الكلام", True),
    ("تيس فوق جبل", False), ("a cat with its kitten", False), ("جمل أبيض وقت الغروب", False),
])
def test_a_wish_about_the_conversation_brings_the_answer_before_it(message, wanted):
    asked = []
    draw.in_english(lambda request: asked.append(request.metadata["chat_messages"][0]["content"]) or iter(["A logo"]),
                    message, Turn(), True, earlier="مشروع تأجير سيارات")
    assert ("تأجير سيارات" in asked[0]) == wanted
    assert not draw.refers_back(message, "")


def test_a_map_is_kept_as_a_file(api):
    out = io.BytesIO()
    Image.new("RGB", (4, 4)).save(out, "PNG")
    image = base64.b64encode(out.getvalue()).decode()
    kept = api.dispatch({"method": "keep_picture", "params": {"image": image, "title": 'مشروع: "سيارات"/..'}})
    assert kept["name"] == "مشروع سيارات.png"
    assert api.dispatch({"method": "attachment_preview", "params": {"path": kept["path"]}})["kind"] == "image"
    for bad in ("", "x", base64.b64encode(b"not a picture").decode()):
        with pytest.raises(CoreAPIRequestError):
            api.dispatch({"method": "keep_picture", "params": {"image": bad, "title": "x"}})


def test_only_the_last_map_is_kept_and_a_restart_forgets_it(api):
    out = io.BytesIO()
    Image.new("RGB", (4, 4)).save(out, "PNG")
    keep = lambda title: Path(api.app.file_answers.keep_picture(out.getvalue(), title)["path"])  # noqa: E731
    first, second = keep("one"), keep("two")
    assert not first.exists() and second.is_file()
    api.app.file_answers.forget_picture()
    assert not second.exists()
