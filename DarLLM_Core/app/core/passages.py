"""Find the parts of a long file that matter to a question.

A model holds only some pages at once. The whole file is searched by its words,
on this computer and without another model: Arabic and English endings and
spellings are folded together, and each part is scored by how rare and how
frequent the words are (BM25).
"""
from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache

from app.core.token_budget import estimate_tokens, fit_start

GAP = "[… a part that is not shown …]"
HEADING = re.compile(r"^--- (?:(?P<kind>Page|Slide|Sheet) (?P<number>\d+)|File: ).*---$")
PIECE = 900  # Characters: a long paragraph or two.
_OVERHEAD = 40  # Tokens for the headings and gap mark around one part.

_FOLD = {
    **dict.fromkeys(range(0x064B, 0x0660)), 0x0640: None, 0x0670: None,  # Vowel marks and stretching.
    **dict.fromkeys(map(ord, "أإآٱ"), "ا"), ord("ى"): "ي", ord("ی"): "ي", ord("ک"): "ك", ord("ة"): "ه",
    ord("ؤ"): "و", ord("ئ"): "ي",
    **{ord(digit): str(value) for digits in ("٠١٢٣٤٥٦٧٨٩", "۰۱۲۳۴۵۶۷۸۹") for value, digit in enumerate(digits)},
}
_WORD = re.compile(r"\d+|[^\W\d_]+")
_ARTICLES = ("وبال", "وال", "بال", "فال", "كال", "ولل", "لل", "ال")
_ENDINGS = ("تها", "تهم", "يات", "يه", "ته", "ات", "ون", "ين", "ان", "ها", "هم", "نا", "ه", "ي")


def fold(text: str) -> str:
    return text.translate(_FOLD).lower()


# Words of a question that say nothing about where its answer is.
_COMMON = frozenset(fold("""
    وش ايش شنو ماذا ما هي هو هذا هذه هذي ذلك الي اللي الذي التي في من عن على الى إلى مع او أو و ثم هل متى كم كيف ليش
    لماذا وين اين أين مين كل بعض اي أي ان إن أن انه كان يكون قال قل لي عطني اعطني ابي ابغى أبغى تكلم اشرح وضح اكثر
    كتاب الكتاب فيه فيها عنه عنها به بها له لها ملف الملف الملفات ملفات مستند المستند بين عند لو اذا إذا يعني بس طيب لا نعم موجود
    the a an of in on at to from by for with and or is are was were be been do does did what which who whom when where why
    how this that these those it its as about tell me give explain please file document book can you i my there any
""").split())
# A message of only these words wants no file to be read or looked at.
_POLITE = frozenset(fold("""
    شكرا شكراً مشكور مشكوره تسلم تسلمين يسلمو يعطيك العافيه الله يسلمك يعافيك جزاك خير خيرا الف لك جزيلا كثير مره
    تمام طيب زين حلو ممتاز رائع جميل كفو اوكي اوك ماشي خلاص هههه ههههه هلا مرحبا السلام عليكم
    thanks thank you so much very a lot ok okay great good nice perfect cool hi hello
""").split())
_WHOLE = re.compile(
    r"لخص|ملخص|تلخيص|خلاصه|نبذه|فكره عامه|الفكره العامه|نظره عامه|summar|overview|main idea|key points|tl;?dr|gist"
)
_NUMBERS = r"(\d+)(?:\s*(-|–|الي|to|و|and)\s*(\d+))?"
_PLACES = re.compile(rf"\b(?:ال)?(?:صفحه|صفحات|صفحتين|ص|شريحه|شرايح|سلايد|سلايدات|ورقه|pages?|p|slides?|sheet)\b\.?\s*(?:رقم\s*|من\s*|from\s*)?{_NUMBERS}")
_END = re.compile(r"(?:اخر|نهايه)\s+(?:ال)?(?:صفح|شريح|سلايد|ملف|سطر|جزء)|(?:صفحه|شريحه|سلايد)\s+(?:ال)?اخير|last (?:page|slide|line|part)|end of the (?:file|document)")


@lru_cache(maxsize=200_000)
def _stem(word: str) -> str:
    if "\u0621" <= word[0] <= "\u064a":
        for article in _ARTICLES:
            if word.startswith(article) and len(word) - len(article) >= 3:
                word = word[len(article):]
                break
        for ending in _ENDINGS:
            if word.endswith(ending) and len(word) - len(ending) >= 3:
                return word[: -len(ending)]
        return word
    if word.isascii() and len(word) > 3:
        if word.endswith("ies"):
            return word[:-3] + "y"
        if word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        for ending in ("ing", "ed"):
            if word.endswith(ending) and len(word) - len(ending) >= 4:
                word = word[: -len(ending)]
                break
        return word.removesuffix("e")
    return word


