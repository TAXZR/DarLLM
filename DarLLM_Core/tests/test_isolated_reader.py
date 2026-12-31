"""Files from elsewhere are opened in a program that reaches nothing else (app/reader).

What Windows must refuse is also tried outside the box, where it has to work.
Otherwise a mistake in the attempt would look like a wall.
"""
from __future__ import annotations

import ast
import json
import os
import socket
import subprocess
import sys
import threading
import wave
from array import array
from pathlib import Path

import pytest

from app.core.file_text import read_text
from app.core.file_types import UnreadableFile
from app.core.image_manager import ImageManager
from app.core.pdf_engine import PDFEngine
from app.core.turn import Turn, TurnStopped
from app.core_service.server import CoreAPI, failure
from app.edit.boxed import count
from app.edit.steps import EditProblem
from app.reader import box, client
from app.reader.client import ask
from app.reader.pdf_files import PdfFiles
from app.reader.pictures import for_drawing, for_model
from app.reader.sound import _copy_sound, decode

DATA = Path(__file__).parent / "data"
CORE = Path(__file__).resolve().parents[1]
MB = 1 << 20
only_windows = pytest.mark.skipif(os.name != "nt", reason="Only Windows has the wall.")


@pytest.fixture
def api(tmp_path):
    return CoreAPI(CORE, data_dir=tmp_path)


def text_of(path):
    return ask("text", [path], limit=100_000, languages=str(path.parent))


def inside(code, files=(), text=b"", **limits):
    """Run Python code in the box, where ``files`` are its arguments."""
    python, programs = client.python_command()
    with box.Box(files, programs=programs) as place:
        return place.run([*python, "-c", code, *place.files], Turn(), text=text, **{"memory": 512 * MB, "quiet": 30, **limits})


def outside(code, *arguments):
    python, _ = client.python_command()
    done = subprocess.run([*python, "-c", code, *arguments], capture_output=True, timeout=30)
    return done.returncode, done.stdout.decode(errors="replace") + done.stderr.decode(errors="replace")


# Everywhere


def test_core_itself_does_not_load_what_opens_files(tmp_path):
    code = """
import sys
from pathlib import Path
from app.core_service.server import CoreAPI
api = CoreAPI(Path.cwd(), data_dir=Path(sys.argv[1]))
api.dispatch({"method": "health", "params": {}})
print(sorted(set(sys.modules) & {"PIL", "pypdfium2", "pypdfium2_raw", "pypdf", "pi_heif", "tesserocr", "app.core.libarchive", "app.core.office_text"}))
"""
    done = subprocess.run([sys.executable, "-c", code, str(tmp_path)], cwd=CORE, capture_output=True, text=True, timeout=60)
    assert done.stdout.strip().splitlines()[-1:] == ["[]"], done.stderr


@pytest.mark.parametrize("name", ["arabic.pdf"])
def test_arabic_reads_the_same_inside_and_outside(name):
    here = read_text(DATA / name, PDFEngine(), 100_000)
    assert text_of(DATA / name) == here
    assert sum("\u0600" <= letter <= "\u06ff" for letter in here) > 50
    assert PdfFiles().extract_text(DATA / name) == PDFEngine().extract_text(DATA / name)


def test_an_archive_and_a_photo_of_a_phone_are_read_inside():
    if os.name == "nt" or __import__("app.core.libarchive").core.libarchive.library():
        assert "واجب" in text_of(DATA / "arabic.7z")
    assert ask("preview", [DATA / "arabic.7z"], page=0)["kind"] in {"text", "none"}
    assert ask("preview", [DATA / "phone.heic"], page=0)["image"].startswith("data:image/jpeg;base64,")


def test_a_scan_is_read_inside():
    languages = CORE.parent / "Engines" / "tesseract"
    if not (languages / "ara.traineddata").is_file():
        pytest.skip("The language files are not here.")
    turn, seen = Turn(), []
    turn.on_report = seen.append
    text = ask("text", [DATA / "scan.pdf"], turn=turn, folders=[languages], limit=100_000, languages=str(languages))
    assert "(read from a picture)" in text and seen[-1]["stage"] == "scan"


