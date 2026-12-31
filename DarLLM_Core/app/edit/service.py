"""Runs the steps on copies of the user's files. The files themselves are only read."""
from __future__ import annotations

import logging
import re
import shutil
import tempfile
import uuid
import zipfile
from pathlib import Path
from typing import Any

from app.core.turn import Turn
from app.edit import boxed
from app.edit.steps import SOUNDS, TOOLS, EditProblem, counted, kind, own_format, pages, size
from app.edit.video import Editor, Tool, clock

logger = logging.getLogger(__name__)

_MAX_FILES = 6  # More of them come as one archive.
_MAX_PARTS = 2000
_SPARE = 300_000_000
_NAMES = {"pdf": "PDF", "picture": "صورة", "recording": "فيديو أو صوت"}


class FileTools:
    def __init__(self, folder: Path, tool: Tool) -> None:
        self.folder = Path(folder)
        self.tool = tool

    def describe(self, path: str | Path, turn: Turn) -> str:
        """Tell a model what the file is, in a few words."""
        name = " ".join(Path(path).name.split())
        what = kind(path)
        if what != "pdf":
            return f"{name} ({ {'picture': 'picture', 'recording': 'video or sound'}.get(what, 'no tool for it') })"
        try:
            return f"{name} (pdf, {boxed.count(Path(path), turn)} pages)"
        except EditProblem:
            return f"{name} (pdf)"

    def run(self, steps: list[dict[str, Any]], paths: list[str], turn: Turn) -> tuple[str, list[Path]]:
        """Return what was done, as a sentence, and the new files."""
        files = [Path(path) for path in paths]
        chosen = steps[0].get("files")
        if chosen:
            if max(chosen) > len(files):
                raise EditProblem("ما فيه ملف بهالرقم.")
            files = [files[number - 1] for number in chosen]
        for path in files:
            if not path.is_file():
                raise EditProblem(f"ما لقيت «{path.name}». ممكن انحذف.")
        self.folder.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(self.folder).free < _SPARE + 2 * sum(path.stat().st_size for path in files):
            raise EditProblem("ما فيه مساحة كافية في القرص. فضي شوي وجرب مرة ثانية.")
        home = self.folder / uuid.uuid4().hex[:16]
        said = []
        with tempfile.TemporaryDirectory(prefix=".edit-", dir=self.folder) as work:
            for number, step in enumerate(steps):
                turn.check()
                place = Path(work) / str(number)
                place.mkdir()
                sentence, files = _Step(self, step, files, place, turn, first=not number).run()
                said.append(sentence)
            turn.check()
            if len(files) > _MAX_FILES:
                said.append("حطيتها كلها في ملف مضغوط واحد عشان يسهل حفظها.")
                files = [_packed(files, Path(work))]
            home.mkdir()
            results = [Path(shutil.move(path, home / path.name)) for path in files]
        return " ".join(said), results