@lru_cache(maxsize=200_000)
def _forms(word: str) -> tuple[str, ...]:
    """The stem of a word, then looser forms of it that count for less."""
    stem = _stem(word)
    forms = [stem]
    if word[0] in "وبلفك" and len(word) >= 5:  # A joined "and", "with", "for" or "so".
        forms.append(_stem(word[1:]))
    if "\u0621" <= word[0] <= "\u064a":
        forms += [root for form in forms if (root := _root(form))]
    return tuple(dict.fromkeys(forms))


def _root(stem: str) -> str:
    """The consonants, marked with "~": they join مشروع to مشاريع and نسلم to تسليم."""
    bare = stem[0] + re.sub("[اوي]", "", stem[1:])
    if bare[0] in "يتنا" and len(bare) >= 4:  # The person of a verb.
        bare = bare[1:]
    return f"~{bare}" if len(bare) >= 3 else ""


def terms(text: str, weight: float = 1.0) -> dict[str, float]:
    """Return the words worth searching for, each with its weight."""
    found: dict[str, float] = {}
    for word in _WORD.findall(fold(text)):
        if word in _COMMON or (word[0] == "و" and word[1:] in _COMMON) or (len(word) < 2 and not word.isdigit()):
            continue
        stem, *looser = _forms(word)
        found[stem] = weight
        for other in looser:
            found.setdefault(other, weight / 2)
    return found


@dataclass(frozen=True, slots=True)
class Query:
    terms: Mapping[str, float]
    whole: bool = False  # About the file in general, such as a summary.
    places: tuple[tuple[int, int], ...] = ()  # Page numbers the user named.
    end: bool = False
    asked: Mapping[str, float] = field(default_factory=dict)  # Those of ``terms`` that the user wrote.


def query(question: str, earlier: Iterable[str] = ()) -> Query:
    """Understand a question. Earlier ones help when it is only "and after that?"."""
    text = fold(question)
    places: tuple[tuple[int, int], ...] = ()
    for first, joint, second in _PLACES.findall(text):
        first, second = int(first), int(second or first)
        places += ((first, first), (second, second)) if joint in {"و", "and"} else ((first, second),)
    wanted = {word: 0.3 for old in earlier for word in terms(old)}
    asked = terms(_END.sub(" ", _PLACES.sub(" ", _WHOLE.sub(" ", text))))
    return Query({**wanted, **asked}, bool(_WHOLE.search(text)), places, bool(_END.search(text)), asked)


def is_polite(message: str) -> bool:
    """Return whether a message only thanks, greets or agrees."""
    words = _WORD.findall(fold(message))
    return all(word in _POLITE for word in words)


@dataclass(frozen=True, slots=True)
class Piece:
    start: int
    end: int
    file: str  # The headings above the piece, for a file in an archive and for a page.
    place: str
    number: int