def test_the_program_gets_none_of_the_secrets_of_core(monkeypatch):
    monkeypatch.setenv("DARLLM_CORE_TOKEN", "secret" * 8)
    monkeypatch.setenv("GITHUB_TOKEN", "secret")
    code, said = inside("import os, json; print(json.dumps(dict(os.environ)))")
    assert code == 0 and "secret" not in said and "DARLLM" not in said
    allowed = {"PATH", "SYSTEMDRIVE", "SYSTEMROOT", "TEMP", "TMP", "WINDIR", "LOCALAPPDATA", "LANG", "HOME", "TMPDIR", "LC_CTYPE"}
    assert {name.upper() for name in json.loads(said)} <= allowed


def broken_reader(monkeypatch, code):
    command, programs = client.python_command()
    monkeypatch.setattr(client, "python_command", lambda: ([*command, "-c", code], programs))


def test_core_goes_on_after_a_file_that_breaks_the_reader(api, monkeypatch):
    place = api.app.path_policy.workspace / "attachments" / "1"
    place.mkdir(parents=True)
    book = place / "كتاب.pdf"
    book.write_bytes((DATA / "arabic.pdf").read_bytes())
    with monkeypatch.context() as patch:
        broken_reader(patch, "import os; os.abort()")
        assert api.app.attachment_preview(str(book)) == {"kind": "none", "problem": "reader_crashed"}
        turn, told = Turn(), []
        turn.on_report = told.append
        with pytest.raises(UnreadableFile, match="DarLLM itself is fine"):
            api.app.file_reader.read(book, turn)
        assert told[-1]["unread"] == {"name": "كتاب.pdf", "code": "reader_crashed"}
        with pytest.raises(EditProblem, match="DarLLM شغال عادي"):
            count(book, Turn())
        with pytest.raises(UnreadableFile) as caught:
            for_model(DATA / "phone.heic")
        assert failure(caught.value) == (422, {"code": "reader_crashed", "error": str(caught.value)})
    assert api.dispatch({"method": "health", "params": {}})
    assert api.app.attachment_preview(str(book))["kind"] == "pages"
    assert api.app.file_reader.read(book, Turn()) == read_text(DATA / "arabic.pdf", PDFEngine(), 100_000)


def test_a_reader_that_hangs_or_eats_the_memory_is_ended():
    with pytest.raises(UnreadableFile) as caught:
        inside("import time; print('here', flush=True); time.sleep(60)", quiet=1)
    assert caught.value.code == "reader_slow"
    with pytest.raises(UnreadableFile) as caught:
        inside("import time\nwhile True: print('busy', flush=True); time.sleep(.1)", quiet=10, longest=1)
    assert caught.value.code == "reader_slow"
    code, said = inside("kept = [bytearray(50 << 20) for _ in range(40)]")
    assert code and "MemoryError" in said


def test_a_file_that_needs_too_much_memory_is_told_so(monkeypatch, tmp_path):
    broken_reader(monkeypatch, """open('answer.json', 'w').write('{"error": "memory"}')""")
    with pytest.raises(UnreadableFile) as caught:
        text_of(DATA / "arabic.pdf")
    assert caught.value.code == "reader_memory"
    # What Core reads into its own memory has a limit too.
    with box.Box() as place:
        (place.folder / "big").write_bytes(b"x" * 11)
        assert place.made("big", 11)
        with pytest.raises(UnreadableFile) as caught:
            place.made("big", 10)
    assert caught.value.code == "reader_memory"


def test_a_stop_of_the_user_ends_the_reader():
    turn = Turn()
    threading.Timer(0.5, turn.stop).start()
    python, programs = client.python_command()
    with box.Box(programs=programs) as place, pytest.raises(TurnStopped):
        place.run([*python, "-c", "import time; time.sleep(60)"], turn, memory=512 * MB, quiet=60)


@pytest.mark.parametrize("answer", ["[]", "{", '{"error": "unknown"}', "nothing"])
def test_an_answer_that_makes_no_sense_is_an_error_and_not_a_result(monkeypatch, answer):
    write = "" if answer == "nothing" else f"open('answer.json', 'w').write({answer!r})"
    broken_reader(monkeypatch, write)
    with pytest.raises((UnreadableFile, RuntimeError)):
        text_of(DATA / "arabic.pdf")


@pytest.mark.skipif(os.name == "nt", reason="A program in the box cannot make this link on Windows.")
def test_a_link_is_not_taken_for_a_file_that_was_made(tmp_path):
    with box.Box() as place:
        (place.folder / "0.pdf").symlink_to(DATA / "arabic.pdf")
        for name in ("0.pdf", "../0.pdf", "missing", ".."):
            with pytest.raises(UnreadableFile):
                place.made(name)


