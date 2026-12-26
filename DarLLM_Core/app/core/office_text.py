"""Read the text of Word, PowerPoint and Excel files.

These files come from anywhere, so the XML is read as a stream, in one pass and
within a budget. A small file can otherwise unpack or repeat itself without end.
"""
from __future__ import annotations

import re
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterator
from xml.parsers import expat

from app.core.file_types import UnreadableFile

MAX_UNPACKED_BYTES = 100_000_000  # For all the parts that are read from one file.
MAX_COLUMNS = 16_384  # The most a worksheet can have.
CHUNK = 65_536

# ("start", name, attributes), ("end", name, None) or ("text", characters, None)
Event = tuple[str, str, "dict[str, str] | None"]

# Number formats that Excel numbers itself instead of writing them in the file.
BUILTIN_DATES = {
    **dict.fromkeys((14, 15, 16, 17, *range(27, 37), *range(50, 59)), "d"),
    **dict.fromkeys((18, 19, 20, 21), "h"),
    22: "d h",
    45: "[m] s",
    46: "[h] s",
    47: "[m] s",
}


class Office:
    """An open Office file. Every part read from it draws on the same budget."""

    def __init__(self, path: Path) -> None:
        try:
            self._archive = zipfile.ZipFile(path)
        except zipfile.BadZipFile as exc:
            raise UnreadableFile("damaged", "The Office file is damaged or protected with a password.") from exc
        self._names = set(self._archive.namelist())
        self._left = MAX_UNPACKED_BYTES

    def __enter__(self) -> "Office":
        return self

    def __exit__(self, *_: object) -> None:
        self._archive.close()

    def __contains__(self, name: str) -> bool:
        return name in self._names

    def numbered(self, pattern: str) -> list[str]:
        found = [(int(m[1]), name) for name in self._names if (m := re.fullmatch(pattern, name))]
        return [name for _, name in sorted(found)]

    def events(self, name: str) -> Iterator[Event]:
        """Yield the tags and text of one part, with names free of their prefix."""
        if name not in self:
            raise UnreadableFile("damaged", "The Office file is damaged.")
        found: list[Event] = []
        parser = expat.ParserCreate()
        parser.buffer_text = True
        parser.StartElementHandler = lambda tag, attrs: found.append(("start", _local(tag), attrs))
        parser.EndElementHandler = lambda tag: found.append(("end", _local(tag), None))
        parser.CharacterDataHandler = lambda text: found.append(("text", text, None))
        parser.StartDoctypeDeclHandler = _refuse_doctype
        with self._archive.open(name) as stream:
            while True:
                raw = stream.read(CHUNK)
                self._left -= len(raw)
                if self._left < 0:
                    raise UnreadableFile("too_large", "The file is too large to read.")
                try:
                    parser.Parse(raw, not raw)
                except expat.ExpatError as exc:
                    raise UnreadableFile("damaged", "The Office file is damaged.") from exc
                yield from found
                found.clear()
                if not raw:
                    return


def _refuse_doctype(*_: object) -> None:
    # Office never writes one; it is only useful for an attack.
    raise UnreadableFile("damaged", "The Office file is damaged.")


def _local(tag: str) -> str:
    return tag.rpartition(":")[2]


def docx_lines(path: Path) -> Iterator[str]:
    with Office(path) as office:
        yield from _paragraphs(office.events("word/document.xml"))


def pptx_lines(path: Path) -> Iterator[str]:
    with Office(path) as office:
        for number, name in enumerate(office.numbered(r"ppt/slides/slide(\d+)\.xml"), 1):
            title = f"--- Slide {number} ---"
            for line in _paragraphs(office.events(name)):
                if title:
                    yield title
                    title = ""
                yield line


def _paragraphs(events: Iterator[Event]) -> Iterator[str]:
    """Yield each paragraph once. A text box sits inside the paragraph that holds it."""
    open_paragraphs: list[list[str]] = []
    in_text = False
    fallback = 0  # Word repeats a text box here for old programs.
    for kind, name, _ in events:
        if name == "Fallback" and kind != "text":
            fallback += 1 if kind == "start" else -1
        elif fallback:
            continue
        elif kind == "text":
            if in_text and open_paragraphs:
                open_paragraphs[-1].append(name)
        elif name == "t":
            in_text = kind == "start"
        elif name == "p":
            if kind == "start":
                open_paragraphs.append([])
            elif (text := "".join(open_paragraphs.pop())).strip():
                yield text
        elif kind == "start" and name in {"tab", "br"} and open_paragraphs:
            open_paragraphs[-1].append("\t" if name == "tab" else "\n")


def xlsx_lines(path: Path, limit: int) -> Iterator[str]:
    """Yield each row. No row is longer than about ``limit`` characters."""
    with Office(path) as office:
        shared = _shared_strings(office, limit) if "xl/sharedStrings.xml" in office else []
        dates = _date_styles(office) if "xl/styles.xml" in office else []
        since_1904 = "xl/workbook.xml" in office and _counts_from_1904(office)
        for number, name in enumerate(office.numbered(r"xl/worksheets/sheet(\d+)\.xml"), 1):
            title = f"--- Sheet {number} ---"
            for row in _rows(office.events(name), shared, dates, since_1904, limit):
                if title:
                    yield title
                    title = ""
                yield row


