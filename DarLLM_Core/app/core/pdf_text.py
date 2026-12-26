"""Extract PDF text in reading order.

A PDF stores drawn letters, not sentences. For Arabic the stored order is often
the drawn (left to right) order, and engines guess wrongly how to undo it, which
silently turns 473 into 374. Here each Arabic line is rebuilt from the position
of its letters, by undoing the Unicode rules that placed them.
"""
from __future__ import annotations

import ctypes
import re
import threading
import unicodedata
from pathlib import Path
from typing import Callable, Iterator

import pypdfium2 as pdfium
import pypdfium2.raw as raw

# PDFium is not thread-safe, and Core answers several requests at once.
PDFIUM_LOCK = threading.RLock()
_ARABIC = re.compile("[\u0600-\u065f\u066a-\u06ef\u06fa-\u06ff\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufefc]")
_LATIN = re.compile(r"[A-Za-z\u00c0-\u024f]")
_BRACKETS = ("()", "[]", "{}", "«»")
_SPACE = " "
# letter, origin, box left, box right, font size
Letter = tuple[str, float, float, float, float]


class EncryptedPdfError(RuntimeError):
    """The PDF needs a password."""


def page_texts(path: str | Path, check: Callable[[int], None] | None = None) -> Iterator[tuple[int, str]]:
    """Yield ``(page_count, text)`` for each page. ``check`` may refuse a page before it is read."""
    with PDFIUM_LOCK:
        document = open_document(path)
        count = len(document)
    try:
        for index in range(count):
            if check is not None:
                check(index)
            with PDFIUM_LOCK:
                page = document[index]
                text_page = page.get_textpage()
                try:
                    text = _page_text(text_page)
                finally:
                    text_page.close()
                    page.close()
            yield count, text  # Another request may use PDFium meanwhile.
    finally:
        with PDFIUM_LOCK:
            document.close()


def render_page(path: str | Path, index: int, width: int = 1300):
    """Return ``(page_count, PIL image)`` for one page, counted from zero."""
    with PDFIUM_LOCK:
        document = open_document(path)
        try:
            count = len(document)
            if not 0 <= index < count:
                raise IndexError("The PDF has no such page.")
            page = document[index]
            try:
                # A page can claim any size; the longer side stays bounded too.
                scale = min(width / max(page.get_width(), 1), 3 * width / max(page.get_height(), 1))
                return count, page.render(scale=scale).to_pil().copy()
            finally:
                page.close()
        finally:
            document.close()


def open_document(path: str | Path) -> pdfium.PdfDocument:
    try:
        return pdfium.PdfDocument(str(path))
    except pdfium.PdfiumError as exc:
        if raw.FPDF_GetLastError() == raw.FPDF_ERR_PASSWORD or "password" in str(exc).lower():
            raise EncryptedPdfError("This PDF is encrypted and requires a password.") from exc
        raise ValueError("The PDF could not be opened.") from exc


def _page_text(text_page) -> str:
    plain = text_page.get_text_range().replace("\r\n", "\n")
    arabic = len(_ARABIC.findall(plain))
    if not arabic:
        return plain
    rtl_page = arabic * 3 >= len(_LATIN.findall(plain))
    return "\n".join(_line_text(line, rtl_page) for line in _lines(text_page))


def _lines(text_page) -> Iterator[list[Letter]]:
    """Yield PDFium's lines of drawn letters."""
    handle = text_page.raw
    line: list[Letter] = []
    x, y = ctypes.c_double(), ctypes.c_double()
    for index in range(raw.FPDFText_CountChars(handle)):
        code = raw.FPDFText_GetUnicode(handle, index)
        if code in (10, 13):
            if line:
                yield line
                line = []
            continue
        # Spaces that PDFium adds have no place on the page; gaps are measured below.
        if code < 32 or raw.FPDFText_IsGenerated(handle, index) == 1:
            continue
        # Letter boxes overlap where Arabic letters join; origins do not.
        raw.FPDFText_GetCharOrigin(handle, index, x, y)
        left, _, right, _ = text_page.get_charbox(index, loose=True)
        if code == 32 and right - x.value < 0.01:
            continue  # A space without width is recorded beside the wrong letter.
        line.append((chr(code), x.value, left, right, raw.FPDFText_GetFontSize(handle, index) or 1.0))
    if line:
        yield line


def _line_text(line: list[Letter], rtl_page: bool) -> str:
    stored = "".join(item[0] for item in line)
    if not _ARABIC.search(stored):
        # Nothing here runs right to left, so the stored order is the reading order.
        return _with_gaps([[c, x, r, s] for c, x, _, r, s in line])
    drawn = _clusters(line)
    cells = [cluster[0] for cluster in drawn]
    if rtl_page or len(_ARABIC.findall(stored)) >= len(_LATIN.findall(stored)):
        text = _undo_rtl(cells)
    else:
        text = _undo_ltr(cells)
    text = unicodedata.normalize("NFKC", text) if _has_shapes(text) else text
    return _fix_brackets(re.sub(" {2,}", " ", text).strip())