class _Step:
    def __init__(self, tools: FileTools, step: dict[str, Any], files: list[Path], place: Path, turn: Turn, first: bool) -> None:
        self.first = first
        self.tools, self.step, self.place, self.turn = tools, step, place, turn
        takes = TOOLS[step["tool"]][0]
        self.files = [path for path in files if kind(path) in takes]
        self.left_out = [path for path in files if path not in self.files]
        if not self.files:
            wanted = " أو ".join(_NAMES[name] for name in takes)
            raise EditProblem(f"هالأداة تبي ملف {wanted}، وما لقيت واحد في ملفاتك.")

    def run(self) -> tuple[str, list[Path]]:
        sentence, made = getattr(self, f"_{self.step['tool']}")()
        if self.left_out:
            sentence += f" وتركت {'، '.join(f'«{path.name}»' for path in self.left_out)}، لأن هالأداة ما تشتغل عليه."
        return sentence, made

    def _new(self, source: Path, ending: str, suffix: str) -> Path:
        """Name a new file after its source, and never like one that is there already."""
        stem = source.stem[:80].rstrip(" .") or "ملف"
        # A second step would otherwise add a second ending.
        stem = re.sub(r" - (?:مدموج|مضغوط|معدل|معدلة|مضغوطة)$", "", stem)
        name = f"{stem} - {ending}" if ending else stem
        target, number = self.place / f"{name}{suffix}", 2
        while target.exists():
            target, number = self.place / f"{name} ({number}){suffix}", number + 1
        return target

    # PDF

    def _merge(self) -> tuple[str, list[Path]]:
        target = self._new(self.files[0], "مدموج" if len(self.files) > 1 else "", ".pdf")
        count = boxed.merge(self.files, target, self.turn)
        long = counted(count, "صفحة وحدة", "صفحتين", "صفحات", "صفحة")
        if len(self.files) == 1:
            return f"سويته لك PDF، وهو {long}.", [target]
        return f"دمجت {counted(len(self.files), 'ملف', 'ملفين', 'ملفات', 'ملف')} في PDF واحد، وهو {long}.", [target]

    def _pages(self) -> tuple[str, list[Path]]:
        made, total = [], 0
        for path in self.files:
            wanted = pages(self.step["pages"], boxed.count(path, self.turn))
            made.append(self._new(path, "صفحات مختارة", ".pdf"))
            boxed.take(path, [(wanted, made[-1])], self.turn)
            total += len(wanted)
        return f"طلعت لك الصفحات اللي تبيها بالترتيب اللي طلبته، وهي {counted(total, 'صفحة وحدة', 'صفحتين', 'صفحات', 'صفحة')}.", made

    def _delete_pages(self) -> tuple[str, list[Path]]:
        made, gone, left = [], 0, 0
        for path in self.files:
            count = boxed.count(path, self.turn)
            away = set(pages(self.step["pages"], count))
            if len(away) == count:
                raise EditProblem("كذا تنحذف كل الصفحات وما يبقى شي.")
            made.append(self._new(path, "معدل", ".pdf"))
            boxed.take(path, [([index for index in range(count) if index not in away], made[-1])], self.turn)
            gone, left = gone + len(away), left + count - len(away)
        return (f"حذفت {counted(gone, 'صفحة وحدة', 'صفحتين', 'صفحات', 'صفحة')}، "
                f"والباقي {counted(left, 'صفحة وحدة', 'صفحتين', 'صفحات', 'صفحة')}."), made

    def _rotate_pages(self) -> tuple[str, list[Path]]:
        made, total = [], 0
        for path in self.files:
            wanted = set(pages(self.step.get("pages", "1-last"), boxed.count(path, self.turn)))
            made.append(self._new(path, "معدل", ".pdf"))
            boxed.rotate(path, wanted, self.step["turn"], made[-1], self.turn)
            total += len(wanted)
        return f"دورت {counted(total, 'صفحة وحدة', 'صفحتين', 'صفحات', 'صفحة')}.", made

    def _split(self) -> tuple[str, list[Path]]:
        made, every = [], self.step["every"]
        for path in self.files:
            count = boxed.count(path, self.turn)
            if every >= count:
                raise EditProblem(f"«{path.name}» فيه {counted(count, 'صفحة وحدة', 'صفحتين', 'صفحات', 'صفحة')} بس، فما فيه شي ينقسم.")
            if count / every > _MAX_PARTS:
                raise EditProblem("كذا تطلع آلاف الملفات. خل كل جزء فيه صفحات أكثر.")
            parts = []
            for begin in range(0, count, every):
                end = min(begin + every, count)
                target = self._new(path, f"صفحة {end}" if end == begin + 1 else f"صفحات {begin + 1}-{end}", ".pdf")
                parts.append((list(range(begin, end)), target))
            boxed.take(path, parts, self.turn)
            made += [target for _, target in parts]
        return f"قسمته إلى {counted(len(made), 'ملف واحد', 'ملفين', 'ملفات', 'ملف')}.", made

    def _to_pictures(self) -> tuple[str, list[Path]]:
        made, suffix = [], f".{self.step.get('format', 'jpg')}"
        for path in self.files:
            wanted = list(dict.fromkeys(pages(self.step.get("pages", "1-last"), boxed.count(path, self.turn))))
            made += boxed.pictures(path, wanted, lambda index, path=path: self._new(path, f"صفحة {index + 1}", suffix), suffix, self.turn)
        return f"حولت {counted(len(made), 'صفحة وحدة إلى صورة', 'صفحتين إلى صور', 'صفحات إلى صور', 'صفحة إلى صور')}.", made

    # Pictures

    def _picture(self) -> tuple[str, list[Path]]:
        made, sides = [], (0, 0)
        only_format = self.step.keys() <= {"tool", "files", "format"}
        for number, path in enumerate(self.files, 1):
            self.turn.check()
            self.turn.report("edit_files", number, len(self.files))
            name = self.step.get("format") or own_format(path)
            made.append(self._new(path, "" if only_format else "معدلة", f".{name}"))
            sides = boxed.change(path, made[-1], self.step, self.turn)
        what = "حولتها إلى" if only_format else "عدلتها، وصيغتها"
        kinds = " و".join(dict.fromkeys(path.suffix[1:].upper() for path in made))
        if len(made) > 1:
            return f"خلصت {counted(len(made), 'صورة', 'صورتين', 'صور', 'صورة')}. {what} {kinds}.", made
        return f"{what} {kinds}، ومقاسها {sides[0]}×{sides[1]}.", made

    # Videos and recordings

    def _editor(self) -> Editor:
        return Editor(self.tools.tool.folder(self.turn), self.tools.tool.engine, self.turn)

    def _video(self) -> tuple[str, list[Path]]:
        editor, made, length = self._editor(), [], 0.0
        for path in self.files:
            about = editor.look(path)
            name = self.step.get("format")
            if not name:
                own = path.suffix[1:].lower()
                name = "mp4" if about.video else own if own in SOUNDS else "mp3"
            only_format = self.step.keys() <= {"tool", "files", "format"}
            made.append(self._new(path, "" if only_format else "معدل", f".{name}"))
            length = editor.change(path, made[-1], about, self.step)
        sound = made[-1].suffix[1:] in SOUNDS
        facts = [f"صيغته {made[-1].suffix[1:].upper()}", *([f"طوله {clock(length)}"] if length else []), f"حجمه {size(made[-1].stat().st_size)}"]
        if len(made) > 1:
            return f"خلصت {counted(len(made), 'ملف', 'ملفين', 'ملفات', 'ملف')}، وصيغتها {made[-1].suffix[1:].upper()}.", made
        return f"{'هذا الصوت' if sound else 'هذا الفيديو'}، {'، و'.join(facts)}.", made

    # Any file

    def _compress(self) -> tuple[str, list[Path]]:
        level = self.step.get("level", "light")
        most = round(self.step["size_mb"] * 1e6) if "size_mb" in self.step else None
        editor = self._editor() if any(kind(path) == "recording" for path in self.files) else None
        made, facts, stayed = [], [], []
        for path in self.files:
            self.turn.check()
            before = path.stat().st_size
            small = None if most and before <= most else self._smaller(path, level, most, editor)
            if small is None or small.stat().st_size >= before * 0.97:
                if small:
                    small.unlink()
                stayed.append(path)
                continue
            made.append(small)
            facts.append((before, small.stat().st_size))
        if not made:
            reason = f"أصغر من {size(most)} من الأساس" if most and all(p.stat().st_size <= most for p in stayed) else "مضغوط من الأساس، وما أقدر أصغره أكثر بدون ما يخرب"
            sentence = f"«{stayed[0].name}» {reason}. حجمه {size(stayed[0].stat().st_size)}."
            if self.first:
                raise EditProblem(sentence)
            return sentence, stayed  # The steps before this one still count.
        sentence = f"صغرته من {size(sum(a for a, _ in facts))} إلى {size(sum(b for _, b in facts))}."
        if most and any(after > most for _, after in facts):
            sentence += f" هذا أصغر شي قدرت عليه ويبقى واضح، وما وصل {size(most)}."
        if stayed:
            made += [] if self.first else stayed
            sentence += f" و{'، '.join(f'«{path.name}»' for path in stayed)} ما قدرت أصغره أكثر، فتركته."
        return sentence, made

    def _smaller(self, path: Path, level: str, most: int | None, editor: Editor | None) -> Path:
        what = kind(path)
        if what == "picture":
            return boxed.compress_picture(path, lambda name: self._new(path, "مضغوطة", f".{name}"), level, most, self.turn)
        if what == "pdf":
            target = self._new(path, "مضغوط", ".pdf")
            boxed.compress_pdf(path, target, level, self.turn)
            if most and level == "light" and target.stat().st_size > most:
                boxed.compress_pdf(path, target, "strong", self.turn)
            return target
        about = editor.look(path)
        target = self._new(path, "مضغوط", ".mp4" if about.video else ".m4a")
        editor.compress(path, target, about, level, most)
        return target


def _packed(files: list[Path], work: Path) -> Path:
    first = re.sub(r" - صفح(?:ة|ات) [\d-]+$", "", files[0].stem)
    target = work / f"{first}.zip"
    # Pictures and videos are packed tightly already.
    with zipfile.ZipFile(target, "w", zipfile.ZIP_STORED) as archive:
        for path in files:
            archive.write(path, path.name)
    return target
