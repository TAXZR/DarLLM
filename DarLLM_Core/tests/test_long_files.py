"""Long files: the model gets the parts that matter to the question, from anywhere in the file."""
import json

import pytest

from app.core.attachment_text import with_files
from app.core.file_reader import FileReader
from app.core.ocr import Ocr
from app.core.passages import GAP, LongText, choose, query, terms
from app.core.pdf_engine import PDFEngine
from app.core.search_words import search_words
from app.core.token_budget import estimate_tokens
from app.core.turn import Turn, TurnStopped
from tests.test_attachment_text import chat, prompt_tokens  # noqa: F401


def book(facts: dict[int, str], pages: int = 200) -> str:
    filler = "يعتمد هذا الدرس على أمثلة كثيرة يناقشها الطالب مع زملائه في المختبر قبل كتابة البرنامج. " * 12
    return "\n\n".join(f"--- Page {n} of {pages} ---\n{filler}\n{facts.get(n, '')}\n{filler}" for n in range(1, pages + 1))


FACTS = {
    57: "اخترع توني هور خوارزمية الفرز السريع عام 1959.",
    143: "تسلم المشاريع النهائية يوم الخميس، ويخصم 5 درجات عن كل تأخير.",
    180: "A hash table resolves collisions with chaining.",
    200: "المؤلفة: هند السبيعي",
}


@pytest.mark.parametrize(("question", "answer"), [
    ("مين اخترع الفرز السريع؟", "توني هور"),
    ("متى نسلّم المشروع؟", "الخميس"),  # Another form of both words.
    ("How do hash tables resolve a collision?", "chaining"),
    ("اشرح صفحة ١٤٣", "الخميس"),
    ("وش في الصفحات من 56 إلى 58؟", "توني هور"),
    ("وش مكتوب في آخر صفحة؟", "هند السبيعي"),
])
def test_the_part_with_the_answer_is_found(question, answer):
    text = LongText(book(FACTS))
    [shown] = choose([text], query(question), 4_000)
    assert answer in shown
    assert estimate_tokens(shown) <= 4_000


def test_each_part_says_its_page_and_what_is_missing():
    [shown] = choose([LongText(book(FACTS))], query("مين اخترع الفرز السريع؟"), 4_000)
    lines = shown.splitlines()
    fact = next(i for i, line in enumerate(lines) if "توني" in line)
    assert [line for line in lines[:fact] if line.startswith("---")][-1] == "--- Page 57 of 200 ---"
    assert GAP in lines
    notice = with_files("سؤال", [{"name": "كتاب.pdf", "text": shown, "problem": ""}]).rpartition("</file>")[2]
    assert "pages 1" in notice and "57" in notice and "of 200" in notice


def test_a_summary_sees_every_region_of_the_file():
    [shown] = choose([LongText(book({}))], query("لخص الكتاب"), 10_000)
    pages = [int(line.split()[2]) for line in shown.splitlines() if line.startswith("--- Page")]
    assert len(pages) > 8 and max(b - a for a, b in zip(pages, pages[1:])) < 40


def test_a_vague_question_leans_on_the_one_before_it():
    text = LongText(book(FACTS))
    [shown] = choose([text], query("ومتى كان هذا؟", ["مين اخترع الفرز السريع؟"]), 4_000)
    assert "1959" in shown


@pytest.mark.parametrize("text", ["x" * 100_000, "7,8\n" * 60_000, "\n" * 5000 + "a", "كلمة " * 50_000, "--- Page 1 of 1 ---\n" * 900])
@pytest.mark.parametrize("tokens", [0, 300, 5_000])
def test_any_text_fits_the_room(text, tokens):
    [shown] = choose([LongText(text)], query("كلمة 7"), tokens)
    assert estimate_tokens(shown) <= tokens + 60


def test_pieces_hold_the_whole_text():
    text = book(FACTS, 20) + "\n" + "طويل " * 3000
    pieces = LongText(text).pieces
    held = "".join(text[piece.start:piece.end] for piece in pieces).split()
    assert held == [word for line in text.splitlines() if not line.startswith("---") for word in line.split()]


def test_arabic_spellings_and_endings_meet():
    for one, other in [("الدرجات", "درجة"), ("والمكتبه", "مكتبة"), ("بيانات", "البيانات"), ("المشروع", "المشاريع"), ("نسلم", "تسليم"), ("الإختبار", "اختبار"), ("مُكَدَّس", "المكدس"), ("trees", "tree")]:
        assert set(terms(one)) & set(terms(other)), (one, other)


