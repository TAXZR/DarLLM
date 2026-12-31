"""Pictures, recordings and speech: how their engines and models arrive, are chosen, run and stop."""
import hashlib
import io
import json
import sys
import threading
import time
import wave
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from app.core.attachment_text import FROM_RECORDING, read_files, with_files
from app.core.errors import ModelBusy
from app.core.file_types import UnreadableFile
from app.core.model_system.catalog import GB, CatalogFile
from app.core.models import ModelInfo
from app.core.turn import Turn, TurnStopped
from app.core_service.server import CoreAPI, failure
from app.media import draw, engines, listen, programs, speak
from app.media.catalog import KINDS, Engine, MediaModel, MediaProblem, Part, load
from app.media.speech_text import MAX_LETTERS, language, number, pieces
from app.media.store import MediaModels
from app.services.device_specs import DeviceSpecs
from test_model_offers import finish, site  # noqa: F401 (a fixture)

WEAK, STRONG = DeviceSpecs(8 * GB, None, 0), DeviceSpecs(32 * GB, "Any card", 16 * GB)


def pack(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return out.getvalue()


@pytest.fixture
def shop(site, tmp_path):  # noqa: F811
    """A small list with its own site: two models that draw and share a file, and one that listens."""

    def put(name, content):
        site.files[f"/{name}"] = content
        return CatalogFile(f"http://127.0.0.1:{site.server_port}/{name}", len(content), hashlib.sha256(content).hexdigest())

    def model(model_id, kind, files, **more):
        return MediaModel(model_id, kind, model_id.title(), "Us", "وصف", "MIT", "https://example.com", GB, files, **more)

    def engine(name):
        archive = put(f"{name}.zip", pack({"bin/run.exe": b"program", "bin/more.dll": b"library", "bin/other.exe": b"not needed"}))
        return Engine(name, "run.exe", (Part(archive, ("bin/run.exe", "bin/*.dll")),))

    shared = put("shared", b"s" * 5000)
    media = MediaModels(tmp_path / "Models" / "media", tmp_path / "Engines", tmp_path / "Data")
    media.engines = {kind: engine(kind) for kind in (*KINDS, "editing")}
    media.models = media.downloads.catalog = (
        model("big", "images", (("encoder", shared), ("model", put("big", b"b" * 9000))), gpu=6 * GB, side=1024, edits=True),
        model("small", "images", (("encoder", shared), ("model", put("small", b"m" * 100))), english=True),
        model("ear", "listening", (("model.bin", put("ear", b"e" * 100)),)),
        model("voice", "voices", (("voice.bin", put("voice", b"v" * 100)),)),
    )
    media.downloads.waits = (0, 0)
    yield media
    media.downloads.pause()


def bring(shop, model_id):
    shop.download(model_id)
    job = finish(shop.downloads)
    assert job.state == "done", job
    return job


# The list


def test_every_model_in_the_real_list_can_be_downloaded_safely():
    made, models = load()
    assert set(made) - {"editing"} == set(KINDS) == {model.kind for model in models}
    files = [file for model in models for _, file in model.files] + [part.file for engine in made.values() for part in engine.parts]
    for file in files:
        assert file.url.startswith("https://") and len(file.sha256) == 64 and int(file.sha256, 16) and file.size > 0
        assert "/resolve/main/" not in file.url  # A file that can change would no longer fit its SHA-256.
    for model in models:
        names = [name for name, _ in model.files]
        assert len(set(names)) == len(names) and all(Path(name).name == name and name.isascii() for name in names)
        assert model.license_url.startswith("https://")
        # Every file that the arguments name is there.
        assert {item for item in model.arguments if item.endswith((".gguf", ".safetensors"))} <= set(names)
    assert len({model.id for model in models}) == len(models)


def test_every_device_gets_a_suggestion_for_each_kind(tmp_path):
    media = MediaModels(tmp_path / "m", tmp_path / "e", tmp_path)
    for device in (WEAK, STRONG, DeviceSpecs(4 * GB, None, 0)):
        items = media.listing(device)["models"]
        assert [item["kind"] for item in items if item["best"]] == list(KINDS)
        assert all(model.memory <= device.ram * 0.75 for model in media.models if model.id in {item["id"] for item in items})
    # Without the user's permission to read the specs, nothing is claimed.
    items = media.listing(None)["models"]
    assert len(items) == len(media.models) and not any(item["best"] or item["fast"] for item in items)


def test_a_card_decides_which_drawing_model_is_suggested(tmp_path):
    media = MediaModels(tmp_path / "m", tmp_path / "e", tmp_path)
    best = {device: next(item["id"] for item in media.listing(device)["models"] if item["best"]) for device in (WEAK, STRONG)}
    assert best == {WEAK: "sdxs-512", STRONG: "z-image-turbo"}


# Downloads


def test_the_first_model_brings_its_engine_and_the_next_does_not(shop, site):  # noqa: F811
    assert shop.status() == {"images": None, "listening": None, "voices": None}
    big, small = shop.models[:2]
    job = bring(shop, "big")
    assert job.done == job.total == big.size + shop.engines["images"].size
    place = shop.engines_dir / "images"
    assert {path.name for path in place.iterdir()} == {"run.exe", "more.dll", "VERSION"}
    assert not list(shop.engines_dir.rglob("*.part")) and not (shop.engines_dir / "downloads").exists()
    # The second one shares a file with the first, so only the rest is fetched.
    before = len(site.ranges)
    job = bring(shop, "small")
    assert job.done == job.total == small.size
    assert len(site.ranges) == before + 1
    shop.remove("big")
    assert (shop.models_dir / "small" / "encoder").read_bytes() == b"s" * 5000


def test_a_cut_download_goes_on_with_engine_and_model(shop, site):  # noqa: F811
    site.cuts, site.hold = [50], threading.Event()
    shop.download("ear")
    deadline = time.monotonic() + 10
    while shop.downloads.job.done < 50 and time.monotonic() < deadline:
        time.sleep(0.01)
    with pytest.raises(ModelBusy):
        shop.download("voice")
    with pytest.raises(ModelBusy):
        shop.remove("ear")
    site.hold.set()
    shop.downloads.pause()
    assert shop.downloads.job.state == "paused"
    site.hold = None
    bring(shop, "ear")
    assert shop.status()["listening"] == "Ear"


def test_a_damaged_engine_is_not_installed(shop, site):  # noqa: F811
    name = next(name for name in site.files if name == "/listening.zip")
    site.files[name] = b"x" * len(site.files[name])
    shop.download("ear")
    assert (finish(shop.downloads).state, shop.downloads.job.error) == ("failed", "download_damaged")
    assert not (shop.engines_dir / "listening").exists() and shop.current("listening") is None


def test_an_archive_cannot_write_outside_the_folder_of_the_engine(tmp_path):
    archive = tmp_path / "a.zip"
    archive.write_bytes(pack({"../../evil.dll": b"x", "run.exe": b"y"}))
    engine = Engine("e", "run.exe", (Part(CatalogFile("https://x", 1, "0" * 64), ("*.dll", "run.exe")),))
    engines.install(tmp_path / "Engines", engine, [archive])
    assert {path.name for path in (tmp_path / "Engines").rglob("*") if path.is_file()} == {"evil.dll", "run.exe", "VERSION"}
    assert not (tmp_path / "evil.dll").exists() and engines.is_current(tmp_path / "Engines", engine)


def test_a_new_version_of_the_engine_replaces_the_old_one_whole(shop, tmp_path):
    old = shop.engines_dir / "voices"
    old.mkdir(parents=True)
    for name in ("run.exe", "gone.dll"):
        (old / name).write_bytes(b"old")
    (old / "VERSION").write_text("old")
    bring(shop, "voice")
    assert (old / "run.exe").read_bytes() == b"program" and not (old / "gone.dll").exists()


def test_the_strongest_model_works_until_the_user_chooses_another(shop):
    bring(shop, "small")
    bring(shop, "big")
    assert shop.current("images").id == "big"
    shop.choose("small")
    assert shop.current("images").id == "small"
    with pytest.raises(KeyError):
        shop.choose("ear")  # It is not here.
    shop.remove("small")
    assert shop.current("images").id == "big"


def test_a_model_that_works_cannot_be_removed(shop):
    bring(shop, "ear")
    model = shop.current("listening")
    with shop.use(model), pytest.raises(ModelBusy):
        shop.remove("ear")
    shop.remove("ear")
    assert not (shop.models_dir / "ear").exists()
    with pytest.raises(MediaProblem), shop.use(model):
        pass


# Programs


def test_a_program_reports_each_line_and_gets_its_input(tmp_path):
    lines = []
    code, said = programs.run(
        [sys.executable, "-c", "import sys;d=sys.stdin.read();print('a\\rb\\n'+d);sys.exit(3)"],
        tmp_path, Turn(), engine=tmp_path, text=b"hello", on_line=lines.append,
    )
    assert (code, lines, said) == (3, ["a", "b", "hello"], "a\nb\nhello")


def test_a_stop_ends_the_program_at_once(tmp_path):
    turn = Turn()
    started = time.monotonic()
    with pytest.raises(TurnStopped):
        programs.run([sys.executable, "-c", "import time;print('up',flush=True);time.sleep(60)"], tmp_path, turn,
                     engine=tmp_path, on_line=lambda _: turn.stop())
    assert time.monotonic() - started < 15


# Drawing


class Drawer:
    """Stands in for the engine: writes a picture, or fails on the graphics card."""

    def __init__(self, card_works=True, colors=("red", "blue")):
        self.commands, self.card_works, self.colors = [], card_works, colors

    def __call__(self, command, folder, turn, *, engine, on_line=None, text=b""):
        command = [str(part) for part in command]
        self.commands.append(command)
        for line in ("|==> | 5/298 - 7.71GB/s", "[I] sampling started: x", "|=> | 1/4 -  90.14s/it - ETA 04:30"):
            on_line(line)
        if "--backend" not in command and not self.card_works:
            return 1, "vk::DeviceLostError"
        image = Image.new("RGB", (64, 64), self.colors[0])
        image.putpixel((0, 0), Image.new("RGB", (1, 1), self.colors[1]).getpixel((0, 0)))
        image.save(command[command.index("-o") + 1])
        return 0, ""


@pytest.fixture
def api(tmp_path, shop, monkeypatch):
    api = CoreAPI(Path(__file__).resolve().parents[1], data_dir=tmp_path / "Data")
    api.app.media = shop
    api.app.file_reader.listener.models = shop
    monkeypatch.setattr(draw, "_has_card", lambda program: True)
    yield api
    api.shutdown()


def ask(api, message, mode="image", attachments=(), conversation=None):
    params = {"session_id": "s", "message": message, "mode": mode, "attachments": list(attachments)}
    stream = api.dispatch({"method": "chat_stream", "params": params})
    reports = []
    stream.turn.on_report = reports.append
    return "".join(stream), reports


def test_a_picture_is_the_answer_and_stays_in_the_conversation(api, shop, monkeypatch):
    engine = Drawer()
    monkeypatch.setattr(draw, "run", engine)
    bring(shop, "big")
    text, reports = ask(api, "ارسم قطة", "image:wide")  # No chat model is installed, and none is needed.
    assert text == "تفضل الصورة."
    assert {"stage": "draw", "done": 1, "total": 4} in reports and not any(item["total"] == 298 for item in reports)
    [file] = reports[-1]["files"]
    [command] = engine.commands
    assert command[-2:] == ["-p", "ارسم قطة"] and command[command.index("-W") + 1:][:3:2] == ["1280", "768"]
    assert "--disable-image-metadata" in command
    messages = api.dispatch({"method": "current_chat", "params": {"session_id": "s"}})["conversation"]["messages"]
    assert [item["role"] for item in messages] == ["user", "assistant"]
    assert messages[1]["files"] == [{"name": "image.png", "path": file["path"]}]
    assert api.app.attachment_preview(file["path"])["kind"] == "image"


def test_ollama_gives_its_memory_to_the_picture(api, shop, monkeypatch):
    monkeypatch.setattr(draw, "run", Drawer())
    monkeypatch.setattr(api.app.brain, "resolve_main_model", lambda: "local:big")
    monkeypatch.setitem(api.app.model_manager.models, "local:big", ModelInfo("local:big", "big", "local-runtime", "chat"))
    freed = []
    monkeypatch.setattr(api.app.local_runtime, "unload", freed.append)
    bring(shop, "big")
    assert ask(api, "a cat")[0] == "تفضل الصورة."
    assert freed == ["local:big"]


def test_the_processor_draws_when_the_card_fails(api, shop, monkeypatch):
    engine = Drawer(card_works=False)
    monkeypatch.setattr(draw, "run", engine)
    bring(shop, "big")
    assert ask(api, "cat")[0]
    first, second = engine.commands
    assert "--backend" not in first and first[first.index("-W") + 1] == "1024"
    assert second[second.index("--backend") + 1] == "cpu" and second[second.index("-W") + 1] == "512"


def test_a_picture_of_one_color_is_a_failure(api, shop, monkeypatch):
    monkeypatch.setattr(draw, "run", Drawer(colors=("black", "black")))
    bring(shop, "big")
    with pytest.raises(MediaProblem) as caught:
        ask(api, "cat")
    assert failure(caught.value) == (409, {"code": "image_failed", "error": str(caught.value)})


def test_a_picture_can_be_changed_by_a_model_that_knows_how(api, shop, monkeypatch):
    engine = Drawer()
    monkeypatch.setattr(draw, "run", engine)
    attached = api.app.path_policy.workspace / "attachments" / "قطة.png"
    attached.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (800, 400), "white").save(attached)
    bring(shop, "small")
    with pytest.raises(MediaProblem) as caught:
        ask(api, "make it black", attachments=[str(attached)])
    assert caught.value.code == "image_no_edit"
    bring(shop, "big")
    ask(api, "خلها سوداء", attachments=[str(attached)])
    [command] = engine.commands
    width, height = (int(command[command.index(name) + 1]) for name in ("-W", "-H"))
    assert "-r" in command and 1.8 < width / height < 2.2