def _shared_strings(office: Office, limit: int) -> list[str]:
    shared: list[str] = []
    parts: list[str] = []
    in_text = False
    for kind, name, _ in office.events("xl/sharedStrings.xml"):
        if kind == "text":
            if in_text:
                parts.append(name)
        elif name == "t":
            in_text = kind == "start"
        elif name == "si" and kind == "end":
            shared.append("".join(parts)[: limit + 1])
            parts.clear()
    return shared


def _rows(events: Iterator[Event], shared: list[str], dates: list[str], since_1904: bool, limit: int) -> Iterator[str]:
    """Join each row's values, each in its own column. Excel leaves out blank cells."""
    row: list[str] = []
    column = size = 0  # The column being filled, and the length of ``row``.
    next_column = 0
    cell: dict[str, str] = {}
    parts: list[str] = []
    in_value = False
    for kind, name, attributes in events:
        if kind == "text":
            if in_value:
                parts.append(name)
        elif name in {"v", "t"}:
            in_value = kind == "start"
        elif name == "c" and kind == "start":
            cell = attributes or {}
            parts.clear()
        elif name == "c":
            here = max(next_column, _column(cell.get("r", "")))
            next_column = here + 1
            value = _value("".join(parts), cell, shared, dates, since_1904)
            # A blank costs nothing, and one text may be repeated in every cell.
            if value and size <= limit and here < MAX_COLUMNS:
                row.append("\t" * (here - column) + value)
                size += here - column + len(value)
                column = here
        elif name == "row" and kind == "start":
            row, column, size, next_column = [], 0, 0, 0
        elif name == "row" and row:
            yield "".join(row)


def _column(reference: str) -> int:
    """Return the zero-based column of a reference such as "C2", or 0 when there is none."""
    letters = re.match(r"[A-Z]{1,3}(?=\d)", reference)
    number = 0
    for letter in letters[0] if letters else "":
        number = number * 26 + ord(letter) - 64
    return number - 1 if 0 < number <= MAX_COLUMNS else 0


def _value(text: str, cell: dict[str, str], shared: list[str], dates: list[str], since_1904: bool) -> str:
    kind = cell.get("t", "n")
    if kind == "s":
        return shared[int(text)] if text.isdecimal() and int(text) < len(shared) else text
    if kind == "b":
        return {"0": "FALSE", "1": "TRUE"}.get(text, text)
    style = cell.get("s", "")
    if kind == "n" and text and style.isdecimal() and int(style) < len(dates) and dates[int(style)]:
        return _date(text, dates[int(style)], since_1904)
    return text


def _counts_from_1904(office: Office) -> bool:
    for kind, name, attributes in office.events("xl/workbook.xml"):
        if kind == "start" and name == "workbookPr":
            return (attributes or {}).get("date1904") in {"1", "true"}
    return False


def _date_styles(office: Office) -> list[str]:
    """Return for each cell style its date and time letters, or "" for other numbers."""
    formats = dict(BUILTIN_DATES)
    styles: list[str] = []
    in_cells = False
    for kind, name, attributes in office.events("xl/styles.xml"):
        if kind == "text":
            continue
        if name == "cellXfs":
            in_cells = kind == "start"
        elif kind == "start" and name in {"numFmt", "xf"}:
            number = (attributes or {}).get("numFmtId", "")
            number = int(number) if number.isdecimal() else 0
            if name == "numFmt":
                formats[number] = _date_letters((attributes or {}).get("formatCode", ""))
            elif in_cells:
                styles.append(formats.get(number, ""))
    return styles


def _date_letters(code: str) -> str:
    # Leave out quoted words, escaped letters, and colours or languages in brackets.
    code = re.sub(r'"[^"]*"|[\\_*].|\[(?!(?:h+|m+|s+)\])[^\]]*\]', "", code.split(";")[0].lower())
    code = code.replace("am/pm", "").replace("a/p", "")
    return code if re.search(r"[ymdhs]", code) and "general" not in code else ""


def _date(text: str, letters: str, since_1904: bool) -> str:
    """Write a serial number the way a person reads it: 45000.5 is 2023-03-15 12:00."""
    try:
        seconds = round(float(text) * 86_400)
    except (ValueError, OverflowError):
        return text
    if not 0 <= seconds < 2_958_466 * 86_400:  # Up to the year 9999.
        return text
    if "[" in letters:  # A length of time, such as 30 hours.
        return f"{seconds // 3600}:{seconds // 60 % 60:02}:{seconds % 60:02}"
    clock = re.search(r"[hs]", letters)
    days = seconds // 86_400
    if since_1904:
        start = datetime(1904, 1, 1)
    elif days == 60:
        return "1900-02-29"  # A day that only Excel believes in.
    else:
        start = datetime(1899, 12, 30 if days > 60 else 31)
    moment = start + timedelta(seconds=seconds)
    time = f"{moment:%H:%M:%S}" if moment.second else f"{moment:%H:%M}"
    if clock and not re.search(r"[yd]", letters):
        return time
    day = f"{moment.year:04}-{moment:%m-%d}"
    return f"{day} {time}" if clock else day