def test_the_model_offers_words_in_the_language_of_the_file():
    seen = []

    def ask(request):
        seen.append(request)
        yield from ["deadline, ", "due date"]

    assert search_words(ask, "متى التسليم؟", "Course syllabus", Turn()) == "deadline, due date"
    assert "file: English\n" in seen[0].metadata["chat_messages"][0]["content"]
    assert search_words(lambda _: iter(["ALL"]), "وش رأيك فيه؟", "x", Turn()) is None


def test_words_that_the_model_offers_do_not_hide_the_words_of_the_question(tmp_path):
    reader = FileReader(tmp_path, PDFEngine(), Ocr(tmp_path))
    text = book({200: "المؤلفة: هند السبيعي"}).replace("أمثلة كثيرة", "أمثلة كثيرة الدرس الطابور البرنامج", 400)
    [shown] = reader.search([{"name": "a", "text": text}], 3_000, query("مين مؤلف الكتاب؟"), lambda _: "الطابور، البرنامج، الدرس، الطالب")
    assert "هند السبيعي" in shown


def test_the_search_goes_on_without_the_model_but_not_after_a_stop():
    def broken(_):
        raise RuntimeError("no engine")
        yield

    assert search_words(broken, "q", "x", Turn()) == ""
    assert len(search_words(lambda _: iter(["word "] * 10_000), "q", "x", Turn())) <= 300
    turn = Turn()

    def stopped(_):
        turn.stop()
        raise TurnStopped()
        yield

    with pytest.raises(TurnStopped):
        search_words(stopped, "q", "x", turn)


def test_the_text_of_a_file_is_kept_until_the_file_changes(tmp_path, monkeypatch):
    from app.core import file_reader

    reads = []
    monkeypatch.setattr(file_reader, "read_text", lambda path, *_, **__: reads.append(path) or path.read_text(encoding="utf-8"))
    reader = FileReader(tmp_path / "data", PDFEngine(), Ocr(tmp_path))
    path = tmp_path / "a.txt"
    path.write_text("أول", encoding="utf-8")
    assert [reader.read(path, Turn()) for _ in range(3)] == ["أول"] * 3
    assert len(reads) == 1
    path.write_text("ثاني نص", encoding="utf-8")
    assert reader.read(path, Turn()) == "ثاني نص" and len(reads) == 2
    monkeypatch.setattr(file_reader, "MAX_KEPT_BYTES", 5)
    path.write_text("ثالث", encoding="utf-8")
    reader.read(path, Turn())
    assert len(list(reader.folder.iterdir())) == 1


def test_a_later_question_reaches_another_part_of_the_file(chat):  # noqa: F811
    api, folder, send = chat
    (folder / "book.txt").write_text(book(FACTS), encoding="utf-8")
    words = []
    api.app._search_words = lambda question, sample, turn: words.append(question) or ""
    first = send("مين اخترع الفرز السريع؟", folder / "book.txt").metadata["chat_messages"][-1]["content"]
    later = send("متى نسلم المشروع؟").metadata["chat_messages"][-1]["content"]
    assert "توني هور" in first and "الخميس" not in first
    assert "الخميس" in later
    assert len(words) == 2
    stored = (api.data_dir / "data" / "conversations.json").read_text(encoding="utf-8")
    assert len(stored) < 200_000, "The conversation must not hold the whole book."


def test_two_long_files_are_searched_together(chat):  # noqa: F811
    api, folder, send = chat
    api.app._search_words = lambda *_: ""
    (folder / "a.txt").write_text(book({90: FACTS[57]}), encoding="utf-8")
    (folder / "b.txt").write_text(book({20: FACTS[143]}), encoding="utf-8")
    request = send("مين اخترع الفرز السريع؟ ومتى نسلم المشروع؟", folder / "a.txt", folder / "b.txt")
    content = request.metadata["chat_messages"][-1]["content"]
    assert "توني هور" in content and "الخميس" in content
    assert prompt_tokens(request) <= 32_768


def test_the_stream_tells_how_far_reading_is(tmp_path):
    """The window shows it, so a scan of many pages does not look frozen."""
    from app.core_service.server import ChatStream, Handler as CoreHandler

    turn = Turn()

    def answer():
        turn.report("scan", 3, 80)
        yield "ok"

    lines = []

    class Quiet(CoreHandler):
        def __init__(self):
            self.wfile = type("Out", (), {"write": lambda _, raw: lines.append(json.loads(raw)), "flush": lambda _: None})()

        send_response = send_header = lambda *_: None
        end_headers = _stop_on_hang_up = lambda *_: None

    Quiet()._write_stream(ChatStream(answer(), turn))
    assert lines == [{"progress": {"stage": "scan", "done": 3, "total": 80}}, {"chunk": "ok"}, {"done": True}]
