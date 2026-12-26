"""Read a whole repository at one commit, from a single download.

Nothing is written to the disk and nothing in the repository is run: the archive
is read as it arrives, and only the text of its files is kept in memory.
"""
from __future__ import annotations

import http.client
import json
import re
import tarfile
import time
import zlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cached_property
from posixpath import basename

from app.core.passages import LongText
from app.core.token_budget import estimate_tokens, fit_start
from app.plugins.base import PluginError

MAX_DOWNLOAD = 60_000_000
MAX_UNPACKED = 400_000_000
MAX_SECONDS = 40.0  # An Agent step may take 60.
MAX_FILES = 30_000
MAX_FILE = 400_000
MAX_TEXT = 3_000_000

# Folders of other people's code or of generated files. They hide the project itself.
_NOISE = re.compile(
    r"(?:^|/)(?:\.git|node_modules|bower_components|vendor|third_party|dist|build|out|target|bin|obj|\.venv|venv|"
    r"__pycache__|\.next|\.gradle|\.idea|\.vs|coverage|site-packages)/"
)
_GENERATED = re.compile(
    r"(?:^|/)(?:package-lock\.json|yarn\.lock|pnpm-lock\.yaml|poetry\.lock|uv\.lock|Cargo\.lock|composer\.lock|"
    r"Gemfile\.lock|go\.sum)$|\.min\.(?:js|css)$|\.map$|\.svg$",
    re.IGNORECASE,
)
_README = re.compile(r"^readme(?:\.\w+)?$", re.IGNORECASE)
_SETUP = re.compile(
    r"^(?:package\.json|pyproject\.toml|requirements\.txt|setup\.py|Cargo\.toml|go\.mod|pom\.xml|build\.gradle(?:\.kts)?|"
    r"CMakeLists\.txt|Makefile|Dockerfile|docker-compose\.ya?ml|composer\.json|Gemfile|pubspec\.yaml|[^/]+\.csproj)$"
)
_CODE = re.compile(
    r"\.(?:py|pyi|java|kt|kts|scala|c|h|cc|cpp|cxx|hpp|cs|go|rs|swift|js|jsx|mjs|ts|tsx|vue|svelte|php|rb|dart|lua|ex|sh|ps1)$",
    re.IGNORECASE,
)
_TEST = re.compile(r"(?:^|/)(?:tests?|specs?|__tests__)/|(?:^|/)test_|[._-](?:test|spec)\.|Tests?\.\w+$")
_HIDDEN = re.compile(r"(?:^|/)\.")
# Lines that name the parts of a program, in most languages.
_DEFINES = re.compile(
    r"^\s{0,8}(?:(?:export|default|public|private|protected|internal|static|final|abstract|async|override|virtual|"
    r"inline|pub(?:\(\w+\))?|open|sealed|data|suspend|partial)\s+)*"
    r"(?:class|interface|enum|struct|trait|impl|record|object|module|namespace|def|func|fun|function|fn|type)\s+\w+"
    r"|^\s{2,8}(?:(?:public|private|protected|static|final|abstract|synchronized|override|virtual|async)\s+)+[\w<>\[\], ?.]+\s+\w+\s*\("
    r"|^(?!(?:return|else|await|yield|throw|new|assert|raise|print|del|case|goto)\b)[A-Za-z_][\w:<>*&\s]*\s+[*&]?[\w:~]+\([^;]*\)\s*(?:const\s*)?\{?\s*$"
    r"|^export\s+(?:const|let)\s+\w+"
)


@dataclass(slots=True)
class RepoFile:
    size: int
    text: str | None = None  # None for a picture, a program, or a file that is too large.


