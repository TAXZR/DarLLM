"""Look through the web until sources state the answer, or say that none did.

A small model does not reliably decide to search, and it believes whatever it reads. So
the steps are here and not left to it: it only writes the queries, and points at the
passages that state the answer. What counts as enough is a rule: a site that is known to
be careful, or two sites that do not belong together. The rules and wordings are data,
app/resources/web_search.json, which the phone uses too.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date
from functools import cache
from importlib.resources import files
from itertools import zip_longest
from typing import Any

from app.core.models import AIRequest
from app.core.passages import fold
from app.core.prompt_data import without_tags
from app.core.token_budget import fit_start
from app.core.turn import Turn, TurnStopped
from app.web.tavily import Tavily, WebError

logger = logging.getLogger(__name__)

Ask = Callable[[AIRequest], Iterator[str]]
_WORD = re.compile(r"[^\W_]+")
_NUMBERS = re.compile(r"\+?\(?\d[\d\s\-–./()]*\d")  # One number, or several with only gaps between them.
_YEAR = re.compile(r"(?:1[3-9]|20)\d\d")
_LIST_MARK = re.compile(r"^\s*(?:[-*•]|\d+[.)](?!\d)|(?:line|query|السطر)\s*\d*\s*:)\s*", re.IGNORECASE)


@dataclass(slots=True)
class Found:
    """state: "none" (the message needs no search), "found", "nothing", "offline", "limit", "key" or "failed"."""

    state: str = "none"
    queries: list[str] = field(default_factory=list)
    sources: list[dict[str, str]] = field(default_factory=list)  # url and title of each.
    single: bool = False  # Only one site states the answer, and it is not one that is known to be careful.
    note: str = ""  # What goes beside the question.

    def record(self) -> dict[str, Any] | None:
        """What is stored with the answer and shown under it."""
        if self.state == "none":
            return None
        return {"state": self.state, "queries": self.queries, "sources": self.sources, "single": self.single}


@cache
def rules() -> dict[str, Any]:
    return json.loads(files("app.resources").joinpath("web_search.json").read_text(encoding="utf-8"))


def _says(message: str, name: str) -> bool:
    """Return whether the message has one of these words or phrases, as whole words."""
    said = f" {' '.join(_WORD.findall(fold(message)))} "
    return any(f" {' '.join(_WORD.findall(fold(phrase)))} " in said for phrase in rules()[name])


def wish(message: str) -> str:
    """Return "yes" when the user asks for a search, "no" when the message clearly needs none, else "ask"."""
    if _says(message, "asked"):
        return "yes"
    words = _WORD.findall(fold(message))
    polite = {word for phrase in rules()["polite"] for word in fold(phrase).split()}
    if len(message) > rules()["longest"] or polite.issuperset(words):
        return "no"
    # "انا طفشان" is somebody talking, and a small model searches for it.
    feels = len(words) <= 3 and any(words[: len(start)] == start for start in (fold(one).split() for one in rules()["feeling"]))
    return "no" if feels or words[0] in map(fold, rules()["own_work"]) else "ask"


def _within(host: str, sites: list[str]) -> bool:
    return any(host == site or host.endswith("." + site) for site in sites)


def trusted(host: str) -> bool:
    labels = host.split(".")
    return (
        _within(host, rules()["trusted"])
        or host.endswith(tuple(rules()["trusted_endings"]))
        or (len(labels) > 2 and len(labels[-1]) == 2 and labels[-2] in rules()["trusted_labels"])  # moe.gov.sa, ksu.edu.sa.
    )


def owner(host: str) -> str:
    """The part of an address that one party owns: ar.wikipedia.org and en.wikipedia.org are one site."""
    labels = host.split(".")
    keep = 3 if len(labels) > 2 and len(labels[-1]) == 2 and labels[-2] in rules()["shared_labels"] else 2
    return ".".join(labels[-keep:])


def enough(hosts: list[str]) -> bool:
    return any(map(trusted, hosts)) or len({owner(host) for host in hosts}) > 1


def _of_a_person(numbers: str) -> bool:
    """Whether numbers with only gaps between them are one long number, such as 055 123 4567."""
    groups = re.findall(r"\d+", numbers)
    digits = sum(map(len, groups))
    if digits < 7:
        return False
    years = [group for group in groups if _YEAR.fullmatch(group)]
    others = [group for group in groups if group not in years]
    if 1 <= len(years) <= 2 and len(others) <= 4 and all(len(group) <= 2 for group in others):
        return False  # A date, or from one year to another.
    # Two short numbers side by side can be two products or two prices.
    return not (len(groups) == 2 and digits <= 8 and int(groups[0][0]) != 0 and max(map(len, groups)) < 7)


def impersonal(query: str) -> str:
    """Hide what looks like a phone number, an account or an address of a person."""
    query = _NUMBERS.sub(lambda found: " " if _of_a_person(found[0]) else found[0], query)
    return " ".join(word for word in query.split() if sum(map(str.isnumeric, word)) < 7 and "@" not in word)


def without_past_years(query: str, year: int) -> str:
    """A model writes the year of today beside what comes next, and finds the one that has passed."""

    def past(word: str) -> bool:  # int() reads Arabic digits too.
        return re.fullmatch(r"\d{4}", word) is not None and 2000 <= int(word) <= year

    return " ".join(word for word in query.split() if not past(word)) or query


def read_queries(answer: str) -> list[str]:
    """Return the queries that the model wrote, or none when it saw no need to search."""
    lines = [_LIST_MARK.sub("", line).strip().strip("\"'«»`").strip() for line in answer.splitlines()]
    lines = [line for line in lines if line]
    if not lines or re.fullmatch(r"\W*none\W*", lines[0], re.IGNORECASE):
        return []
    wanted = [impersonal(line)[:200] for line in lines if not re.fullmatch(r"\W*none\W*", line, re.IGNORECASE)]
    return list(dict.fromkeys(filter(None, wanted)))[:2]


def read_numbers(answer: str, count: int) -> list[int]:
    """Return the passages that the model pointed at, counted from 0."""
    numbers = [int(number) - 1 for number in re.findall(r"\d+", answer.partition("\n")[0])]
    return list(dict.fromkeys(number for number in numbers if 0 <= number < count))


def _today() -> str:
    return date.today().strftime("%A %d %B %Y")


class WebSearch:
    def __init__(self, tavily: Tavily | None = None, key: Callable[[], str] = lambda: "") -> None:
        self.tavily = tavily or Tavily()
        self.key = key

    def look(self, message: str, earlier: list[str], ask: Ask, turn: Turn, tokens: int) -> Found:
        """Search for what ``message`` asks. ``earlier`` is what was said before it, oldest first."""
        wanted = wish(message)
        if wanted == "no":
            return Found()
        turn.report("web_plan", 0)
        limits = rules()["computer"]
        queries = self._queries(message, earlier, ask, turn)
        if not queries and wanted != "yes":
            return Found()
        coming = _says(message, "coming")
        if coming:
            queries = [without_past_years(query, date.today().year) for query in queries]
        plain = impersonal(" ".join(message.split()))[:200]
        queries = list(dict.fromkeys(filter(None, [*queries, plain])))[: limits["rounds"]]

        # Old pages answer "who is the coach now" with whoever it was then.
        periods = rules()["periods"] if _says(message, "now") or any(_says(query, "now") for query in queries) else []
        result = Found("nothing")
        until = time.monotonic() + limits["seconds"]
        seen: dict[str, dict[str, Any]] = {}
        stating: list[dict[str, Any]] = []
        for query, period in zip_longest(queries, periods[: len(queries)], fillvalue=""):
            left = until - time.monotonic()
            if left <= 1:
                break
            turn.report("web", len(result.queries) + 1, words=query)
            try:
                fresh = [item for item in self._search(query, period, limits, left, turn) if item["url"] not in seen]
            except WebError as exc:
                logger.info("A web search ended: %s", exc)
                if not seen:
                    return Found(exc.code, note=f"\n\n{rules()['no_search']}")
                break  # What the searches before it brought still helps.
            result.queries.append(query)
            seen.update((item["url"], item) for item in fresh)
            if fresh:
                turn.report("web_read", len(seen))
                stating += self._stating(message, fresh, ask, turn)
            if stating and enough([item["host"] for item in stating]):
                break
        others = sorted((item for item in seen.values() if item not in stating), key=_worth, reverse=True)
        if stating:
            result.state = "found"
            result.single = not enough([item["host"] for item in stating])
        shown = (stating + others)[: limits["passages"]]
        result.sources = [{"url": item["url"], "title": item["title"]} for item in (stating or others)[:5]]
        result.note = note(result.state, shown, min(tokens, limits["tokens"]), coming)
        return result

    def _search(self, query: str, period: str, limits: dict[str, Any], left: float, turn: Turn) -> list[dict[str, Any]]:
        never = rules()["never"]
        items = _stoppable(
            lambda: self.tavily.search(
                query, key=self.key(), results=limits["results"], never=never, period=period, timeout=left, turn=turn
            ),
            turn,
        )
        items = [item for item in items if not _within(item["host"], never) and item["score"] >= rules()["score"]]
        best: list[dict[str, Any]] = []
        for item in sorted(items, key=_worth, reverse=True):
            # Two pages of one site say the same thing.
            if sum(owner(item["host"]) == owner(other["host"]) for other in best) < 2:
                best.append({**item, "content": _tidy(item["content"])[: limits["passage_letters"]]})
        return best[: limits["passages"]]

    def _queries(self, message: str, earlier: list[str], ask: Ask, turn: Turn) -> list[str]:
        before = "".join(f"Earlier: {' '.join(text.split())[:300]}\n" for text in earlier[-3:])
        answer = _ask(ask, rules()["write"], f"{before}Message: {' '.join(message.split())[:600]}", 300, turn)
        return read_queries(answer)

    def _stating(self, question: str, items: list[dict[str, Any]], ask: Ask, turn: Turn) -> list[dict[str, Any]]:
        passages = "\n\n".join(f"[{number}] {_shown(item)}" for number, item in enumerate(items, 1))
        content = f"<passages>\n{passages}\n</passages>\n\nQuestion: {question[:600]}\nNumbers:"
        return [items[number] for number in read_numbers(_ask(ask, rules()["judge"], content, 60, turn), len(items))]


def _worth(item: dict[str, Any]) -> float:
    return item["score"] + (0.2 if trusted(item["host"]) else 0.0)


def _tidy(text: str) -> str:
    return " ".join(without_tags(without_tags(text, "passages"), "result").split())


def _shown(item: dict[str, Any]) -> str:
    published = f" | published {_tidy(item['date'])}" if item["date"] else ""
    return f"{item['host']} | {_tidy(item['title'])[:120]}{published}\n{item['content']}"


def note(state: str, items: list[dict[str, Any]], tokens: int, coming: bool = False) -> str:
    """What the model reads beside the question."""
    texts = rules()
    if not items:
        return f"\n\n{texts['empty']}"
    text = "\n\n".join(map(_shown, items))
    dates = " " + texts["still_to_come"].replace("{today}", _today()) if coming else ""
    return (
        f"\n\nToday is {_today()}. The app searched the web for this question. The passages it found are below. {texts['warning']}\n"
        f"<passages>\n{fit_start(text, tokens)}\n</passages>\n\n{texts[state]}{dates}"
    )


def _ask(ask: Ask, instructions: str, message: str, letters: int, turn: Turn) -> str:
    """Ask the chat model something short beside the conversation."""
    aside = Turn()  # Its length limit must not mark the real answer as cut.
    turn.on_stop(aside.stop)
    request = AIRequest(message=message, metadata={
        "base_prompt_applied": True,
        "system_context": instructions.replace("{today}", _today()),
        "chat_messages": [{"role": "user", "content": message}],
        "turn": aside,
    })
    answer = ""
    try:
        parts = ask(request)
        try:
            for part in parts:
                answer += part
                if len(answer) > letters:
                    break
        finally:
            if hasattr(parts, "close"):
                parts.close()
    except TurnStopped:
        turn.check()
    except Exception:
        logger.warning("The model did not help with the web search.", exc_info=True)
    turn.check()
    return answer


def _stoppable(work: Callable[[], Any], turn: Turn) -> Any:
    """Run ``work`` so that a stop does not wait for the network."""
    done = threading.Event()
    turn.on_stop(done.set)
    result: list[Any] = []
    failure: list[BaseException] = []

    def run() -> None:
        try:
            result.append(work())
        except BaseException as exc:
            failure.append(exc)
        done.set()

    threading.Thread(target=run, name="web-search", daemon=True).start()
    done.wait()
    turn.check()
    if failure:
        raise failure[0]
    return result[0]