def test_nothing_is_left_of_a_job():
    with box.Box([DATA / "arabic.pdf"]) as place:
        (place.folder / "sub").mkdir()
    assert not place.folder.exists()


def test_only_the_usual_kinds_of_pictures_are_opened(tmp_path):
    from PIL import Image

    path = tmp_path / "data" / "workspace" / "x.png"
    path.parent.mkdir(parents=True)
    Image.new("RGB", (5, 5)).save(path, "PCX")
    with pytest.raises(UnreadableFile):
        ImageManager(tmp_path).inspect(path)
    Image.new("RGB", (5, 4)).save(path)
    assert ImageManager(tmp_path).inspect(path)["height"] == 4


def test_no_module_of_core_imports_what_opens_files():
    """Also not later, within a function, where the test above does not see it."""
    # What runs in the box, and what it imports there.
    boxed = {
        "app/reader/tasks.py", "app/reader/worker.py", "app/reader/in_box_pictures.py", "app/edit/pdf.py", "app/edit/picture.py",
        "app/core/attachment_preview.py", "app/core/file_text.py", "app/core/pdf_engine.py", "app/core/pdf_text.py",
        "app/core/ocr.py", "app/core/archive_text.py", "app/core/office_text.py", "app/core/libarchive.py", "app/core/image_kinds.py",
    }
    closed = {"PIL", "pypdfium2", "pypdfium2_raw", "pypdf", "pi_heif", "tesserocr"} | {
        name.removesuffix(".py").replace("/", ".") for name in boxed
    }
    for path in sorted((CORE / "app").rglob("*.py")):
        name = path.relative_to(CORE).as_posix()
        if name in boxed:
            continue
        for node in ast.walk(ast.parse(path.read_bytes())):
            found = []
            if isinstance(node, ast.Import):
                found = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                found = [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]
            for module in found:
                assert not {module, module.split(".")[0]} & closed, f"{name} imports {module}"


def test_a_cut_off_picture_is_called_damaged_and_a_huge_one_too_large(tmp_path):
    from PIL import Image

    whole = tmp_path / "whole.jpg"
    Image.effect_noise((400, 300), 60).convert("RGB").save(whole)
    cut = tmp_path / "cut.jpg"
    cut.write_bytes(whole.read_bytes()[:4000])
    for run in (lambda: for_model(cut), lambda: for_drawing(cut, tmp_path / "x.png", 512, Turn())):
        with pytest.raises(UnreadableFile) as caught:
            run()
        assert failure(caught.value)[1]["code"] == "picture_unreadable"
    huge = tmp_path / "huge.png"
    Image.new("1", (20000, 7000)).save(huge)
    with pytest.raises(UnreadableFile) as caught:
        for_model(huge)
    assert failure(caught.value)[1]["code"] == "picture_too_large"


def test_a_drawing_starts_from_dots_and_not_from_a_file_of_the_reader(tmp_path):
    from PIL import Image

    source = tmp_path / "a.png"
    Image.new("RGB", (60, 40), (10, 20, 30)).save(source)
    assert for_drawing(source, tmp_path / "b.png", 30, Turn()) == (30, 20)
    with Image.open(tmp_path / "b.png") as made:
        assert (made.format, made.size, made.convert("RGB").getpixel((29, 19))) == ("PNG", (30, 20), (10, 20, 30))


def answers(result, **made):
    write = "".join(f"open({name!r}, 'wb').write({content!r});" for name, content in made.items())
    return f"import json; {write} open('answer.json', 'w').write(json.dumps({{'result': {result!r}}}))"


def test_a_reader_that_was_taken_over_cannot_name_other_files(tmp_path, monkeypatch):
    from PIL import Image

    path = tmp_path / "data" / "workspace" / "x.png"
    path.parent.mkdir(parents=True)
    Image.new("RGB", (5, 5)).save(path)
    secret = tmp_path / "conversations.json"
    secret.write_text("سر", encoding="utf-8")
    images = ImageManager(tmp_path)
    about = {"format": "PNG", "width": 5, "height": 5, "mode": "RGB", "frames": 1, "animated": False}
    broken_reader(monkeypatch, answers({**about, "path": str(secret), "name": "../../x", "id": "x", "more": 1}))
    record = images.ingest(path)
    assert Path(record["path"]).read_bytes() == path.read_bytes() and record["name"] == "x.png" and "more" not in record
    monkeypatch.undo()
    broken_reader(monkeypatch, answers({"path": str(secret)}))
    with pytest.raises(UnreadableFile):
        images.inspect(path)