def test_an_arabic_wish_is_translated_when_a_chat_model_is_here(api, shop, monkeypatch):
    engine = Drawer()
    monkeypatch.setattr(draw, "run", engine)
    monkeypatch.setattr(api.app.brain, "resolve_main_model", lambda: "chat")
    monkeypatch.setattr(api.app.router, "run_stream", lambda request, model: iter(["A camel in ", "the desert."]))
    bring(shop, "big")
    ask(api, "جمل في الصحراء")
    ask(api, "a camel")
    assert [command[-1] for command in engine.commands] == ["A camel in the desert.", "a camel"]


def test_what_cannot_be_drawn_is_said_before_anything_is_stored(api, shop):
    note = api.app.path_policy.workspace / "a.txt"
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text("x")
    codes = []
    for ready, message, files in (("", "cat", []), ("small", "قطة", []), ("", "cat", [str(note)])):
        if ready:
            bring(shop, ready)
        with pytest.raises(MediaProblem) as caught:
            ask(api, message, attachments=files)
        codes.append(caught.value.code)
    assert codes == ["no_image_model", "image_english", "image_files"]
    assert not api.dispatch({"method": "current_chat", "params": {"session_id": "s"}})["conversation"]["messages"]


def test_the_chat_model_translates_for_a_model_that_knows_only_english():
    asked = []

    def model(request):
        asked.append(request.metadata["chat_messages"][-1]["content"])
        yield "A white cat\n"
        yield "on a chair."

    def broken(request):
        raise RuntimeError("The engine is closed.")

    assert draw.in_english(model, "قطة بيضاء على كرسي", Turn(), True) == "A white cat on a chair."
    assert draw.in_english(lambda _: iter([" "]), "قطة", Turn(), False) == "قطة"
    assert draw.in_english(broken, "قطة", Turn(), False) == "قطة"
    with pytest.raises(MediaProblem):
        draw.in_english(broken, "قطة", Turn(), True)
    assert asked == ["قطة بيضاء على كرسي"]