def _fix_brackets(text: str) -> str:
    """Choose which way each bracket faces from the words beside it.

    Brackets are mirrored when drawn in Arabic, and PDFs differ in which of the
    two shapes they record.
    """
    out = list(text)
    for pair in _BRACKETS:
        depth = 0
        for index, char in enumerate(text):
            if char not in pair:
                continue
            before = text[index - 1] if index else _SPACE
            after = text[index + 1] if index + 1 < len(text) else _SPACE
            starts_word = before.isspace() and not after.isspace()
            ends_word = after.isspace() and not before.isspace()
            opens = starts_word or (depth == 0 and not ends_word)
            out[index] = pair[0] if opens else pair[1]
            depth = depth + 1 if opens else max(0, depth - 1)
    return "".join(out)


def _has_shapes(text: str) -> bool:
    return any("\ufb50" <= c <= "\ufdff" or "\ufe70" <= c <= "\ufefc" for c in text)


def _clusters(line) -> list[list]:
    """Sort letters as drawn, left to right, keeping marks and joined letters together."""
    shapes: dict[float, list[Letter]] = {}
    marks = []
    for letter in line:
        if unicodedata.category(letter[0]) == "Mn":
            marks.append((letter[0], (letter[2] + letter[3]) / 2))
        else:
            # Letters with one origin are one drawn shape, such as lam-alef.
            shapes.setdefault(round(letter[1], 2), []).append(letter)
    clusters: list[list] = []
    for origin, letters in shapes.items():
        # PDFium splits the shape's box between its letters in drawn order.
        rtl = any(_ARABIC.match(item[0]) for item in letters)
        letters.sort(key=lambda item: item[2], reverse=rtl)
        text = re.sub("([اأإآ])ل", r"ل\1", "".join(i[0] for i in letters)) if len(letters) == 2 else "".join(i[0] for i in letters)
        clusters.append([text, origin, max(i[3] for i in letters), letters[0][4]])
    clusters.sort(key=lambda c: c[1])
    letters = [c for c in clusters if c[0] != _SPACE]
    for char, middle in marks:
        if letters:
            nearest = min(letters, key=lambda c: 0 if c[1] <= middle <= c[2] else min(abs(c[1] - middle), abs(c[2] - middle)))
            nearest[0] += char
    return _spaced(clusters)


def _spaced(clusters: list[list]) -> list[list]:
    spaced: list[list] = []
    for cluster in clusters:
        if spaced:
            before = spaced[-1]
            gap = cluster[1] - before[2]
            if gap > 0.15 * max(cluster[3], before[3]) and _SPACE not in (before[0], cluster[0]):
                spaced.append([_SPACE, before[2], cluster[1], cluster[3]])
        spaced.append(cluster)
    return spaced


def _with_gaps(clusters: list[list]) -> str:
    return re.sub(" {2,}", " ", "".join(c[0] for c in _spaced(clusters))).strip()


def _undo_rtl(cells: list[str]) -> str:
    """Read drawn cells from the right, putting numbers and Latin runs back in order."""
    order = cells[::-1]
    out: list[str] = []
    seen_letters = False
    index = 0
    while index < len(order):
        end = _latin_run(order, index)
        if end is None and order[index] in "()[]" and index + 1 < len(order):
            # "O(1)" is drawn with its last bracket inside the Latin run.
            inner = _latin_run(order, index + 1)
            if inner is not None and sum(c in "()[]" for c in order[index + 1:inner]) % 2:
                end = inner
        if end is None:
            end = _number(order, index, plain=not seen_letters)
        else:
            seen_letters = True
        if end is not None:
            out.extend(reversed(order[index:end]))
            index = end
            continue
        seen_letters = seen_letters or bool(_ARABIC.match(order[index]))
        out.append(order[index])
        index += 1
    return "".join(out)


def _undo_ltr(cells: list[str]) -> str:
    """Keep drawn order, but read each Arabic phrase inside it from the right."""
    out: list[str] = []
    index = 0
    while index < len(cells):
        if not _ARABIC.match(cells[index]):
            out.append(cells[index])
            index += 1
            continue
        end = index + 1
        for probe in range(index, len(cells)):
            if _LATIN.match(cells[probe]):
                break
            if _ARABIC.match(cells[probe]):
                end = probe + 1
        out.append(_undo_rtl(cells[index:end]))
        index = end
    return "".join(out)


def _latin_run(order: list[str], start: int) -> int | None:
    """Return the end of a run that starts here, reaches a Latin letter and has no Arabic."""
    if not (_LATIN.match(order[start]) or order[start].isdigit()):
        return None
    end, latin = start, False
    for index in range(start, len(order)):
        if _ARABIC.match(order[index]):
            break
        if _LATIN.match(order[index]):
            latin = True
            end = index + 1
        elif order[index].isdigit():
            end = index + 1
    return end if latin else None


def _number(order: list[str], start: int, *, plain: bool) -> int | None:
    """Return the end of a number. ``plain`` numbers open a line and also keep "-" and "%"."""
    end = start
    if plain and order[start] == "%":
        end += 1
    if end >= len(order) or not order[end].isdigit():
        return None
    joiners = ".,:/٫٬" + ("-" if plain else "")
    while end < len(order):
        if order[end].isdigit():
            end += 1
        elif order[end] in joiners and end + 1 < len(order) and order[end + 1].isdigit():
            end += 2
        else:
            break
    return end
