"""Finds out from the user's words what to do to their files, with the help of the chat model.

The model only fills in a form. ``steps.check`` reads it, and the tools do the work,
so even a small model that cannot call tools by itself is enough.
"""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Iterator

from app.core.models import AIRequest
from app.core.turn import Turn, TurnStopped
from app.edit.steps import BadStep, check, kind

logger = logging.getLogger(__name__)

_MAX_MESSAGE = 600  # A longer message is a question or a text, not an order for a tool.
_MAX_ANSWER = 1500
# A cheap first look, so that an ordinary question about a file costs nothing. The model decides.
_HINTS = re.compile(
    "دمج|ادمج|اجمع|جمع|قسم|افصل|فصل|قص|اقطع|قطع|احذف|حذف|شيل|دور|لف|اقلب|رتب|ترتيب|اعكس|ضغط|اضغط|صغر|كبر|حول|تحويل|خله|خلها|خليه|خليها|"
    "استخرج|طلع|اخذ|خذ|خل|غير|مقاس|حجم|ابعاد|صيغه|كتم|بدون صوت|صوته|ميجا|سوي|سو |ابي|ابغ|ودي|"
    r"\b(?:merge|combine|join|split|extract|cut|trim|crop|rotate|turn|delete|remove|reorder|reverse|compress|shrink|smaller|resize|convert|"
    r"mute|make|save|export|change|keep|pdf|jpe?g|png|webp|avif|gif|mp3|mp4|m4a|wav|webm|mb)\b"
)
# These want an answer, whatever else the message says. A small model would grab a tool for them.
_QUESTIONS = re.compile(
    r"(?:^|\s)و?(?:وش|ايش|كم|ليش|لماذا|هل|متي|مين|كيف|ترجم|لخص|تلخيص|اشرح|شرح|اكتب|فرغ|اختبار|اسئله|ابحث|دور في|دور لي|النص|نص الصوره|"
    r"what|why|how|who|when|which|translate|summari[sz]e|explain|write|transcribe|quiz|find)(?=\s|$|[؟?،,.])"
)
_LETTERS = str.maketrans("أإآٱىة", "اااايه", "ًٌٍَُِّْـ")

# The orders that people give most often are clear without a model, so they also work at once and without one.
_IT = "(?:ه|ها|هم|هن|يه|يها|يهم)?"
_FILE = "(?: (?:ال)?(?:ملف|ملفات|ملفين|صور|صوره|صورتين|فيديو|مقطع|مقاطع|تسجيل|بي دي اف|pdf)| هذا| هذي| هذولا| حجم(?:ه|ها|هم)| لي| شوي)*"
_TO = "(?: (?:ل|الي|لي|بصيغه|صيغه|في|ب))*"
_CLEAR = (
    (re.compile(f"(?:ادمج|دمج|اجمع){_IT}{_FILE}(?: (?:في|ب) (?:ملف|pdf) واحد| مع بعض| سوا)?"), {"pdf", "picture"}, {"tool": "merge"}),
    (re.compile(f"(?:اضغط|ضغط|صغر){_IT}{_FILE}"), {"pdf", "picture", "recording"}, {"tool": "compress"}),
    (re.compile(f"(?:شيل|احذف|كتم|اكتم) (?:الصوت|صوته)(?: منه)?{_FILE}"), {"recording"}, {"tool": "video", "mute": True}),
    (re.compile(f"(?:طلع|استخرج|خذ|ابي) (?:لي )?(?:الصوت|صوته)(?: بس| منه)?{_FILE}"), {"recording"}, {"tool": "video", "format": "mp3"}),
)
_CONVERT = re.compile(f"(?:حول|خل|سو|convert|save){_IT}{_FILE}(?: it| this)?{_TO}(?: to| as)? ?\\.?([a-z0-9]{{3,4}})")