def test_stopping_a_picture_leaves_the_question_and_no_answer(api, shop, monkeypatch):
    def slow(command, folder, turn, **_):
        turn.stop()
        turn.check()

    monkeypatch.setattr(draw, "run", slow)
    bring(shop, "big")
    assert ask(api, "cat")[0] == ""
    messages = api.dispatch({"method": "current_chat", "params": {"session_id": "s"}})["conversation"]["messages"]
    assert [item["role"] for item in messages] == ["user"]


# Listening


def hear(segments):
    def run(command, folder, turn, *, engine, on_line=None, text=b""):
        assert all(str(part).isascii() for part in command[1:])  # whisper-cli.exe cannot open other names.
        on_line("whisper_print_progress_callback: progress =  40%")
        spoken = [{"text": words, "offsets": {"from": begin * 1000}} for begin, words in segments]
        (folder / "out.json").write_text(json.dumps({"transcription": spoken}, ensure_ascii=False), encoding="utf-8")
        return 0, ""
    return run


def test_a_recording_is_written_down_once_and_shown(api, shop, monkeypatch):
    monkeypatch.setattr(listen, "decode", lambda path, target, engine, turn: target.write_bytes(b"RIFF"))
    monkeypatch.setattr(listen, "run", hear([(0, " أهلا"), (10, "وسهلا"), (12, "وسهلا"), (40, "المنتج رقم 12"), (3700, "انتهى")]))
    path = api.app.path_policy.workspace / "رسالة.opus"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"OggS")
    [without] = read_files([path], lambda item: api.app.file_reader.read(item, Turn()))
    assert "models screen" in without["problem"]
    assert api.app.attachment_preview(str(path)) == {"kind": "none", "problem": "recording"}
    bring(shop, "ear")
    turn, reports = Turn(), []
    turn.on_report = reports.append
    text = api.app.file_reader.read(path, turn)
    assert text == f"{FROM_RECORDING}\n[0:00] أهلا وسهلا\n[0:40] المنتج رقم 12\n[1:01:40] انتهى"
    assert [item["done"] for item in reports] == [0, 40]
    monkeypatch.setattr(listen, "run", None)  # A second question does not listen again.
    assert api.app.file_reader.read(path, Turn()) == text
    assert api.app.attachment_preview(str(path)) == {"kind": "text", "text": text}
    assert "can mishear" in with_files("وش قال؟", [{"name": path.name, "text": text, "problem": ""}])