def test_what_goes_to_the_engines_is_looked_at_first(tmp_path, monkeypatch):
    path = DATA / "phone.heic"
    with monkeypatch.context() as patch:
        broken_reader(patch, answers("png", picture=b"GIF89a"))
        with pytest.raises(UnreadableFile):
            for_model(path)
    with monkeypatch.context() as patch:
        broken_reader(patch, answers([4, 4], dots=b"too few"))
        with pytest.raises(UnreadableFile):
            for_drawing(path, tmp_path / "x.png", 512, Turn())
    with box.Box() as place:
        (place.folder / "big").write_bytes(b"x" * 100)
        with pytest.raises(UnreadableFile):
            place.made("big", 99)


def test_a_file_that_fills_the_disk_is_stopped(monkeypatch):
    from types import SimpleNamespace

    free = iter([10 << 30])
    monkeypatch.setattr(box.shutil, "disk_usage", lambda _: SimpleNamespace(free=next(free, 1 << 20)))
    with pytest.raises(UnreadableFile) as caught:
        inside("import time; time.sleep(60)")
    assert caught.value.code == "reader_disk"


def test_a_real_recording_becomes_plain_sound(tmp_path):
    """With the library of the engine, where it is: Windows has its own test for the rest."""
    from ctypes.util import find_library

    if os.name == "nt" or not find_library("sndfile"):
        pytest.skip("libsndfile is not here.")
    engine = tmp_path / "engine"
    engine.mkdir()
    library = next(Path(folder) / name for folder in ("/usr/lib/x86_64-linux-gnu", "/usr/lib/aarch64-linux-gnu", "/usr/lib64", "/usr/lib")
                   for name in ("libsndfile.so.1", "libsndfile.so") if (Path(folder) / name).exists())
    (engine / "libsndfile.so").symlink_to(library)
    source = tmp_path / "تسجيل.wav"
    with wave.open(str(source), "wb") as made:
        made.setnchannels(2)
        made.setsampwidth(2)
        made.setframerate(48000)
        made.writeframes(array("h", [1000, 3000] * 48000).tobytes())
    decode(source, tmp_path / "in.wav", engine, Turn())
    with wave.open(str(tmp_path / "in.wav"), "rb") as made:
        assert (made.getnchannels(), made.getframerate(), made.getnframes()) == (1, 16000, 16000)
        assert set(array("h", made.readframes(16000))) == {2000}


def test_only_sound_is_taken_from_the_reader(tmp_path):
    (tmp_path / "a").write_bytes(b"RIFF....WAVEfmt " + b"x" * 50)
    with pytest.raises(UnreadableFile):
        _copy_sound(tmp_path / "a", tmp_path / "b")


# The wall of Windows

CONNECT = "import socket, sys; socket.create_connection((sys.argv[1], int(sys.argv[2])), 5).close(); print('rea' + 'ched')"
READ = "import sys; print(len(open(sys.argv[1], 'rb').read()), 'rea' + 'ched')"
WRITE = "import sys; open(sys.argv[1], 'ab').close(); print('rea' + 'ched')"


def tried_inside(code, *arguments):
    """The arguments are given as text, so nothing is opened for the program."""
    python, programs = client.python_command()
    with box.Box(programs=programs) as place:
        return place.run([*python, "-c", code, *arguments], Turn(), memory=512 * MB, quiet=30)


def refused(code, *arguments):
    worked, said = outside(code, *arguments)
    assert worked == 0 and "reached" in said, f"This fails without the box too, so it proves nothing: {said}"
    ended, said = tried_inside(code, *arguments)
    # The code never has the word whole, because newer Pythons show the line that failed.
    assert ended != 0 and "reached" not in said and "rror" in said
    return said


@only_windows
def test_the_reader_reaches_no_network(tmp_path):
    with socket.create_server(("127.0.0.1", 0)) as server:
        refused(CONNECT, "127.0.0.1", str(server.getsockname()[1]))
    try:
        socket.create_connection(("1.1.1.1", 443), 5).close()
    except OSError:
        pytest.skip("This computer has no internet now, so only its own network was tried.")
    assert "PermissionError" in refused(CONNECT, "1.1.1.1", "443")
    refused("import socket; socket.getaddrinfo('example.com', 443); print('rea' + 'ched')")


