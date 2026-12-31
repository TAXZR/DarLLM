"""The steps for PDF files and pictures, as the rest of Core calls them.

``pdf.py`` and ``picture.py`` do the work, but only inside the reader. Here their
results get their real names and places.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from app.core.file_types import UnreadableFile
from app.core.turn import Turn
from app.edit.steps import PICTURES, EditProblem
from app.reader.box import GB
from app.reader.client import ask, move

_EFFORT = {"memory": 4 * GB, "quiet": 900.0, "longest": 7200.0}
_PROBLEMS = {
    "reader_crashed": "وقفت الأداة عند {}، فما تعدل شي. ممكن الملف خربان أو فيه شي مشبوه. DarLLM شغال عادي وملفك مثل ما هو.",
    "reader_slow": "{} أخذ وقت أطول من اللازم، فوقفته. ملفك مثل ما هو.",
    "reader_memory": "{} يحتاج ذاكرة أكثر من المسموح لملف واحد، فوقفته. ملفك مثل ما هو.",
    "reader_disk": "اللي طلع من {} ملا القرص، فوقفته ومسحته. فضي مساحة وجرب. ملفك مثل ما هو.",
    "reader_refused": "الويندوز ما سمح بتشغيل الأداة المعزولة اللي تفتح الملفات، وما أفتح {} بدونها. التفاصيل في ملف السجل: logs\\darllm.log",
}


@contextmanager
def explained(*paths: Path) -> Iterator[None]:
    """Tell the user, who pressed a button, what went wrong with these files."""
    try:
        yield
    except UnreadableFile as exc:
        name = f"«{paths[0].name}»" if len(paths) == 1 else "الملفات"
        raise EditProblem(_PROBLEMS.get(exc.code, "{} خربان، فما قدرت أفتحه.").format(name)) from exc


def _ask(task: str, paths: list[Path], turn: Turn, **more: Any) -> Any:
    with explained(*paths):
        return ask(task, paths, turn=turn, **_EFFORT, **more)


def count(path: Path, turn: Turn) -> int:
    return int(_ask("pdf_count", [path], turn))


def take(path: Path, parts: list[tuple[list[int], Path]], turn: Turn) -> None:
    """Write a PDF for each part: these pages, in this order, to this file."""
    _ask("pdf_take", [path], turn, parts=[wanted for wanted, _ in parts],
         keep=lambda box, _: [move(box, f"{number}.pdf", target) for number, (_, target) in enumerate(parts)])


def rotate(path: Path, wanted: set[int], degrees: int, target: Path, turn: Turn) -> None:
    _ask("pdf_rotate", [path], turn, wanted=sorted(wanted), degrees=degrees, keep=lambda box, _: move(box, "0.pdf", target))


def merge(paths: list[Path], target: Path, turn: Turn) -> int:
    def keep(box, pages: Any) -> int:
        move(box, "0.pdf", target)
        return int(pages)

    return _ask("pdf_merge", paths, turn, keep=keep)


def pictures(path: Path, wanted: list[int], name: Callable[[int], Path], suffix: str, turn: Turn) -> list[Path]:
    """Write each page as a picture, to the file that ``name`` gives for it."""
    return _ask("pdf_pictures", [path], turn, wanted=wanted, suffix=suffix,
                keep=lambda box, _: [move(box, f"{index}{suffix}", name(index)) for index in wanted])


def compress_pdf(path: Path, target: Path, level: str, turn: Turn) -> None:
    _ask("pdf_compress", [path], turn, level=level, keep=lambda box, _: move(box, "0.pdf", target))


def change(path: Path, target: Path, step: dict[str, Any], turn: Turn) -> tuple[int, int]:
    def keep(box, size: Any) -> tuple[int, int]:
        width, height = map(int, size)
        move(box, f"0{target.suffix}", target)
        return width, height

    return _ask("picture_change", [path], turn, suffix=target.suffix, step=step, keep=keep)


def compress_picture(path: Path, name: Callable[[str], Path], level: str, most: int | None, turn: Turn) -> Path:
    def keep(box, made: Any) -> Path:
        kind = str(made).removeprefix("0.")
        if kind not in PICTURES:
            raise EditProblem(f"«{path.name}» خربانة، فما قدرت أفتحها.")
        return move(box, f"0.{kind}", name(kind))

    return _ask("picture_compress", [path], turn, level=level, most=most, keep=keep)