def test_a_recording_that_cannot_be_opened_or_is_silent_says_so(shop, tmp_path, monkeypatch):
    bring(shop, "ear")
    path = tmp_path / "a.mp3"
    path.write_bytes(b"not sound")
    monkeypatch.setattr(listen, "run", hear([(0, " ... ")]))
    with pytest.raises(UnreadableFile) as caught:  # The real decoder, which has no library here.
        listen.Listener(shop).write_down(path, Turn())
    assert caught.value.code == "damaged"
    monkeypatch.setattr(listen, "decode", lambda path, target, engine, turn: target.write_bytes(b"RIFF"))
    with pytest.raises(UnreadableFile) as caught:
        listen.Listener(shop).write_down(path, Turn())
    assert caught.value.code == "empty"
    assert [path.name for path in (shop.models_dir / "ear").iterdir()] == ["model.bin"]


# Reading aloud


def test_an_answer_becomes_words_to_say():
    said = pieces(
        "## العنوان\n**عندي** 12 كتاب و3 أقلام بـ ٤٥٫٥ ريال 😀\n```python\nprint('سر')\n```\n"
        "| اسم | سعر |\n|---|---|\n| تفاح | 1,250 |\n[الرابط](https://example.com/a) https://x.com\nIt has 25 apples."
    )
    assert said == [
        "العنوان. عندي اثنا عشر كتاب وثلاثة أقلام بـ خمسة وأربعين فاصلة خمسة ريال. اسم, سعر. تفاح, ألف ومئتين وخمسين. الرابط.",
        "It has 25 apples.",
    ]
    assert [language(piece) for piece in said] == ["ar", "en"]
    assert pieces("```\ncode only\n```\n---\n***") == []