@only_windows
def test_the_reader_does_not_reach_core(tmp_path):
    from http.client import HTTPConnection

    from app.core_service.server import CoreHTTPServer

    api = CoreAPI(CORE, data_dir=tmp_path)
    server = CoreHTTPServer(("127.0.0.1", 0), api, "t" * 48)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        port = server.server_address[1]
        refused(CONNECT, "127.0.0.1", str(port))
        again = HTTPConnection("127.0.0.1", port, timeout=5)
        again.request("GET", "/")
        assert again.getresponse().status  # Core still answers others.
    finally:
        server.shutdown()
        server.server_close()


@only_windows
def test_the_reader_reaches_no_conversations_and_no_other_files(api):
    api.app.conversations.add_message("user", "سر", None)
    chats = api.app.data_dir / "data" / "conversations.json"
    other = api.app.path_policy.workspace / "attachments" / "2" / "other.pdf"
    other.parent.mkdir(parents=True)
    other.write_bytes((DATA / "arabic.pdf").read_bytes())
    for path in (chats, other):
        refused(READ, str(path))
        refused(WRITE, str(path))
    refused("import os, sys; print(len(os.listdir(sys.argv[1])), 'rea' + 'ched')", str(Path.home()))
    refused(READ, str(Path(__file__)))


@only_windows
def test_two_readers_do_not_reach_each_other():
    python, programs = client.python_command()
    with box.Box([DATA / "arabic.pdf"], programs=programs) as first:
        (first.folder / "made").write_text("x")
        code, said = first.run([*python, "-c", READ, first.folder / "made"], Turn(), memory=512 * MB, quiet=30)
        assert code == 0 and "reached" in said
        for path in (first.folder / "made", first.files[0]):
            code, said = tried_inside(READ, str(path))
            assert code and "PermissionError" in said


@only_windows
def test_the_given_file_can_be_read_but_not_changed_and_only_during_the_job(tmp_path):
    from app.reader import windows_box

    path = tmp_path / "ملف عربي.pdf"
    path.write_bytes((DATA / "arabic.pdf").read_bytes())
    assert "reached" in inside(READ, [path])[1]
    code, said = inside(WRITE, [path])
    assert code and "PermissionError" in said
    assert not windows_box.names(path, "S-1-15-2-")
    left = Path(os.environ["LOCALAPPDATA"]) / "Packages"
    with box.Box([path]) as place:
        name = place._container.name
        assert windows_box.names(path, "S-1-15-2-")
    assert not (left / name).exists()


@only_windows
def test_the_reader_starts_no_programs_and_writes_nothing_down():
    refused("import subprocess; print(subprocess.run(['cmd', '/c', 'echo rea^ched'], capture_output=True).stdout)")
    refused(
        "import winreg as w; w.CloseKey(w.CreateKey(w.HKEY_CURRENT_USER, r'Software\\DarLLMTest'));"
        "w.DeleteKey(w.HKEY_CURRENT_USER, r'Software\\DarLLMTest'); print('rea' + 'ched')"
    )
    refused(
        "import ctypes, sys; k = ctypes.WinDLL('kernel32'); k.OpenProcess.restype = ctypes.c_void_p\n"
        "if not k.OpenProcess(0x1010, 0, int(sys.argv[1])): raise PermissionError('closed')\nprint('rea' + 'ched')", str(os.getpid())
    )


@only_windows
def test_a_real_crash_ends_only_the_reader():
    code, _ = inside("import ctypes; ctypes.WinDLL('kernel32').RaiseFailFastException(None, None, 0)")
    assert code == 0xC0000602


@only_windows
def test_without_the_wall_no_file_is_opened(monkeypatch):
    from app.reader import windows_box

    class Refused:
        def __init__(self):
            raise windows_box.BoxError("Windows made no container.")

    monkeypatch.setattr(windows_box, "Container", Refused)
    with pytest.raises(UnreadableFile) as caught:
        text_of(DATA / "arabic.pdf")
    assert caught.value.code == "reader_refused"


@only_windows
def test_windows_reads_sound_inside():
    """M4A goes through the decoders of Windows, so libsndfile does not have to be here."""
    worker = CORE / "app" / "media" / "decode_worker.py"
    code, said = inside(f"import runpy, sys; print(runpy.run_path({str(worker)!r})['with_windows'](sys.argv[1], 'out.wav'))", [DATA / "tone.m4a"])
    assert (code, said) == (0, "True")