@dataclass
class Snapshot:
    repo: str
    commit: str
    files: dict[str, RepoFile] = field(default_factory=dict)
    whole: bool = True  # False when the repository was too large to read to its end.

    def texts(self) -> dict[str, str]:
        """The project's own text files, by path."""
        return {
            path: item.text
            for path, item in self.files.items()
            if item.text and not _NOISE.search(path) and not _GENERATED.search(path)
        }

    @cached_property
    def index(self) -> LongText:
        return LongText("\n".join(f"--- File: {path} ---\n{text}" for path, text in self.texts().items()))

    def about(self, terms: Mapping[str, float], tokens: int) -> str:
        """Show the parts that speak about ``terms``, within ``tokens``.

        The best files are shown whole when they fit: from half a file a model
        guesses the names in the other half.
        """
        index = self.index
        scores = index.scores(terms)
        ranked = sorted(scores, key=lambda piece: scores[piece] * _weight(index.pieces[piece].file), reverse=True)
        pieces: dict[str, list[int]] = {}
        for number, piece in enumerate(index.pieces):
            pieces.setdefault(piece.file, []).append(number)
        points: dict[str, float] = {}
        for file in dict.fromkeys(index.pieces[number].file for number in ranked):
            best = sorted((scores.get(number, 0.0) for number in pieces[file]), reverse=True)[:3]
            points[file] = sum(best) * _weight(file)
        files = sorted(points, key=lambda file: points[file], reverse=True)

        chosen: set[int] = set()
        left = tokens

        def take(numbers: list[int], room: int) -> None:
            nonlocal left
            new = [number for number in numbers if number not in chosen]
            cost = 40 + sum(estimate_tokens(index.text[index.pieces[n].start:index.pieces[n].end]) for n in new)
            if new and cost <= room:
                chosen.update(new)
                left -= cost

        for file in files[:3]:
            if points[file] >= 0.4 * points[files[0]]:
                take(pieces[file], left * 3 // 4)
        partly = [file for file in files[:2] if not chosen.issuperset(pieces[file])]
        names = fit_start("\n".join(filter(None, map(self._names, map(_path, partly)))), tokens // 8)
        left -= estimate_tokens(names)
        for number in ranked[:40]:
            if scores[number] >= 0.15 * max(scores.values()):
                take([number], left)
                if number in chosen:  # A function often goes on in the next part.
                    take([near for near in (number + 1,) if near in pieces[index.pieces[number].file]], left)
        shown = index.show(chosen or ranked[:1])
        return f"{shown}\n\nAll names in the files that are shown in part:\n{names}" if names else shown

    def readme(self) -> tuple[str, str] | None:
        found = sorted((path for path, item in self.files.items() if item.text and _README.match(path)), key=len)
        return (found[0], self.files[found[0]].text or "") if found else None

    def setup_files(self) -> dict[str, str]:
        return {path: text for path, text in self.texts().items() if _SETUP.match(path)}

    def find(self, path: str) -> list[str]:
        """Return the files that ``path`` can mean: itself, or every file with that name."""
        wanted = path.strip().strip("/").removeprefix("./")
        if wanted in self.files:
            return [wanted]
        low = wanted.lower()
        return [name for name in self.files if name.lower() == low or name.lower().endswith("/" + low)] or [
            name for name in self.files if basename(name).lower() == basename(low)
        ]

    def tree(self, folder: str = "", limit: int = 400) -> str:
        """List a folder. Deep folders are only counted when there is too much to list."""
        prefix = folder.strip("/") + "/" if folder.strip("/") else ""
        inside = [path[len(prefix):] for path in self.files if path.startswith(prefix)]
        shown = [path for path in inside if not _NOISE.search(path)]
        for depth in range(8, 0, -1):
            lines: dict[str, int] = {}
            for path in shown:
                parts = path.split("/")
                name = path if len(parts) <= depth else "/".join(parts[:depth]) + "/"
                lines[name] = lines.get(name, 0) + 1
            if len(lines) <= limit or depth == 1:
                break
        listed = [f"{name} ({count} files)" if name.endswith("/") else name for name, count in sorted(lines.items())]
        if len(listed) > limit:
            listed = [*listed[:limit], f"… and {len(listed) - limit} more"]
        if len(inside) > len(shown):
            listed.append(f"({len(inside) - len(shown)} files of libraries or build output are not listed)")
        return "\n".join(listed)

    def outline(self) -> str:
        """The lines that name classes and functions, file by file. Main files come before tests."""
        paths = sorted(self.texts(), key=lambda name: ("test" in name.lower(), name.count("/"), name))
        return "\n".join(names for path in paths if (names := self._names(path, 12)))

    def _names(self, path: str, limit: int = 60) -> str:
        if not _CODE.search(path):
            return ""
        lines = (self.files[path].text or "").splitlines()
        names = list(dict.fromkeys(line.strip()[:120] for line in lines if len(line) < 300 and _DEFINES.match(line)))
        more = [f"… {len(names) - limit} more"] if len(names) > limit else []
        return "\n".join([f"{path}:", *(f"  {name}" for name in names[:limit] + more)]) if names else ""


def _path(heading: str) -> str:
    return heading.removeprefix("--- File: ").removesuffix(" ---")


def _weight(heading: str) -> float:
    """The program itself answers better than its tests, its documents or its settings."""
    path = _path(heading)
    if _TEST.search(path) or _HIDDEN.search(path):
        return 0.3
    return 1.0 if _CODE.search(path) else 0.6


class _Limited:
    """The download, up to a size and a time. It ends early instead of failing."""

    def __init__(self, reply) -> None:
        self._reply = reply
        self._left = MAX_DOWNLOAD
        self._deadline = time.monotonic() + MAX_SECONDS
        self.cut = False

    def read(self, size: int) -> bytes:
        if self._left <= 0 or time.monotonic() > self._deadline:
            self.cut = True
            return b""
        part = self._reply.read(min(size, self._left))
        self._left -= len(part)
        return part


def read_archive(reply, repo: str, commit: str) -> Snapshot:
    source = _Limited(reply)
    snapshot = Snapshot(repo, commit)
    unpacked = characters = 0
    try:
        with tarfile.open(fileobj=source, mode="r|gz") as archive:
            for member in archive:
                unpacked += member.size
                if unpacked > MAX_UNPACKED or len(snapshot.files) >= MAX_FILES:
                    snapshot.whole = False
                    break
                # GitHub puts everything in one folder named after the commit.
                path = member.name.partition("/")[2]
                if not member.isfile() or not path:
                    continue
                item = snapshot.files[path] = RepoFile(member.size)
                if member.size > MAX_FILE or _NOISE.search(path):
                    continue
                if characters > MAX_TEXT:
                    snapshot.whole = False
                    continue
                item.text = _text(path, archive.extractfile(member).read())
                characters += len(item.text or "")
    except (OSError, http.client.HTTPException) as exc:
        if not isinstance(exc, tarfile.ReadError) and not source.cut:
            raise PluginError("plugin_offline", "The download from GitHub was interrupted.") from exc
        snapshot.whole = False
    except (tarfile.TarError, EOFError, zlib.error):
        snapshot.whole = False  # Cut in the middle; what came before it is good.
    if source.cut:
        snapshot.whole = False
    if not snapshot.files and not snapshot.whole:
        raise PluginError("plugin_failed", "The repository could not be downloaded.")
    return snapshot


def _text(path: str, data: bytes) -> str | None:
    if b"\0" in data[:8_000]:
        return None
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    if path.endswith(".ipynb"):
        try:
            cells = json.loads(text)["cells"]
            return "\n\n".join("".join(cell["source"]) for cell in cells)
        except (ValueError, KeyError, TypeError, RecursionError):
            pass
    return text.replace("\r\n", "\n")
