"""Scanned pages and the files inside archives reach the model as text."""
import gzip
import io
import shutil
import tarfile
import time
import tracemalloc
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from app.core import archive_text, libarchive
from app.core.attachment_preview import preview
from app.core.attachment_text import read_files, with_files
from app.core.file_text import read_text
from app.core.ocr import Ocr
from app.core.pdf_engine import PDFEngine
from app.core.file_types import UnreadableFile
from app.core.turn import Turn, TurnStopped
from tests.test_attachment_text import write_pdf

DATA = Path(__file__).parent / "data"
OCR = Ocr(Path(__file__).resolve().parents[2] / "Engines" / "tesseract")
needs_ocr = pytest.mark.skipif(not OCR.installed, reason="Run scripts/get_tesseract.py first.")
needs_libarchive = pytest.mark.skipif(libarchive.library() is None, reason="No libarchive here.")


def read(path: Path, ocr: Ocr | None = None, turn: Turn | None = None) -> dict[str, str]:
    return read_files([path], lambda file: read_text(file, PDFEngine(), 100_000, ocr, turn))[0]


@needs_ocr
def test_a_scanned_arabic_pdf_is_read_even_when_a_page_lies_on_its_side():
    turn, seen = Turn(), []
    turn.on_report = seen.append
    text = read(DATA / "scan.pdf", OCR, turn)["text"]
    first, second, blank = text.split("--- Page ")[1:]
    for page in (first, second):
        assert "(read from a picture)" in page
        for words in ("هياكل البيانات", "17 يناير 2027", "القاعة", "O(log n)", "سارة", "Exam room: B-214"):
            assert words in page
    assert blank.strip() == "3 of 3 ---"
    assert seen[-1] == {"stage": "scan", "done": 3, "total": 3}
    assert "worth checking" in with_files("متى؟", [{"name": "scan.pdf", "text": text, "problem": ""}])


def test_a_scan_without_the_reader_says_what_is_missing(tmp_path):
    assert "not installed" in read(DATA / "scan.pdf", Ocr(tmp_path))["problem"]


@needs_ocr
def test_a_scan_without_words_says_so(tmp_path):
    Image.effect_noise((900, 1200), 90).save(tmp_path / "noise.pdf")
    assert "no clear words" in read(tmp_path / "noise.pdf", OCR)["problem"]


@needs_ocr
def test_a_stop_ends_the_reading_of_a_scan():
    turn = Turn()
    turn.on_report = lambda _: turn.stop()
    with pytest.raises(TurnStopped):
        read(DATA / "scan.pdf", OCR, turn)


@needs_ocr
def test_pages_are_read_in_order_and_only_a_few_wait(tmp_path):
    taken = []

    class Slow(Ocr):
        def read(self, picture):
            time.sleep(0.02)
            return str(picture)

    def pictures():
        for number in range(40):
            taken.append(number)
            yield number

    reader = Slow(tmp_path)
    reading = reader.read_all(pictures())
    assert next(reading) == "0" and len(taken) <= reader.workers * 2 + 1
    assert list(reading) == [str(number) for number in range(1, 40)]


def pack(path: Path, files: dict[str, bytes]) -> Path:
    if path.suffix == ".zip":
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, body in files.items():
                archive.writestr(name, body)
    else:
        with tarfile.open(path, "w:gz" if path.suffix == ".tgz" else "w") as archive:
            for name, body in files.items():
                item = tarfile.TarInfo(name)
                item.size = len(body)
                archive.addfile(item, io.BytesIO(body))
    return path


