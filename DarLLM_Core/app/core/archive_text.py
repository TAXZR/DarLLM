"""Read the files inside an archive: zip, 7z, rar and tar with its compressions.

Python opens zip and tar itself, and libarchive the others. Nothing is unpacked
under a name that the archive chose, and everything is counted, because a small
archive can unpack without end.
"""
from __future__ import annotations

import bz2
import gzip
import logging
import lzma
import re
import secrets
import shutil
import tarfile
import tempfile
import zipfile
import zlib
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import IO, NamedTuple

from app.core import libarchive
from app.core.file_types import NOT_READ, UnreadableFile
from app.core.turn import Turn

logger = logging.getLogger(__name__)

_COMPRESSED = {".gz": gzip.open, ".bz2": bz2.open, ".xz": lzma.open}
_MARKS = {b"\x1f\x8b": ".gz", b"BZh": ".bz2", b"\xfd7zXZ": ".xz", b"\x5d\x00\x00": ".xz"}
_FOREIGN = {".7z", ".rar"}

MAX_FILES = 5_000
MAX_FILE_BYTES = 100_000_000
MAX_TOTAL_BYTES = 500_000_000
MAX_ENTRIES = 100_000  # With the folders and links, which are not read.
MAX_SCANNED_BYTES = 1_000_000_000  # Unpacked only to reach the next file of a compressed tar.
MAX_NAME_BYTES = 1 << 20  # A tar can say that the name of a file takes gigabytes.
MAX_DEPTH = 3  # An archive in an archive in an archive.
MAX_LISTED = 300
CHUNK = 1 << 20
# Folders that programs make. They would bury the user's own files.
_JUNK = re.compile(r"(?:^|/)(?:__MACOSX|\.git|node_modules|__pycache__|\.venv|venv|\.DS_Store|Thumbs\.db|desktop\.ini)(?:/|$)")


class Member(NamedTuple):
    name: str
    open: Callable[[], IO[bytes]]


def archive_text(
    path: Path,
    limit: int,
    read: Callable[[Path, int], str],
    turn: Turn,
) -> tuple[str, bool]:
    """Return a list of the files, then the text of each. ``read`` reads one unpacked file."""
    names: list[str] = []
    parts: list[str] = []
    used = unpacked = skipped = 0
    cut = False
    broken = ""
    with _scratch() as folder, closing(members(path, turn)) as found:
        while True:
            try:
                member = next(found, None)
            except UnreadableFile as exc:
                if not names:
                    raise
                broken = str(exc)  # What came before the damage is still good.
                break
            if member is None:
                break
            turn.check()
            if _JUNK.search(member.name):
                skipped += 1
                continue
            if len(names) >= MAX_FILES or used >= limit or unpacked >= MAX_TOTAL_BYTES:
                cut = True
                break
            turn.report("archive", len(names) + 1)
            target = folder / f"file{_suffix(member.name)}"
            try:
                _unpack(member, target, min(MAX_FILE_BYTES, MAX_TOTAL_BYTES - unpacked), turn)
                text = read(target, limit - used)
            except UnreadableFile as exc:
                names.append(f"{member.name} ({NOT_READ} {exc})")
                continue
            finally:
                if target.exists():
                    unpacked += target.stat().st_size
                    target.unlink()
            names.append(member.name)
            # A nested archive already has headings; they get the path that leads to them.
            text = re.sub(r"^--- File: ", lambda _: f"--- File: {member.name}/", text, flags=re.MULTILINE)
            parts.append(f"--- File: {member.name} ---\n{text}")
            used += len(text)
    if not names:
        raise UnreadableFile("empty", "The archive has no files in it.")
    listed = names[:MAX_LISTED]
    more = len(names) - len(listed)
    head = f"This archive has {'at least ' if cut else ''}{len(names)} files:\n" + "\n".join(listed)
    if more:
        head += f"\n(and {more} more)"
    if broken:
        head += f"\n(the rest is {NOT_READ} {broken})"
    if skipped:
        head += f"\n({skipped} files of programs and the system, such as node_modules, were left out)"
    return "\n\n".join([head, *parts]), cut


@contextmanager
def _scratch() -> Iterator[Path]:
    """Python's own temporary folder names its user only, so a program in a box could not use it."""
    folder = Path(tempfile.gettempdir()) / f"darllm-archive-{secrets.token_hex(8)}"
    folder.mkdir()
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def listing(path: Path) -> str:
    """Return the names in an archive without unpacking the files."""
    names: list[str] = []
    with closing(members(path)) as found:
        while len(names) < MAX_FILES:
            try:
                member = next(found, None)
            except UnreadableFile:
                if not names:
                    raise
                names.append("…")  # What came before the damage is still good.
                break
            if member is None:
                break
            names.append(member.name)
        else:
            names.append("…")
    if not names:
        raise UnreadableFile("empty", "The archive has no files in it.")
    return "\n".join(names)


def members(path: Path, turn: Turn | None = None) -> Iterator[Member]:
    """Yield the files of an archive. Each must be read before the next is asked for."""
    suffix = path.suffix.lower()
    try:
        if suffix == ".zip":
            yield from _zip(path)
        elif suffix in _FOREIGN:
            yield from _foreign(path)
        else:
            yield from _tar(path, suffix, turn or Turn())
    except UnreadableFile:
        raise
    except (zipfile.BadZipFile, tarfile.TarError, lzma.LZMAError, zlib.error, EOFError, OSError, ValueError, RecursionError) as exc:
        raise _damaged() from exc


def _damaged() -> UnreadableFile:
    return UnreadableFile("damaged", "The archive is damaged or incomplete.")