class LongText:
    """A text cut into pieces, with an index of its words."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.pieces = _pieces(text)
        self._found: dict[str, list[tuple[int, int]]] = {}
        self._sizes: list[int] = []
        for index, piece in enumerate(self.pieces):
            words = _WORD.findall(fold(f"{piece.file}\n{text[piece.start:piece.end]}"))
            for form, count in Counter(form for word in words for form in _forms(word)).items():
                self._found.setdefault(form, []).append((index, count))
            self._sizes.append(len(words))
        self._average = max(1.0, sum(self._sizes) / max(1, len(self._sizes)))

    def scores(self, wanted: Mapping[str, float]) -> dict[int, float]:
        scores: dict[int, float] = {}
        covered: dict[int, float] = {}
        known = 0.0
        for term, weight in wanted.items():
            places = self._found.get(term)
            if not places:
                continue
            rare = math.log(1 + (len(self.pieces) - len(places) + 0.5) / (len(places) + 0.5))
            known += weight * rare
            for index, count in places:
                length = 0.25 + 0.75 * self._sizes[index] / self._average
                scores[index] = scores.get(index, 0.0) + weight * rare * count * 2.2 / (count + 1.2 * length)
                covered[index] = covered.get(index, 0.0) + weight * rare
        # A part with most of the words beats one that repeats a single word.
        return {index: score * (0.2 + 0.8 * covered[index] / known) for index, score in scores.items()}

    def show(self, chosen: Iterable[int]) -> str:
        """Join pieces in the order of the file, saying where each comes from."""
        parts: list[str] = []
        file = place = ""
        last = -1
        for index in sorted(set(chosen)):
            piece = self.pieces[index]
            if index != last + 1:
                parts.append(GAP)
            if piece.file and piece.file != file:
                parts.append(piece.file)
                place = ""
            if piece.place and piece.place != place:
                parts.append(piece.place)
            file, place, last = piece.file, piece.place, index
            body = self.text[piece.start:piece.end].strip("\n")
            if body:
                parts.append(body)
        if last != len(self.pieces) - 1:
            parts.append(GAP)
        return "\n".join(parts)


def _pieces(text: str) -> list[Piece]:
    pieces: list[Piece] = []
    file = place = ""
    number = 0
    start = position = 0

    def close(end: int) -> None:
        if text[start:end].strip():
            pieces.append(Piece(start, end, file, place, number))

    for line in text.splitlines(keepends=True):
        heading = HEADING.match(line.rstrip()) if line.startswith("---") else None
        if heading or position + len(line) - start > PIECE * 1.5:
            close(position)
            start = position
        position += len(line)
        if heading:
            if heading["kind"]:
                place, number = line.rstrip(), int(heading["number"])
            else:
                file, place, number = line.rstrip(), "", 0
            start = position  # Headings are written again by ``show``.
            continue
        while position - start > PIECE * 1.5:  # One endless line.
            cut = text.rfind(" ", start + PIECE // 2, start + PIECE) + 1 or start + PIECE
            close(cut)
            start = cut
        if position - start >= PIECE:
            close(position)
            start = position
    close(position)
    return pieces


def choose(texts: list[LongText], wanted: Query, tokens: int) -> list[str]:
    """Return what to show of each text, all of it together within ``tokens``."""
    chosen: list[set[int]] = [set() for _ in texts]
    left = tokens

    def take(which: int, index: int, room: int) -> int:
        """Add a piece if it fits in ``room``. Return its cost."""
        if index in chosen[which]:
            return 0
        piece = texts[which].pieces[index]
        cost = estimate_tokens(texts[which].text[piece.start:piece.end]) + _OVERHEAD
        if cost > room:
            return 0
        chosen[which].add(index)
        return cost

    # How a file starts says what it is, and holds the titles of a table's columns.
    for which, text in enumerate(texts):
        if text.pieces:
            left -= take(which, 0, left // (len(texts) - which))
    for which, text in enumerate(texts):
        for index, piece in enumerate(text.pieces):
            if any(first <= piece.number <= last for first, last in wanted.places):
                left -= take(which, index, left)
        if wanted.end and text.pieces:
            for index in range(len(text.pieces) - 1, max(-1, len(text.pieces) - 4), -1):
                left -= take(which, index, left)

    # A file often ends with its author, date or result.
    for which, text in enumerate(texts):
        if len(text.pieces) > 1:
            left -= take(which, len(text.pieces) - 1, left // 8)

    def rank(words: Mapping[str, float]) -> list[tuple[float, int, int]]:
        found = ((score, which, index) for which, text in enumerate(texts) for index, score in text.scores(words).items())
        return sorted(found, reverse=True)

    ranked = rank(wanted.terms)
    spread = wanted.whole or not (ranked or wanted.places or wanted.end)
    reserve = left // 2 if spread else 0
    found = [(which, index) for score, which, index in ranked if score >= 0.15 * ranked[0][0]]
    # An answer often starts at the end of one part and goes on in the next.
    around = [
        (which, near)
        for which, index in found[:3]
        for near in (index + 1, index - 1)
        if 0 <= near < len(texts[which].pieces)
    ]
    # Words that the model offered must not push aside what the user really wrote.
    sure = [(which, index) for _, which, index in rank(wanted.asked)[:3]]
    for which, index in sure + found[:6] + around + found[6:]:
        left -= take(which, index, left - reserve)
    if spread:
        for which, text in enumerate(texts):
            share = left // (len(texts) - which)
            left -= share
            for index in _evenly(text, share):
                share -= take(which, index, share)
            left += share
    return [
        text.show(picked) if picked else fit_start(text.text, max(0, left) // len(texts))
        for text, picked in zip(texts, chosen)
    ]


def _evenly(text: LongText, tokens: int) -> list[int]:
    """Choose pieces at equal steps, so a summary sees every region of the file."""
    count = len(text.pieces)
    cost = estimate_tokens(text.text[:20_000]) / max(1, min(len(text.text), 20_000)) * PIECE + _OVERHEAD
    wanted = min(count, max(1, int(tokens / cost)))
    return [int(step * count / wanted) for step in range(wanted)]