_INSTRUCTIONS = """You turn an order about files into JSON for a program that edits files. You never answer the user and never talk.
Write only a JSON array of steps. The steps run in order, each on the result of the one before. Use as few steps as possible.
An order can be one word, such as "صغره". If the user asks a question, or wants to know, read, explain, summarize, translate or write something, or wants a change that no tool here can make (such as changing colors or things in a picture, text in a PDF, or making a Word file), write only: []
Orders come in Saudi Arabic. "اضغط" and "صغر الحجم" mean compress. "لف" and "دور" mean turn. "شيل" means delete.
Times are always minutes:seconds or hours:minutes:seconds, so second 5 is "0:05" and a minute and a half is "1:30".

Tools:
{"tool":"merge"} puts PDFs and pictures into one PDF. It also turns pictures into a PDF.
{"tool":"pages","pages":"3,1,5-9"} makes a PDF with only these pages, in this order. Name each page by its number; you see how many there are. "9-1" is backwards.
{"tool":"delete_pages","pages":"2,4-6"}
{"tool":"rotate_pages","turn":90,"pages":"1-3"} turns pages of a PDF. 90 is to the right, 270 to the left. Without pages it turns all.
{"tool":"split","every":1} cuts a PDF into files of that many pages.
{"tool":"to_pictures","format":"jpg","pages":"1"} makes pictures of the pages of a PDF. format is jpg or png. pages is optional.
{"tool":"compress","level":"light","size_mb":10} makes any file smaller. level is light or strong. size_mb only if the user names a size.
{"tool":"picture"} changes a picture. Add only what the user asked for: "format" (jpg, png, webp, avif, gif, bmp or tiff), "width" and "height" in pixels, "percent" of its size, "crop" to a shape such as "1:1", "turn" (90, 180 or 270).
{"tool":"video"} changes a video or a sound. Add only what the user asked for: "format" (mp4, webm, gif, mp3, m4a, wav, ogg or flac; a sound format takes the sound out of a video), "start" and "end" of the part to keep, "height" (the quality, such as 720), "mute":true (removes the sound), "turn" (90, 180 or 270). "start":"-0:10" keeps the last 10 seconds.
The first step may have "files":[2,1] to use only some files or another order. Leave it out for all files as listed.

Examples:
Files: 1. a.pdf (pdf, 12 pages); 2. b.pdf (pdf, 3 pages)
Order: ادمجهم وخل الثاني أول
[{"tool":"merge","files":[2,1]}]
Files: 1. درس.mp4 (video or sound)
Order: ابي الصوت بس من الدقيقة 2 لين 3 ونص
[{"tool":"video","format":"mp3","start":"2:00","end":"3:30"}]
Files: 1. درس.mp4 (video or sound)
Order: خذ أول دقيقتين ونص
[{"tool":"video","end":"2:30"}]
Files: 1. درس.mp4 (video or sound)
Order: خل جودته 480 وما يزيد عن 25 ميجا
[{"tool":"video","height":480},{"tool":"compress","size_mb":25}]
Files: 1. مقطع.mov (video or sound)
Order: قصه من الثانية 4 للثانية 9 وسوه gif
[{"tool":"video","format":"gif","start":"0:04","end":"0:09"}]
Files: 1. IMG_1.heic (picture)
Order: حولها jpg وخل عرضها 1000
[{"tool":"picture","format":"jpg","width":1000}]
Files: 1. تقرير.pdf (pdf, 20 pages)
Order: شيل آخر صفحة وصغر حجمه تحت 5 ميجا
[{"tool":"delete_pages","pages":"last"},{"tool":"compress","size_mb":5}]
Files: 1. تقرير.pdf (pdf, 20 pages)
Order: اضغط الملف
[{"tool":"compress","level":"light"}]
Files: 1. شعار.png (picture)
Order: صغر أبعادها للربع
[{"tool":"picture","percent":25}]
Files: 1. تقرير.pdf (pdf, 20 pages)
Order: حط الصفحة 6 في البداية
[{"tool":"pages","pages":"6,1-5,7-20"}]
Files: 1. تقرير.pdf (pdf, 20 pages)
Order: طلع لي أهم النقاط من الصفحة 3
[]
Files: 1. قطة.png (picture)
Order: وش نوع القطة هذي؟
[]"""


def may_be_order(message: str, paths: list[str]) -> bool:
    if not paths or len(message) > _MAX_MESSAGE or not any(map(kind, paths)):
        return False
    plain = message.translate(_LETTERS).lower()
    return bool(_HINTS.search(plain)) and not _QUESTIONS.search(plain)


def clear_order(message: str, paths: list[str]) -> list[dict]:
    """Return the steps of a short order that can mean only one thing, or []."""
    plain = " ".join(re.sub(r"[،,.!]+|\bمن فضلك\b|\bلو سمحت\b|\bplease\b", " ", message.translate(_LETTERS).lower()).split())
    kinds = {kind(path) for path in paths}
    if not kinds:
        return []
    for pattern, takes, step in _CLEAR:
        if kinds <= takes and pattern.fullmatch(plain) and (step["tool"] != "merge" or len(paths) > 1):
            return [dict(step)]
    found = _CONVERT.fullmatch(plain)
    if not found or len(kinds) != 1:
        return []
    name, what = found[1], kinds.pop()
    step = {"tool": "merge"} if (name, what) == ("pdf", "picture") else {
        "pdf": {"tool": "to_pictures", "format": name},
        "picture": {"tool": "picture", "format": name},
        "recording": {"tool": "video", "format": name},
    }.get(what)
    try:
        return check([step])
    except BadStep:
        return []


def read(ask: Callable[[AIRequest], Iterator[str]], message: str, files: list[str], turn: Turn) -> list[dict]:
    """Return the steps that the user asked for, or [] when they want an ordinary answer.

    ``files`` describes each file in a few words.
    """
    aside = Turn()  # Its length limit must not mark the real answer as cut.
    turn.on_stop(aside.stop)
    listed = "; ".join(f"{number}. {about}" for number, about in enumerate(files, 1))
    content = f"Files: {listed}\nOrder: {' '.join(message.split())}"
    request = AIRequest(message=content, metadata={
        "base_prompt_applied": True, "system_context": _INSTRUCTIONS,
        "chat_messages": [{"role": "user", "content": content}], "turn": aside,
    })
    said = ""
    try:
        words = ask(request)
        try:
            for chunk in words:
                said += chunk
                if len(said) > _MAX_ANSWER:
                    break
        finally:
            if hasattr(words, "close"):
                words.close()
    except TurnStopped:
        turn.check()
        return []
    except Exception:
        logger.warning("The model did not read an order about files.", exc_info=True)
    turn.check()
    found = _array(said)
    if not found:
        return []
    try:
        steps = check(found)
    except BadStep as exc:
        logger.warning("The model wrote steps that make no sense (%s): %s", exc, said[:500])
        return []
    if any(number > len(files) for number in steps[0].get("files", [])):
        return []
    return steps


def _array(said: str) -> list | None:
    begin = said.find("[")
    if begin < 0:
        return None
    try:
        value, _ = json.JSONDecoder().raw_decode(said[begin:])
    except ValueError:
        return None
    return value if isinstance(value, list) else None