@pytest.mark.parametrize("name", ["a.zip", "a.tar", "a.tgz"])
def test_the_files_of_an_archive_are_listed_and_read(tmp_path, name):
    write_pdf(tmp_path / "in.pdf", "Lecture about stacks")
    inner = pack(tmp_path / "inner.zip", {"Main.java": b"class Main {}"})
    path = pack(tmp_path / name, {
        "مواد/واجب.txt": "الواجب يوم الثلاثاء".encode(),
        "مواد/a.pdf": (tmp_path / "in.pdf").read_bytes(),
        "كود.zip": inner.read_bytes(),
        "tool.exe": b"MZ\0\0",
        "../../evil.txt": b"outside",
        "node_modules/x/index.js": b"junk",
    })
    text = read(path)["text"]
    assert text.startswith("This archive has 5 files:\nمواد/واجب.txt\n")
    assert "--- File: مواد/واجب.txt ---\nالواجب يوم الثلاثاء" in text
    assert "--- File: مواد/a.pdf ---\n--- Page 1 of 1 ---\nLecture about stacks" in text
    assert "--- File: كود.zip/Main.java ---\nclass Main {}" in text
    assert "tool.exe (not read: DarLLM cannot read this type" in text
    assert "junk" not in text and "1 files of programs" in text
    assert not list(tmp_path.parent.rglob("evil.txt"))
    assert "مواد/واجب.txt" in preview(path, PDFEngine())["text"]


@needs_libarchive
def test_other_archives_are_opened_by_the_library_of_the_system(tmp_path):
    """The rar file is from libarchive's own tests; its names are Japanese."""
    text = read(DATA / "names.rar")["text"]
    assert "This archive has 3 files" in text
    assert "--- File: 表だよ/漢字長いファイル名long-filename-in-漢字.txt ---\nkanji" in text
    broken = tmp_path / "كسر.rar"
    broken.write_bytes((DATA / "names.rar").read_bytes()[:90])
    assert "damaged" in read(broken)["problem"]
    shutil.copy(DATA / "names.rar", tmp_path / "ملف عربي.rar")
    assert read(tmp_path / "ملف عربي.rar")["text"] == text


def test_a_name_that_windows_took_apart_is_put_together():
    for name in ("واجب.txt", "テスト.txt", "café.txt", "a.txt"):
        assert libarchive.repaired(name.encode().decode("latin-1")) == name
        assert libarchive.repaired(name) == name


@needs_libarchive
def test_a_7z_keeps_its_arabic_names():
    text = read(DATA / "arabic.7z")["text"]
    assert text.startswith("This archive has 2 files:\n")
    assert "--- File: مواد/واجب.txt ---\nالواجب الثاني يوم الثلاثاء" in text


@needs_libarchive
@pytest.mark.parametrize("name", ["locked.rar", "locked.7z"])
def test_a_locked_rar_or_7z_says_so(name):
    record = read(DATA / name)
    assert "password" in record["problem"] + record["text"]


def test_the_model_is_told_beside_the_question_which_files_are_missing(tmp_path):
    record = read(pack(tmp_path / "a.zip", {"a.txt": b"text", "tool.exe": b"MZ\0"}))
    assert "could not be read" in with_files("متى الواجب؟", [record]).rpartition("</file>")[2]
    whole = read(pack(tmp_path / "b.zip", {"a.txt": b"text"}))
    assert "could not be read" not in with_files("متى الواجب؟", [whole])


def test_an_archive_that_nothing_here_opens_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(libarchive, "library", lambda: None)
    assert "nothing that opens .rar" in read(DATA / "names.rar")["problem"]


def test_a_locked_or_empty_or_broken_archive_says_why(tmp_path):
    path = pack(tmp_path / "a.zip", {"a.txt": b"secret"})
    raw = bytearray(path.read_bytes())
    raw[6] |= 1  # Marks the file as encrypted, in both places that say so.
    raw[raw.index(b"PK\x01\x02") + 8] |= 1
    (tmp_path / "locked.zip").write_bytes(raw)
    assert "password" in read(tmp_path / "locked.zip")["problem"]
    assert "no files" in read(pack(tmp_path / "empty.zip", {}))["problem"]
    (tmp_path / "bad.7z").write_bytes(b"7z\xbc\xaf\x27\x1c" + b"\0" * 50)
    assert read(tmp_path / "bad.7z")["problem"]


def test_what_came_before_the_damage_is_kept(tmp_path):
    path = pack(tmp_path / "a.tar", {"a.txt": b"good part", "b.txt": b"x" * 5000})
    path.write_bytes(path.read_bytes()[:3000])
    text = read(path)["text"]
    assert "good part" in text and "b.txt (not read" in text or "could not be read" in text