def _locked() -> UnreadableFile:
    return UnreadableFile("encrypted", "This archive is protected with a password.")


def _zip(path: Path) -> Iterator[Member]:
    with zipfile.ZipFile(path) as archive:
        items = [item for item in archive.infolist() if not item.is_dir()]
        if any(item.flag_bits & 1 for item in items):
            raise _locked()
        usual = {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA}
        if all(item.compress_type in usual for item in items):
            for item in items:
                yield Member(_clean(_zip_name(item)), lambda item=item: archive.open(item))
            return
    yield from _foreign(path)


def _zip_name(item: zipfile.ZipInfo) -> str:
    """Python reads a name without the UTF-8 mark as old American; Arabic programs meant otherwise."""
    if item.flag_bits & 0x800 or item.filename.isascii():
        return item.filename
    raw = item.filename.encode("cp437", errors="replace")
    for encoding in ("utf-8", "cp720", "cp1256"):
        try:
            name = raw.decode(encoding)
        except UnicodeDecodeError:
            continue
        if encoding == "utf-8" or re.search("[\u0620-\u064a]{2}", name):
            return name
    return item.filename


class _Scanned:
    """What a compressed tar unpacks to, up to a limit. Without one, a small file can keep us busy for hours."""

    def __init__(self, stream: IO[bytes], turn: Turn) -> None:
        self._stream, self._turn, self._left = stream, turn, MAX_SCANNED_BYTES

    def read(self, size: int) -> bytes:
        self._turn.check()
        data = self._stream.read(size)
        self._left -= len(data)
        if self._left < 0:
            raise _too_large()
        return data


class _Tar(tarfile.TarFile):
    for_all = for_one = 0  # Bytes of names and notes, about every file and about the next one.


class _Header(tarfile.TarInfo):
    """Python reads the long name of a file and a list of its holes into memory, however large they say they are."""

    _LONG = {tarfile.XHDTYPE, tarfile.SOLARIS_XHDTYPE, tarfile.GNUTYPE_LONGNAME, tarfile.GNUTYPE_LONGLINK}

    def _proc_member(self, archive):
        if self.type == tarfile.XGLTYPE:
            archive.for_all += self.size
        elif self.type in self._LONG:
            archive.for_one += self.size
        if archive.for_all > MAX_NAME_BYTES or archive.for_one > MAX_NAME_BYTES:
            raise _too_large()
        if self.type == tarfile.GNUTYPE_SPARSE:
            raise _too_large()
        return super()._proc_member(archive)

    def _proc_gnusparse_10(self, *_):
        raise _too_large()


def _too_large() -> UnreadableFile:
    return UnreadableFile("too_large", "It is too large to read.")


def _tar(path: Path, suffix: str, turn: Turn) -> Iterator[Member]:
    with path.open("rb") as file:
        start = file.read(6)
    kind = next((kind for mark, kind in _MARKS.items() if start.startswith(mark)), None)
    if kind is None:
        # Python jumps over what nobody reads.
        with _Tar.open(path, "r:", tarinfo=_Header) as archive:
            yield from _tar_members(archive, turn)
        return
    with _COMPRESSED[kind](path, "rb") as stream:
        try:
            archive = _Tar.open(fileobj=_Scanned(stream, turn), mode="r|", tarinfo=_Header)
        except tarfile.ReadError:
            if suffix not in _COMPRESSED:
                raise
            archive = None
        if archive:
            with archive:
                yield from _tar_members(archive, turn)
            return
    # One compressed file, such as notes.txt.gz.
    yield Member(_clean(path.stem), lambda: _COMPRESSED[kind](path, "rb"))


def _tar_members(archive: _Tar, turn: Turn) -> Iterator[Member]:
    count = 0
    while item := archive.next():
        turn.check()
        count += 1
        if count > MAX_ENTRIES:
            raise _too_large()
        archive.members.clear()  # It would keep every one of them.
        archive.for_one = 0
        if item.isfile():
            yield Member(_clean(item.name), lambda item=item: archive.extractfile(item))


def _foreign(path: Path) -> Iterator[Member]:
    lib = libarchive.library()
    if lib is None:
        kind = path.suffix.lower()
        raise UnreadableFile("unsupported", f"This computer has nothing that opens {kind} archives. A zip archive works.")
    try:
        for entry in libarchive.entries(lib, path):
            yield Member(_clean(entry.name), lambda entry=entry: entry)
    except libarchive.ArchiveError as exc:
        logger.warning("The archive could not be read: %s", exc)
        raise _locked() if exc.locked else _damaged() from exc


def _clean(name: str) -> str:
    return " ".join(name.replace("\\", "/").removeprefix("./").split()) or "?"


def _suffix(name: str) -> str:
    found = re.search(r"\.[A-Za-z0-9]{1,8}$", name)
    return found[0].lower() if found else ""


def _unpack(member: Member, target: Path, limit: int, turn: Turn) -> None:
    size = 0
    try:
        with member.open() as source, target.open("wb") as copy:
            while block := source.read(CHUNK):
                turn.check()
                copy.write(block)
                size += len(block)
                if size > limit:
                    raise UnreadableFile("too_large", "It is too large to read.")
    except (zipfile.BadZipFile, tarfile.TarError, lzma.LZMAError, zlib.error, EOFError, OSError, ValueError, libarchive.ArchiveError) as exc:
        if isinstance(exc, libarchive.ArchiveError):
            reason = "It is protected with a password." if exc.locked else "It is damaged, or protected with a password."
            raise UnreadableFile("encrypted" if exc.locked else "damaged", reason) from exc
        raise UnreadableFile("damaged", "It is damaged.") from exc
