"""Turns a written answer into words to say: without its signs, numbers in words, in short pieces."""
from __future__ import annotations

import re

MAX_LETTERS = 280  # About twenty seconds of speech, so the first piece is heard soon.
_ARABIC = re.compile("[\u0620-\u064a]")
_LATIN = re.compile("[A-Za-z]")

_CODE = re.compile(r"^[ \t]*(```|~~~).*?(^[ \t]*\1[ \t]*$|\Z)", re.MULTILINE | re.DOTALL)
_MATHS = re.compile(r"\$\$.*?\$\$|\\\[.*?\\\]", re.DOTALL)
_TABLE_LINE = re.compile(r"^[ \t]*\|?[ \t:|-]*-{3}[ \t:|-]*$", re.MULTILINE)
_TABLE_ROW = re.compile(r"^[ \t]*\|(.*)\|[ \t]*$", re.MULTILINE)
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_ADDRESS = re.compile(r"https?://\S+")
_LINE_START = re.compile(r"^[ \t]*(#{1,6}|>|[-*+]|\d{1,3}[.)])[ \t]+", re.MULTILINE)
_SIGNS = re.compile("[*_`~#<>{}\\[\\]\\\\^=]|[\U0001f000-\U0001faff\u2190-\u21ff\u2500-\u27bf\u2b00-\u2bff\ufe0f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")
_NUMBER = re.compile(r"(?<![A-Za-z0-9_.])(-?)(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?(?![A-Za-z0-9_])(\s*%)?")
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩٪٫", "0123456789%.")

_ONES = ("صفر", "واحد", "اثنين", "ثلاثة", "أربعة", "خمسة", "ستة", "سبعة", "ثمانية", "تسعة", "عشرة", "أحد عشر",
         "اثنا عشر", "ثلاثة عشر", "أربعة عشر", "خمسة عشر", "ستة عشر", "سبعة عشر", "ثمانية عشر", "تسعة عشر")
_TENS = ("", "", "عشرين", "ثلاثين", "أربعين", "خمسين", "ستين", "سبعين", "ثمانين", "تسعين")
_HUNDREDS = ("", "مئة", "مئتين", "ثلاثمئة", "أربعمئة", "خمسمئة", "ستمئة", "سبعمئة", "ثمانمئة", "تسعمئة")
_GROUPS = ((10**9, "مليار", "مليارين", "مليارات"), (10**6, "مليون", "مليونين", "ملايين"), (1000, "ألف", "ألفين", "آلاف"))


def language(text: str) -> str:
    arabic, latin = len(_ARABIC.findall(text)), len(_LATIN.findall(text))
    if not arabic and not latin:
        return "na"  # The model finds out by itself.
    # An Arabic sentence with some English names in it is Arabic.
    return "ar" if arabic * 3 >= latin else "en"


def number(value: int) -> str:
    """Write a number in Arabic words, below a thousand billion."""
    if value < 20:
        return _ONES[value]
    said = []
    for size, one, two, some in _GROUPS:
        count, value = divmod(value, size)
        if count:
            said.append(one if count == 1 else two if count == 2 else f"{number(count)} {some if count <= 10 else one}")
    hundreds, rest = divmod(value, 100)
    if hundreds:
        said.append(_HUNDREDS[hundreds])
    if 0 < rest < 20:
        said.append(_ONES[rest])
    elif rest:
        said += [_ONES[rest % 10]] * bool(rest % 10) + [_TENS[rest // 10]]
    return " و".join(said)


def _say_number(match: re.Match[str]) -> str:
    minus, whole, fraction, percent = match.groups()
    digits = whole.replace(",", "")
    if len(digits) > 12 or (len(digits) > 1 and digits[0] == "0"):  # A phone number or a code.
        said = " ".join(_ONES[int(digit)] for digit in digits)
    else:
        said = number(int(digits))
    if fraction:
        zeros = len(fraction) - len(fraction.lstrip("0"))
        rest = fraction[zeros:]
        parts = [_ONES[0]] * zeros + ([number(int(rest))] if 0 < len(rest) <= 3 else [_ONES[int(digit)] for digit in rest])
        said += " فاصلة " + " ".join(parts)
    # A sign before a number is often a hyphen, as in "2020-2024", so only a clear minus is said.
    return ("ناقص " if minus else "") + said + (" بالمئة" if percent else "")


def clean(text: str) -> str:
    text = _CODE.sub("\n", text)
    text = _MATHS.sub("\n", text)
    text = _TABLE_LINE.sub("", text)
    text = _LINK.sub(r"\1", text)
    text = _ADDRESS.sub("", text)
    text = _LINE_START.sub("", text)
    text = _TABLE_ROW.sub(lambda row: ", ".join(cell.strip() for cell in row[1].split("|") if cell.strip()), text)
    return _SIGNS.sub(" ", text)


def pieces(text: str) -> list[str]:
    """Return what to say, cut between sentences into short pieces."""
    said: list[str] = []
    for line in clean(text).splitlines():
        line = " ".join(line.split())
        if not any(map(str.isalnum, line)):
            continue
        if language(line) == "ar":
            line = re.sub(r"(\d{1,2}):(\d{2})\b", r"\1 و \2", line.translate(_DIGITS))
            line = _NUMBER.sub(_say_number, line)
        for sentence in re.split(r"(?<=[.!?؟؛…])\s+", line):
            for piece in _short(sentence):
                if not any(map(str.isalnum, piece)):
                    continue
                joined = f"{said[-1]} {piece}" if said else piece
                if said and len(joined) <= MAX_LETTERS and language(said[-1]) == language(piece):
                    said[-1] = joined
                else:
                    said.append(piece)
        # A line without an ending, such as a title or a list item, needs its pause.
        if said and said[-1][-1].isalnum():
            said[-1] += "."
    return said


def _short(sentence: str) -> list[str]:
    parts = []
    while len(sentence) > MAX_LETTERS:
        cut = max(sentence.rfind(mark, 0, MAX_LETTERS) for mark in ("،", ",", ":", "-"))
        cut = cut if cut > MAX_LETTERS // 3 else sentence.rfind(" ", 0, MAX_LETTERS)
        cut = cut if cut > 0 else MAX_LETTERS - 1
        parts.append(sentence[: cut + 1].strip())
        sentence = sentence[cut + 1:].strip()
    return [*parts, sentence] if sentence else parts