@pytest.mark.parametrize(("value", "words"), [
    (0, "صفر"), (11, "أحد عشر"), (21, "واحد وعشرين"), (200, "مئتين"), (305, "ثلاثمئة وخمسة"), (2026, "ألفين وستة وعشرين"),
    (11_000, "أحد عشر ألف"), (3_000_001, "ثلاثة ملايين وواحد"), (2 * 10**9, "مليارين"),
])
def test_numbers_are_said_in_arabic(value, words):
    assert number(value) == words


def test_long_text_is_cut_into_short_pieces_and_nothing_is_lost():
    sentence = "كلمة " * 200 + "نهاية. " + "x" * 700
    said = pieces(sentence)
    assert len(said) > 4 and all(len(piece) <= MAX_LETTERS + 1 for piece in said)
    assert sum(piece.count("كلمة") for piece in said) == 200 and sum(piece.count("x") for piece in said) == 700


def test_each_piece_is_a_sound_and_the_reply_counts_them(api, shop, monkeypatch):
    jobs = []

    def run(command, folder, turn, *, engine, text):
        jobs.append(json.loads(text))
        with wave.open(str(command[-1]), "wb") as output:
            output.setparams((1, 2, 44100, 0, "NONE", ""))
            output.writeframes(b"\0\0" * 10)
        return 0, ""

    monkeypatch.setattr(speak, "run", run)

    def call(**params):
        return api.dispatch({"method": "speak", "params": params})

    with pytest.raises(MediaProblem) as caught:
        call(text="هلا")
    assert caught.value.code == "no_voice_model"
    bring(shop, "voice")
    (shop.engines_dir / "voices" / "sherpa-onnx-c-api.dll").touch()
    reply = call(text="هلا\nHello there my friend", part=1)
    assert reply["parts"] == 2 and reply["audio"].startswith("UklGR")
    assert (jobs[0]["text"], jobs[0]["lang"]) == ("Hello there my friend.", "en")
    for text, part, kind in (("هلا", 5, "invalid_request"), ("هلا", True, "invalid_request"), ("---", 0, "nothing_to_say")):
        with pytest.raises(Exception) as caught:
            call(text=text, part=part)
        assert failure(caught.value)[1]["code"] == kind


