"""Changing files: PDFs, pictures, videos and recordings, by a button or by words."""
import io
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter

from app.core.attachment_preview import preview
from app.core.errors import NoChatModel
from app.core.pdf_engine import PDFEngine
from app.core.pdf_text import render_page
from app.core.turn import Turn, TurnStopped
from app.core_service.server import CoreAPI, CoreAPIRequestError
from app.edit import words
from app.edit.service import FileTools
from app.edit.steps import BadStep, EditProblem, check, pages
from app.edit.video import Editor, Tool
from app.media.catalog import Engine, Part
from app.reader.in_box_pictures import for_model
from test_media import pack
from test_model_offers import site  # noqa: F401 (a fixture)

ARABIC = Path(__file__).parent / "data" / "arabic.pdf"
# DarLLM's own FFmpeg, once a video was edited, or the one of this computer.
OWN = Path(__file__).resolve().parents[2] / "Engines" / "ffmpeg" / "ffmpeg.exe"
FFMPEG = str(OWN) if sys.platform == "win32" and OWN.is_file() else shutil.which("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="No FFmpeg here. Edit any video in DarLLM once, or install FFmpeg.")
PROGRAM = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"


def book(path, count, **page):
    """A PDF whose pages can be told apart by their width."""
    writer = PdfWriter()
    for number in range(1, count + 1):
        writer.add_blank_page(100 + number, 200)
    writer.write(path)
    return path


def widths(path):
    return [round(page.mediabox.width) - 100 for page in PdfReader(path).pages]


def photo(path, size=(400, 300), **options):
    image = Image.effect_noise(size, 60).convert("RGB")
    image.putpixel((0, 0), (255, 0, 0))
    image.save(path, **options)
    return path


@pytest.fixture
def tools(tmp_path):
    """The tools, with the FFmpeg of this computer in the place of the downloaded one."""
    engine = Engine("ffmpeg", PROGRAM, ())
    place = tmp_path / "Engines" / "ffmpeg"
    place.mkdir(parents=True)
    (place / "VERSION").touch()
    if not FFMPEG:
        (place / PROGRAM).touch()
    elif sys.platform == "win32":
        try:
            os.link(FFMPEG, place / PROGRAM)
        except OSError:  # Another disk.
            shutil.copyfile(FFMPEG, place / PROGRAM)
    else:
        (place / PROGRAM).write_text(f'#!/bin/sh\nexec "{FFMPEG}" "$@"\n')
    return FileTools(tmp_path / "made", Tool(tmp_path / "Engines", engine))


def run(tools, steps, *paths, turn=None):
    return tools.run(check(steps), [str(path) for path in paths], turn or Turn())


# What may be asked for


def test_only_known_steps_with_sensible_values_reach_the_tools():
    assert check([{"tool": "pages", "pages": "٣، ١-last"}]) == [{"tool": "pages", "pages": "3,1-last"}]
    assert check([{"tool": "video", "start": "1:30", "end": "-0:10", "format": ".MP4"}]) == [
        {"tool": "video", "start": 90.0, "end": -10.0, "format": "mp4"}
    ]
    assert check([{"tool": "video", "start": "1:00:05"}])[0]["start"] == 3605
    assert check([{"tool": "rotate_pages", "turn": "left"}])[0]["turn"] == 270
    for wrong in (
        [], "merge", [{}], [{"tool": "run"}], [{"tool": "pages"}], [{"tool": "pages", "pages": "../x"}],
        [{"tool": "picture"}], [{"tool": "picture", "width": 0}], [{"tool": "picture", "width": True}],
        [{"tool": "picture", "crop": [0.5, 0, 0.5, 1]}], [{"tool": "picture", "crop": "0:1"}],
        [{"tool": "video", "format": "exe"}], [{"tool": "video", "start": "nan"}], [{"tool": "video", "path": "C:/x"}],
        [{"tool": "merge", "files": [0]}], [{"tool": "merge", "files": ["1"]}], [{"tool": "rotate_pages", "turn": 45}],
        [{"tool": "compress", "size_mb": "inf"}], [{"tool": "merge"}] * 5,
    ):
        with pytest.raises(BadStep):
            check(wrong)


def test_pages_can_be_named_in_any_order_and_must_exist():
    assert pages("3,1-2,last", 5) == [2, 0, 1, 4]
    assert pages("last-1", 3) == [2, 1, 0]
    assert pages("4-", 5) == [3, 4]
    with pytest.raises(EditProblem, match="5 صفحات بس.*صفحة 6"):
        pages("2-6", 5)
    with pytest.raises(EditProblem):
        pages(",", 5)


# PDF


def test_pdfs_and_pictures_are_merged_in_the_order_given_and_stay_unchanged(tools, tmp_path):
    first, second = book(tmp_path / "أول.pdf", 2), book(tmp_path / "ثاني.pdf", 1)
    shot = photo(tmp_path / "صورة.png")
    before = [path.read_bytes() for path in (first, second, shot)]
    said, made = run(tools, [{"tool": "merge", "files": [2, 3, 1]}], first, second, shot)
    assert made[0].name == "ثاني - مدموج.pdf" and "4 صفحات" in said
    assert [item for item in widths(made[0]) if item < 100] == [1, 1, 2]
    assert before == [path.read_bytes() for path in (first, second, shot)]
    assert [item.name for item in tools.folder.iterdir()] == [made[0].parent.name]


def test_pages_are_taken_deleted_turned_and_split(tools, tmp_path):
    source = book(tmp_path / "كتاب.pdf", 5)
    assert widths(run(tools, [{"tool": "pages", "pages": "last,2-3"}], source)[1][0]) == [5, 2, 3]
    assert widths(run(tools, [{"tool": "delete_pages", "pages": "1,last"}], source)[1][0]) == [2, 3, 4]
    turned = run(tools, [{"tool": "rotate_pages", "turn": 90, "pages": "2"}], source)[1][0]
    assert [page.rotation for page in PdfReader(turned).pages] == [0, 90, 0, 0, 0]
    parts = run(tools, [{"tool": "split", "every": 2}], source)[1]
    assert [part.name for part in parts] == ["كتاب - صفحات 1-2.pdf", "كتاب - صفحات 3-4.pdf", "كتاب - صفحة 5.pdf"]
    assert [widths(part) for part in parts] == [[1, 2], [3, 4], [5]]
    with pytest.raises(EditProblem):
        run(tools, [{"tool": "delete_pages", "pages": "1-last"}], source)


def test_many_new_files_come_as_one_archive_with_arabic_names(tools, tmp_path):
    said, made = run(tools, [{"tool": "split", "every": 1}], book(tmp_path / "كتاب.pdf", 9))
    assert [path.name for path in made] == ["كتاب.zip"] and "مضغوط واحد" in said
    with zipfile.ZipFile(made[0]) as archive:
        assert len(archive.namelist()) == 9 and "كتاب - صفحة 1.pdf" in archive.namelist()


def test_arabic_text_survives_every_change_to_a_pdf(tools):
    text = PDFEngine().extract_text(ARABIC)["text"]
    for steps in ([{"tool": "merge"}], [{"tool": "rotate_pages", "turn": 180}], [{"tool": "pages", "pages": "1-last"}]):
        assert PDFEngine().extract_text(run(tools, steps, ARABIC)[1][0])["text"] == text


def test_a_password_is_named_as_the_reason_but_a_lock_against_changes_is_no_obstacle(tools, tmp_path):
    for name, password in ("closed.pdf", "secret"), ("locked.pdf", ""):
        writer = PdfWriter(clone_from=book(tmp_path / "plain.pdf", 2))
        writer.encrypt(password, "owner", algorithm="RC4-128")
        writer.write(tmp_path / name)
    for tool in ({"tool": "merge"}, {"tool": "pages", "pages": "1"}, {"tool": "compress"}):
        with pytest.raises(EditProblem, match="كلمة سر"):
            run(tools, [tool], tmp_path / "closed.pdf")
    made = run(tools, [{"tool": "merge"}], tmp_path / "locked.pdf")[1][0]
    assert not PdfReader(made).is_encrypted and widths(made) == [1, 2]
    (tmp_path / "broken.pdf").write_bytes(b"%PDF-1.4 nothing")
    with pytest.raises(EditProblem, match="خربان"):
        run(tools, [{"tool": "merge"}], tmp_path / "broken.pdf")


def test_a_pdf_shrinks_by_its_pictures_and_looks_the_same(tools, tmp_path):
    photo(tmp_path / "large.jpg", (3000, 2000), quality=95)
    source = pdf_of(tmp_path / "large.jpg", tmp_path / "scan.pdf")
    before = render_page(source, 0)[1]
    said, made = run(tools, [{"tool": "compress", "level": "strong"}], source)
    assert made[0].stat().st_size < source.stat().st_size / 3 and "MB" in said
    after = render_page(made[0], 0)[1]
    assert before.size == after.size
    small = [image.convert("L").resize((8, 8), Image.Resampling.BOX) for image in (before, after)]
    assert max(abs(a - b) for a, b in zip(*(image.tobytes() for image in small))) < 8


def pdf_of(source, target):
    Image.open(source).save(target, "PDF", quality=95, resolution=250)
    return target


def test_what_cannot_get_smaller_is_said_and_makes_no_file(tools, tmp_path):
    source = book(tmp_path / "صغير.pdf", 1)
    with pytest.raises(EditProblem, match="ما أقدر أصغره"):
        run(tools, [{"tool": "compress"}], source)
    with pytest.raises(EditProblem, match="أصغر من"):
        run(tools, [{"tool": "compress", "size_mb": 5}], source)
    assert list(tools.folder.iterdir()) == []
    # In a row of steps the ones before it still count.
    said, made = run(tools, [{"tool": "pages", "pages": "1"}, {"tool": "compress"}], source)
    assert len(made) == 1 and "ما أقدر أصغره" in said


def test_pages_become_pictures(tools, tmp_path):
    said, made = run(tools, [{"tool": "to_pictures", "format": "png", "pages": "2,1"}], book(tmp_path / "a.pdf", 3))
    assert [path.name for path in made] == ["a - صفحة 2.png", "a - صفحة 1.png"]
    assert Image.open(made[0]).size == (284, 556)


# Pictures


def test_a_picture_is_turned_cropped_resized_and_converted(tools, tmp_path):
    source = photo(tmp_path / "صورة.png")
    name = run(tools, [{"tool": "picture", "format": "webp"}], source)[1][0]
    assert name.name == "صورة.webp" and Image.open(name).size == (400, 300)
    made = run(tools, [{"tool": "picture", "crop": "1:1", "width": 100}], source)[1][0]
    assert (Image.open(made).size, made.suffix) == ((100, 100), ".png")
    made = run(tools, [{"tool": "picture", "turn": 90, "crop": [0, 0, 0.5, 1]}], source)[1][0]
    assert Image.open(made).size == (150, 400)
    made = run(tools, [{"tool": "picture", "turn": 90}], source)[1][0]
    assert Image.open(made).getpixel((299, 0)) == (255, 0, 0)  # The upper left corner went to the right.


def test_a_photo_stays_upright_and_keeps_its_colors_and_date(tools, tmp_path):
    exif = Image.Exif()
    exif[0x0112], exif[0x0132] = 6, "2026:12:24 10:00:00"
    source = photo(tmp_path / "phone.jpg", exif=exif, icc_profile=b"colors")
    made = Image.open(run(tools, [{"tool": "picture", "format": "png"}], source)[1][0])
    assert made.size == (300, 400) and made.info["icc_profile"] == b"colors"
    assert made.getexif().get(0x0132) == "2026:12:24 10:00:00" and 0x0112 not in made.getexif()


def test_clear_parts_become_white_only_where_a_format_has_none(tools, tmp_path):
    Image.new("RGBA", (50, 50), (0, 0, 0, 0)).save(tmp_path / "logo.png")
    white = Image.open(run(tools, [{"tool": "picture", "format": "jpg"}], tmp_path / "logo.png")[1][0])
    assert white.getpixel((5, 5)) == (255, 255, 255)
    clear = Image.open(run(tools, [{"tool": "picture", "format": "webp"}], tmp_path / "logo.png")[1][0])
    assert clear.convert("RGBA").getpixel((5, 5))[3] == 0


def test_a_moving_picture_keeps_moving(tools, tmp_path):
    frames = [Image.new("RGB", (60, 40), color) for color in ("red", "green", "blue")]
    frames[0].save(tmp_path / "a.gif", save_all=True, append_images=frames[1:], duration=70)
    made = Image.open(run(tools, [{"tool": "picture", "format": "webp", "width": 30}], tmp_path / "a.gif")[1][0])
    assert (made.n_frames, made.size) == (3, (30, 20))


def test_a_picture_meets_the_size_that_was_asked_for(tools, tmp_path):
    made = run(tools, [{"tool": "compress", "size_mb": 0.03}], photo(tmp_path / "a.jpg", (1600, 1200), quality=95))[1][0]
    assert made.stat().st_size <= 30_000


def test_pictures_of_a_phone_can_be_seen_by_the_user_and_by_the_model(tools, tmp_path):
    pi_heif = pytest.importorskip("pi_heif")
    source = Path(__file__).parent / "data" / "phone.heic"
    assert pi_heif.is_supported(str(source))
    assert preview(source, PDFEngine())["kind"] == "image"
    kind, raw = for_model(source)
    assert kind == "jpeg" and Image.open(io.BytesIO(raw)).format == "JPEG"
    assert run(tools, [{"tool": "picture", "format": "jpg"}], source)[1][0].name == "phone.jpg"


def test_a_tiff_with_many_sheets_becomes_a_pdf_with_all_of_them(tools, tmp_path):
    sheets = [Image.new("L", (100, 140), shade) for shade in (0, 100, 200)]
    sheets[0].save(tmp_path / "scan.tiff", save_all=True, append_images=sheets[1:])
    assert len(PdfReader(run(tools, [{"tool": "merge"}], tmp_path / "scan.tiff")[1][0]).pages) == 3


def test_a_file_that_a_tool_does_not_take_is_named(tools, tmp_path):
    (tmp_path / "ملاحظات.txt").write_text("x")
    source = photo(tmp_path / "a.png")
    assert "«ملاحظات.txt»" in run(tools, [{"tool": "picture", "format": "jpg"}], tmp_path / "ملاحظات.txt", source)[0]
    with pytest.raises(EditProblem, match="PDF"):
        run(tools, [{"tool": "split", "every": 1}], source)
    (tmp_path / "bad.png").write_bytes(b"not a picture")
    with pytest.raises(EditProblem, match="bad.png"):
        run(tools, [{"tool": "picture", "format": "jpg"}], tmp_path / "bad.png")


# Videos and recordings


@pytest.fixture
def clip(tmp_path):
    import subprocess

    target = tmp_path / "مقطع.mp4"
    subprocess.run([
        FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=10:d=4", "-f", "lavfi", "-i", "sine=440:d=4",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", target,
    ], check=True)
    return target


def about(tools, path):
    return Editor(tools.tool.folder(Turn()), tools.tool.engine, Turn()).look(path)


@needs_ffmpeg
def test_a_video_is_cut_converted_muted_and_turned(tools, clip):
    made = run(tools, [{"tool": "video", "start": "0:01", "end": "0:02.5"}], clip)[1][0]
    assert made.name == "مقطع - معدل.mp4" and about(tools, made).seconds == pytest.approx(1.5, abs=0.15)
    made = run(tools, [{"tool": "video", "start": "-1", "format": "mp3"}], clip)[1][0]
    found = about(tools, made)
    assert (found.video, found.sound) == ("", "mp3") and found.seconds == pytest.approx(1, abs=0.15)
    assert about(tools, run(tools, [{"tool": "video", "mute": True}], clip)[1][0]).sound == ""
    seen = []
    turn = Turn()
    turn.on_report = lambda report: seen.append(report["stage"])
    made = run(tools, [{"tool": "video", "turn": 90, "height": 120, "format": "gif"}], clip, turn=turn)[1][0]
    assert Image.open(made).size == (120, 160) and "edit_video" in seen


@needs_ffmpeg
def test_a_video_meets_the_size_that_was_asked_for(tools, clip):
    made = run(tools, [{"tool": "compress", "size_mb": 0.09}], clip)[1][0]
    assert made.stat().st_size <= 90_000 and about(tools, made).sound == "aac"
    with pytest.raises(EditProblem, match="حجم أكبر"):
        run(tools, [{"tool": "compress", "size_mb": 0.01}], clip)


@needs_ffmpeg
def test_times_that_make_no_sense_are_explained(tools, clip, tmp_path):
    with pytest.raises(EditProblem, match="0:04"):
        run(tools, [{"tool": "video", "start": "1:00"}], clip)
    with pytest.raises(EditProblem, match="بعد بدايته"):
        run(tools, [{"tool": "video", "start": "0:03", "end": "0:02"}], clip)
    sound = run(tools, [{"tool": "video", "format": "wav"}], clip)[1][0]
    with pytest.raises(EditProblem, match="صوت بس"):
        run(tools, [{"tool": "video", "format": "mp4"}], sound)


@needs_ffmpeg
def test_a_playlist_that_calls_itself_a_video_cannot_open_other_files(tools, clip, tmp_path):
    for number, text in enumerate((
        f"#EXTM3U\n#EXT-X-TARGETDURATION:4\n#EXTINF:4,\nfile://{clip}\n#EXT-X-ENDLIST\n",
        f"ffconcat version 1.0\nfile '{clip}'\n",
    )):
        trick = tmp_path / f"trick{number}.mp4"
        trick.write_text(text, encoding="utf-8")
        with pytest.raises(EditProblem, match="خربان"):
            run(tools, [{"tool": "video", "format": "mp3"}], trick)


@needs_ffmpeg
def test_a_stop_ends_the_work_and_leaves_nothing(tools, clip):
    turn = Turn()
    turn.on_report = lambda report: report["stage"] == "edit_video" and turn.stop()
    with pytest.raises(TurnStopped):
        run(tools, [{"tool": "video", "height": 200}], clip, turn=turn)
    assert list(tools.folder.iterdir()) == []


def test_ffmpeg_arrives_with_the_first_video_and_never_again(site, tmp_path):  # noqa: F811
    import hashlib

    from app.core.model_system.catalog import CatalogFile

    content = pack({"bin/ffmpeg": b"program"})
    site.files["/ffmpeg.whl"] = content
    file = CatalogFile(f"http://127.0.0.1:{site.server_port}/ffmpeg.whl", len(content), hashlib.sha256(content).hexdigest())
    tool = Tool(tmp_path / "Engines", Engine("ffmpeg", "ffmpeg", (Part(file, ("bin/ffmpeg",)),)))
    tool.waits = (0,)
    seen, turn = [], Turn()
    turn.on_report = lambda report: seen.append((report["stage"], report["total"]))
    assert (tool.folder(turn) / "ffmpeg").read_bytes() == b"program"
    assert set(seen) <= {("edit_tool", len(content))}
    assert not (tmp_path / "Engines" / "downloads").exists()
    site.files.clear()
    assert tool.folder(Turn()).is_dir()


def test_a_download_that_fails_is_explained(tmp_path):
    from app.core.model_system.catalog import CatalogFile

    file = CatalogFile("http://127.0.0.1:9/none", 10, "0" * 64)
    tool = Tool(tmp_path / "Engines", Engine("ffmpeg", "ffmpeg", (Part(file, ("x",)),)))
    tool.waits = (0,)
    with pytest.raises(EditProblem, match="النت"):
        tool.folder(Turn())


# By words


@pytest.mark.parametrize("message, order", [
    ("ادمج الملفين", True), ("أبي آخر ١٥ ثانية بس", True), ("convert to webp", True), ("خَلّها مربعة", True),
    ("وش أهم النقاط في الملف؟ طلعها لي", False), ("ترجم الملف وخله مختصر", False), ("شكرا", False), ("ادمج " * 200, False),
])
def test_only_messages_that_look_like_orders_ask_the_model(message, order):
    assert words.may_be_order(message, ["a.pdf"]) is order
    assert not words.may_be_order(message, ["a.txt"]) and not words.may_be_order(message, [])


@pytest.mark.parametrize("message, names, steps", [
    ("ادمجهم", ["a.pdf", "b.jpg"], [{"tool": "merge"}]),
    ("ادمج الملفين في ملف واحد", ["a.pdf", "b.pdf"], [{"tool": "merge"}]),
    ("ادمجهم", ["a.pdf"], []),
    ("اضغطه", ["a.pdf"], [{"tool": "compress"}]),
    ("صغّر حجمه لو سمحت", ["a.mp4"], [{"tool": "compress"}]),
    ("حولها إلى JPG", ["a.heic"], [{"tool": "picture", "format": "jpg"}]),
    ("حول الصور pdf", ["a.heic", "b.png"], [{"tool": "merge"}]),
    ("convert to mp3", ["a.mp4"], [{"tool": "video", "format": "mp3"}]),
    ("حوله png", ["a.pdf"], [{"tool": "to_pictures", "format": "png"}]),
    ("حوله docx", ["a.pdf"], []),
    ("شيل الصوت منه", ["a.mp4"], [{"tool": "video", "mute": True}]),
    ("شيل الصوت", ["a.pdf"], []),
    ("اضغطه تحت 5 ميجا", ["a.pdf"], []),
    ("ادمجهم بس خل الثاني أول", ["a.pdf", "b.pdf"], []),
    ("اضغطه", ["a.txt"], []), ("اضغطه", [], []),
])
def test_clear_orders_need_no_model_and_all_others_do(message, names, steps):
    assert words.clear_order(message, names) == steps


def read(answer, files=("a.pdf (pdf, 3 pages)",)):
    return words.read(lambda request: iter([answer]), "ادمج", list(files), Turn())


def test_what_the_model_writes_is_read_carefully():
    assert read('```json\n[{"tool":"merge"}]\n```') == [{"tool": "merge"}]
    for nonsense in ("[]", "", "Sure!", "[{", '[{"tool":"rm"}]', '[{"tool":"merge","files":[7]}]', '{"tool":"merge"}'):
        assert read(nonsense) == []


# In a conversation


@pytest.fixture
def api(tmp_path, monkeypatch):
    core = CoreAPI(tmp_path / "Core", data_dir=tmp_path / "Data")
    monkeypatch.setattr(core.app, "ensure_chat_model", lambda: "m")
    monkeypatch.setattr(core.app.brain, "resolve_main_model", lambda: "m")
    monkeypatch.setattr(core.app, "discover_if_pending", lambda: None)
    core.folder = core.app.path_policy.workspace / "attachments" / "abc"
    core.folder.mkdir(parents=True)
    core.chat = core.dispatch({"method": "new_chat", "params": {"session_id": "s"}})["conversation_id"]
    return core


def send(api, message, files=(), **more):
    stream = api.chat_stream({
        "session_id": "s", "conversation_id": api.chat, "message": message, "attachments": [str(path) for path in files], **more,
    })
    reports = []
    stream.turn.on_report = reports.append
    return "".join(stream), [item for report in reports for item in report.get("files", [])]


def stored(api):
    found = api.dispatch({"method": "current_chat", "params": {"session_id": "s", "conversation_id": api.chat}})
    return [(item["role"], item["content"], [Path(file["path"]).name for file in item.get("files", [])])
            for item in found["conversation"]["messages"]]


def test_a_button_changes_a_file_without_any_model(api, monkeypatch):
    monkeypatch.setattr(api.app, "ensure_chat_model", lambda: pytest.fail("no model is needed"))
    source = book(api.folder / "كتاب.pdf", 3)
    said, files = send(api, "ابي بس الصفحات 2", [source], mode="edit", steps=[{"tool": "pages", "pages": "2"}])
    assert widths(files[0]["path"]) == [2]
    assert stored(api) == [("user", "ابي بس الصفحات 2", ["كتاب.pdf"]), ("assistant", said, ["كتاب - صفحات مختارة.pdf"])]


def test_a_button_with_wrong_values_or_no_file_is_refused(api):
    source = book(api.folder / "a.pdf", 1)
    for files, steps in ([source], None), ([source], [{"tool": "rm"}]), ([], [{"tool": "merge"}]), ([api.folder / "a.txt"], [{"tool": "merge"}]):
        with pytest.raises(CoreAPIRequestError):
            send(api, "x", files, mode="edit", steps=steps)
    with pytest.raises(PermissionError):
        send(api, "x", ["/etc/a.pdf"], mode="edit", steps=[{"tool": "merge"}])
    assert stored(api) == []


def test_words_change_a_file_and_the_next_order_means_the_new_one(api, monkeypatch):
    answers = [[{"tool": "delete_pages", "pages": "1"}], [{"tool": "rotate_pages", "turn": 90}]]
    asked = []

    def model(request, model_id):
        asked.append(request.message)
        yield json.dumps(answers.pop(0))

    monkeypatch.setattr(api.app.router, "run_stream", model)
    send(api, "احذف أول صفحة", [book(api.folder / "كتاب.pdf", 3)])
    said, files = send(api, "الحين لفه يمين")
    assert "كتاب - معدل.pdf (pdf, 2 pages)" in asked[1]
    assert [page.rotation for page in PdfReader(files[0]["path"]).pages] == [90, 90]


def test_a_reason_is_an_answer_that_stays_in_the_conversation(api):
    said, files = send(api, "x", [book(api.folder / "a.pdf", 2)], mode="edit", steps=[{"tool": "pages", "pages": "9"}])
    assert "صفحتين بس" in said and not files
    assert stored(api)[-1] == ("assistant", said, [])


def test_a_question_about_a_changed_file_still_reads_it(api, monkeypatch):
    target = api.folder / "عربي.pdf"
    shutil.copy(ARABIC, target)
    send(api, "x", [target], mode="edit", steps=[{"tool": "rotate_pages", "turn": 90}])
    seen = []

    def answer(request):
        seen.append(request)
        yield "جواب"

    monkeypatch.setattr(api.app.brain, "stream", answer)
    said, files = send(api, "وش مكتوب فيه؟")
    assert said == "جواب" and not files
    prompt = seen[0].metadata["chat_messages"][-1]["content"]
    assert "عربي - معدل.pdf" in prompt and "٨٧" in prompt
    assert "never say that you did" in seen[0].metadata["system_context"]



def answers(api, monkeypatch):
    """Catch what the chat model is asked."""
    seen = []

    def answer(request):
        seen.append(request)
        yield "جواب"

    monkeypatch.setattr(api.app.brain, "stream", answer)
    return seen


@pytest.mark.parametrize("name", ["درس.mp4", "درس.docx"])
def test_every_kind_of_file_can_be_asked_about_after_an_edit(api, monkeypatch, name):
    changed, other = book(api.folder / "a.pdf", 1), api.folder / name
    other.write_bytes(b"x")
    send(api, "x", [changed, other], mode="edit", steps=[{"tool": "rotate_pages", "turn": 90, "files": [1]}])
    api.app.conversations.add_message("assistant", "تم", api.chat, files=[api.app.file_answers.stored(other)])
    monkeypatch.setattr(api.app.file_reader, "read", lambda path, turn: f"نص {path.name}")
    seen = answers(api, monkeypatch)
    send(api, "وش يقول؟")
    assert f"نص {name}" in seen[0].metadata["chat_messages"][-1]["content"]


def test_thanks_do_not_make_it_listen_to_a_recording(api, monkeypatch):
    clip = api.folder / "درس.mp4"
    clip.write_bytes(b"x")
    api.app.conversations.add_message("assistant", "تم", api.chat, files=[api.app.file_answers.stored(clip)])
    monkeypatch.setattr(api.app.file_reader, "read", lambda path, turn: pytest.fail("nobody asked about it"))
    seen = answers(api, monkeypatch)
    send(api, "شكراً، يعطيك العافية!")
    assert seen[0].metadata["chat_messages"][-1]["content"] == "شكراً، يعطيك العافية!"


def test_a_stop_while_a_file_is_read_keeps_the_message_and_the_file(api, monkeypatch):
    clip = api.folder / "درس.mp4"
    clip.write_bytes(b"x")

    def stopped(path, turn):
        raise TurnStopped()

    monkeypatch.setattr(api.app.file_reader, "read", stopped)
    assert send(api, "وش يقول؟", [clip]) == ("", [])
    assert stored(api) == [("user", "وش يقول؟", ["درس.mp4"])]
    monkeypatch.setattr(api.app.file_reader, "read", lambda path, turn: "أهلا وسهلا")
    seen = answers(api, monkeypatch)
    send(api, "كمل")
    assert "أهلا وسهلا" in seen[0].metadata["chat_messages"][-1]["content"]


@pytest.mark.parametrize("sees", [True, False])
def test_a_question_that_follows_still_sees_the_picture(api, monkeypatch, sees):
    picture = photo(api.folder / "قطة.png")
    model = type("Model", (), {"capabilities": ["chat", *(["vision"] if sees else [])]})
    monkeypatch.setattr(api.app, "main_model", lambda: model)
    seen = answers(api, monkeypatch)
    send(api, "وش هذا؟", [picture])
    for question in ("وش لونه؟", "شكرا", "وش وراه؟", "وعمره؟"):
        send(api, question)
    follow = [str(picture)] if sees else []
    assert [request.attachments for request in seen] == [[str(picture)], follow, [], follow, []]


def test_a_clear_order_works_before_any_chat_model_is_installed(api, monkeypatch):
    def missing():
        raise NoChatModel("none")

    monkeypatch.setattr(api.app, "ensure_chat_model", missing)
    picture = photo(api.folder / "قطة.png")
    said, files = send(api, "حولها webp", [picture])
    assert Path(files[0]["path"]).suffix == ".webp"
    with pytest.raises(NoChatModel):
        send(api, "وش هذا؟", [picture])


def test_a_number_of_pages_is_never_guessed():
    from app.edit.steps import _pages

    assert _pages(" 3 , 5 - 7 ") == "3,5-7" and _pages("٣ – ٥، last") == "3-5,last" and _pages([1, "4-"]) == "1,4-"
    for wrong in ("3 5", "1 last", "1last", "1-2-3", "-", "--1"):
        with pytest.raises(BadStep):
            _pages(wrong)


def test_a_cut_of_a_file_without_a_known_length_goes_to_its_end():
    from app.edit.video import _span

    assert _span(0, {"start": 5.0}) == (5.0, 5.0)
    assert _span(0, {"start": 5.0, "end": 9.0}) == (5.0, 9.0)
    for wrong in ({"start": 9.0, "end": 5.0}, {"start": -3.0}, {"end": -3.0}):
        with pytest.raises(EditProblem):
            _span(0, wrong)


@needs_ffmpeg
def test_a_recording_without_a_length_is_cut_from_a_point_on(tools, clip, tmp_path):
    raw = tmp_path / "stream.webm"
    subprocess.run([FFMPEG, "-v", "error", "-i", clip, "-c:v", "libvpx", "-an", "-f", "webm", "-live", "1", raw], check=True)
    assert about(tools, raw).seconds == 0
    made = run(tools, [{"tool": "video", "start": "0:01", "format": "mp4"}], raw)[1][0]
    assert about(tools, made).seconds == pytest.approx(3, abs=0.3)


def test_a_picture_for_print_does_not_keep_the_profile_of_its_ink(tools, tmp_path):
    source = tmp_path / "print.jpg"
    Image.new("CMYK", (40, 40), (0, 200, 200, 0)).save(source, icc_profile=b"ink")
    for form in ("png", "tiff", "jpg"):
        made = run(tools, [{"tool": "picture", "format": form, "width": 20}], source)[1][0]
        with Image.open(made) as image:
            assert image.mode == "RGB" and not image.info.get("icc_profile"), form