def test_a_small_archive_cannot_unpack_without_end(tmp_path, monkeypatch):
    monkeypatch.setattr(archive_text, "MAX_FILE_BYTES", 1_000_000)
    monkeypatch.setattr(archive_text, "MAX_TOTAL_BYTES", 3_000_000)
    path = pack(tmp_path / "bomb.zip", {f"{n}.txt": b" " * 900_000 for n in range(50)} | {"big.txt": b"0" * 5_000_000})
    text = read(path)["text"]
    assert text.count("not read") <= 5 and "at least" in text
    deep = pack(tmp_path / "0.zip", {"a.txt": b"bottom"})
    for level in range(1, 6):
        deep = pack(tmp_path / f"{level}.zip", {"in.zip": deep.read_bytes()})
    assert "inside too many others" in read(deep)["text"]


def test_one_compressed_file_is_read(tmp_path):
    (tmp_path / "notes.txt.gz").write_bytes(gzip.compress("ملاحظة".encode()))
    assert "--- File: notes.txt ---\nملاحظة" in read(tmp_path / "notes.txt.gz")["text"]


def test_arabic_names_from_an_old_zip_program(tmp_path):
    path = pack(tmp_path / "old.zip", {"xxxx.txt": b"a"})
    path.write_bytes(path.read_bytes().replace(b"xxxx", "واجب".encode("cp720")))
    assert "واجب.txt" in read(path)["text"]


@needs_ocr
def test_pictures_in_an_archive_are_read(tmp_path):
    from app.core.pdf_text import render_page

    picture = io.BytesIO()
    render_page(DATA / "scan.pdf", 0)[1].save(picture, "JPEG")
    path = pack(tmp_path / "photos.zip", {"1.jpg": picture.getvalue()})
    assert "هياكل البيانات" in read(path, OCR)["text"]
    assert "Attach it by itself" in read(path)["text"]


def heavy_tar(path, size, kind="gz", *, header=tarfile.XHDTYPE):
    """A small file that unpacks to one entry of ``size`` bytes, followed by a real file."""
    with tarfile.open(path, f"w:{kind}") as archive:
        item = tarfile.TarInfo("big")
        item.type, item.size = header, size
        archive.addfile(item, io.BytesIO(bytes(size)))
        small = tarfile.TarInfo("small.txt")
        small.size = 5
        archive.addfile(small, io.BytesIO(b"hello"))
    return path


@pytest.mark.parametrize("kind", ["", "gz", "bz2", "xz"])
@pytest.mark.parametrize("header", [tarfile.XHDTYPE, tarfile.XGLTYPE, tarfile.GNUTYPE_LONGNAME])
def test_a_long_name_in_a_tar_cannot_fill_the_memory(tmp_path, kind, header):
    path = heavy_tar(tmp_path / f"a.tar{'.' + kind if kind else ''}", 60_000_000, kind, header=header)
    tracemalloc.start()
    try:
        for read in (archive_text.listing, lambda place: read_text(place, PDFEngine(tmp_path), 1000)):
            with pytest.raises(UnreadableFile, match="too large"):
                read(path)
        assert tracemalloc.get_traced_memory()[1] < 20_000_000
    finally:
        tracemalloc.stop()


def test_a_compressed_tar_is_not_unpacked_without_end(tmp_path, monkeypatch):
    path = heavy_tar(tmp_path / "a.tgz", 3_000_000, header=tarfile.REGTYPE)
    assert archive_text.listing(path) == "big\nsmall.txt"
    monkeypatch.setattr(archive_text, "MAX_SCANNED_BYTES", 1_000_000)
    assert archive_text.listing(path) == "big\n…"
    monkeypatch.setattr(archive_text, "MAX_ENTRIES", 1)
    assert archive_text.listing(heavy_tar(tmp_path / "b.tar", 10, "", header=tarfile.REGTYPE)) == "big\n…"


def test_a_stop_ends_the_search_through_a_compressed_tar(tmp_path):
    turn = Turn()
    turn.stop()
    with pytest.raises(TurnStopped):
        next(archive_text.members(heavy_tar(tmp_path / "a.tgz", 3_000_000), turn))