def test_media_calls_check_what_they_get(api):
    for method in ("download_media", "discard_media", "remove_media", "choose_media"):
        with pytest.raises(ValueError):
            api.dispatch({"method": method, "params": {"model_id": 5}})
        with pytest.raises(KeyError):
            api.dispatch({"method": method, "params": {"model_id": "nothing"}})
    assert api.dispatch({"method": "media_status"}) == {kind: None for kind in KINDS}
    assert len(api.dispatch({"method": "media_list"})["models"]) == 4


@pytest.mark.parametrize("size, side, expected", [
    ((1280, 768), 1024, (1280, 768)),
    ((1024, 1024), 1024, (1024, 1024)),
    ((1000, 3000), 1024, (704, 1408)),
])
def test_a_changed_picture_keeps_its_proportions(size, side, expected):
    assert draw._size("square", side, size) == expected


@pytest.mark.parametrize("size", [(4032, 3024), (1080, 1920), (1920, 1080), (850, 600)])
@pytest.mark.parametrize("side", [512, 1024])
def test_a_photo_is_not_stretched(size, side):
    width, height = draw._size("square", side, size)
    assert width % 64 == height % 64 == 0
    assert abs(width / height / (size[0] / size[1]) - 1) < 0.05


def test_words_that_small_models_get_wrong_are_explained():
    assert draw.picture_words("ارسم لي جمل أبيض والناقة عند البر") == {"جمل": "camel", "والناقه": "female camel", "البر": "the desert"}
    assert draw.picture_words("طيارة ورقية وطيارة") == {"طياره ورقيه": "kite", "وطياره": "airplane"}
    assert draw.picture_words("a white cat") == {}


def test_the_chat_model_is_told_whether_a_picture_is_changed():
    asked = []
    draw.in_english(lambda request: asked.append(request.metadata["system_context"]) or iter(["Make the camel black"]),
                    "خل الجمل أسود", Turn(), True, change=True)
    assert "changes pictures" in asked[0] and "الجمل = camel" in asked[0]


def test_a_prompt_cannot_name_files_for_the_engine(api, shop, monkeypatch):
    seen = []
    drawer = Drawer()

    def look(command, *rest, **more):
        seen.append([str(part) for part in command])
        return drawer(command, *rest, **more)

    monkeypatch.setattr(draw, "run", look)
    bring(shop, "small")
    ask(api, r"a cat <lora:\\server\share\x:1> <lo<lora:a:1>ra:C:/x:1> <LORA:y:1> by the sea <lora:z")
    [command] = seen
    prompt = command[command.index("-p") + 1]
    assert "lora" not in prompt.lower() and "cat" in prompt and "by the sea" in prompt
    folder = Path(command[command.index("--lora-model-dir") + 1])
    assert folder.is_absolute() and folder.name == "no-loras"
