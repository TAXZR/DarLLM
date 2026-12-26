"""Unpacks the engines into their folders, one whole engine at a time."""
from __future__ import annotations

import shutil
import tarfile
import zipfile
from collections.abc import Iterator
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from typing import IO

from app.media.catalog import Engine


def place(engines_dir: Path, engine: Engine) -> Path:
    return engines_dir / engine.name


def is_ready(engines_dir: Path, engine: Engine) -> bool:
    """Whether some version is here. A newer one comes with the next model that is downloaded."""
    folder = place(engines_dir, engine)
    return (folder / "VERSION").is_file() and (folder / engine.program).is_file()


def is_current(engines_dir: Path, engine: Engine) -> bool:
    try:
        stamp = (place(engines_dir, engine) / "VERSION").read_text(encoding="utf-8")
    except OSError:
        return False
    return stamp == engine.stamp and is_ready(engines_dir, engine)


def install(engines_dir: Path, engine: Engine, archives: list[Path]) -> None:
    """Unpack the archives, whose SHA-256 was already checked, in the order of ``engine.parts``."""
    target = place(engines_dir, engine)
    fresh, old = (target.with_name(target.name + end) for end in (".new", ".old"))
    shutil.rmtree(fresh, ignore_errors=True)
    shutil.rmtree(old, ignore_errors=True)
    fresh.mkdir(parents=True)
    for part, archive in zip(engine.parts, archives, strict=True):
        missing = set(part.take)
        for name, stream in _members(archive):
            wanted = {pattern for pattern in part.take if fnmatchcase(name, pattern)}
            if wanted:
                missing -= wanted
                # The last piece of the name only, so nothing can land outside the folder.
                with (fresh / PurePosixPath(name).name).open("wb") as output:
                    shutil.copyfileobj(stream, output)
        if missing:
            raise ValueError(f"The archive of {engine.name} lacks {', '.join(sorted(missing))}.")
    (fresh / "VERSION").write_text(engine.stamp, encoding="utf-8", newline="")
    if target.exists():
        target.rename(old)
    fresh.rename(target)
    shutil.rmtree(old, ignore_errors=True)


def _members(archive: Path) -> Iterator[tuple[str, IO[bytes]]]:
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as files:
            for item in files.infolist():
                if not item.is_dir():
                    with files.open(item) as stream:
                        yield item.filename, stream
        return
    with tarfile.open(archive) as files:
        for item in files:
            if item.isfile():
                yield item.name, files.extractfile(item)
