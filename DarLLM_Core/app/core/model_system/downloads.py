"""Brings models into the models folder: downloads from the list, and files the user has.

One at a time, in the background. A download that was cut goes on from where it
stopped, also after DarLLM was closed: its .part file is all that it needs.
"""
from __future__ import annotations

import errno
import hashlib
import logging
import os
import shutil
import threading
import time
import urllib.error
import urllib.request
import weakref
from collections.abc import Callable
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path

from app.core.errors import DiskFull, ModelBusy, NotAModel
from app.core.model_system.catalog import (
    CatalogFile,
    CatalogModel,
    downloaded,
    folder,
    part_of,
)
from app.core.model_system.gguf import InvalidGGUF, read_metadata
from app.core.model_system.gguf_library import SHARD, is_model, is_projector

logger = logging.getLogger(__name__)

_CHUNK = 1024 * 1024
_SPARE = 1024**3  # Never fill the disk to the brim.
_WAITS = (1, 2, 4, 8, 15, 30, 30, 30)  # Between tries, while the connection brings nothing.


# Chat models, media models and FFmpeg can arrive at the same time, on the same disk.
_everyone: weakref.WeakSet[ModelDownloads] = weakref.WeakSet()
_room = threading.Lock()


class _Stopped(Exception):
    """The user paused, or DarLLM is closing."""


class _Damaged(Exception):
    """The file is not the one in the list."""


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith("https://"):
            raise urllib.error.HTTPError(newurl, code, "The server sent us to an address without https.", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@dataclass(slots=True)
class Job:
    id: str  # The model in the list, or the name of the user's own file.
    kind: str  # "download" or "add"
    total: int
    done: int = 0
    state: str = "running"  # Then "checking", and at the end "done", "paused" or "failed".
    error: str | None = None  # A code that the screens can explain.
    speed: float = 0.0  # Bytes each second, lately.


class ModelDownloads:
    def __init__(self, models_dir: Path, on_added: Callable[[], None]) -> None:
        self.models_dir = Path(models_dir)
        self.on_added = on_added
        self.opener = urllib.request.build_opener(_HttpsOnly)
        self.waits = _WAITS
        self.job: Job | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._mark = (0.0, 0)
        self._promised = 0  # Bytes on the disk that the running job still needs, once nothing of it was here.
        _everyone.add(self)

    @property
    def active(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def download(self, model: CatalogModel) -> None:
        done = downloaded(self.models_dir, model)
        self._begin(Job(model.id, "download", model.size, done), model.size - done, lambda: self._download(model))

    def add(self, paths: list[Path]) -> None:
        """Bring in one model that the user has: its file, or its parts, and its projector if it has one."""
        name = self._check_own(paths)
        target = self.models_dir / name
        number = 2
        while target.exists():
            target = self.models_dir / f"{name} {number}"
            number += 1
        size = sum(path.stat().st_size for path in paths)
        same_disk = self.models_dir.is_dir() and all(p.stat().st_dev == self.models_dir.stat().st_dev for p in paths)
        self._begin(Job(name, "add", size), 0 if same_disk else size, lambda: self._add(paths, target))

    def pause(self, wait: float = 10.0) -> None:
        """Stop, and keep what is already here."""
        self._stop.set()
        if self._thread:
            self._thread.join(wait)

    def discard(self, model: CatalogModel) -> None:
        """Delete an unfinished download."""
        if self.active and self.job and self.job.id == model.id:
            self.pause()
        with self._lock:
            if self.active and self.job and self.job.id == model.id:
                raise ModelBusy("The download has not stopped yet.")
            place = folder(self.models_dir, model)
            if (place / model.files[-1][0]).is_file():
                raise ModelBusy("This model is complete. Remove it as a model instead.")
            for name, _ in model.files:
                (place / name).unlink(missing_ok=True)
                part_of(place / name).unlink(missing_ok=True)
            remove_if_empty(place)
            if self.job and self.job.id == model.id:
                self.job = None

    def _begin(self, job: Job, needed: int, work: Callable[[], None]) -> None:
        with self._lock:
            if self.active:
                raise ModelBusy("Another model is on its way. Wait for it or pause it.")
            self.models_dir.mkdir(parents=True, exist_ok=True)
            with _room:
                others = sum(item.still_needed() for item in list(_everyone) if item is not self and item.shares_disk(self))
                if needed and shutil.disk_usage(self.models_dir).free < needed + others + _SPARE:
                    raise DiskFull("There is not enough free space on the disk for this model.")
                self._stop.clear()
                self.job = job
                self._mark = (time.monotonic(), job.done)
                self._promised = needed + job.done
                self._thread = threading.Thread(target=self._run, args=(job, work), name="darllm-models", daemon=True)
                self._thread.start()

    def still_needed(self) -> int:
        """Return the bytes that the running job will still write, or zero without one."""
        job = self.job
        return max(0, self._promised - job.done) if self.active and job else 0

    def shares_disk(self, other: ModelDownloads) -> bool:
        try:
            return self.models_dir.stat().st_dev == other.models_dir.stat().st_dev
        except OSError:
            return False

    def _run(self, job: Job, work: Callable[[], None]) -> None:
        try:
            work()
            self.on_added()
            job.state = "done"
        except _Stopped:
            job.state = "paused"
        except Exception as exc:
            logger.warning("The model %s did not arrive.", job.id, exc_info=exc)
            job.error = _reason(exc)
            job.state = "failed"
        finally:
            job.speed = 0.0

    def _count(self, size: int) -> None:
        self.job.done += size
        now, (since, before) = time.monotonic(), self._mark
        if now - since >= 1:
            speed = (self.job.done - before) / (now - since)
            self.job.speed = speed if not self.job.speed else 0.8 * self.job.speed + 0.2 * speed
            self._mark = (now, self.job.done)
        if self._stop.is_set():
            raise _Stopped()

    # Downloads

    def _download(self, model: CatalogModel) -> None:
        for name, file in model.files:
            path = folder(self.models_dir, model) / name
            if not path.is_file():
                path.parent.mkdir(parents=True, exist_ok=True)
                self._fetch(file, part_of(path))
                _publish(part_of(path), path)

    def _fetch(self, file: CatalogFile, part: Path) -> None:
        digest = hashlib.sha256()
        if part.is_file():
            self.job.state = "checking"
            with part.open("rb") as stream:
                while data := stream.read(_CHUNK):
                    digest.update(data)
                    if self._stop.is_set():
                        raise _Stopped()
            self.job.state = "running"
        failures = 0
        with part.open("ab") as output:
            while output.tell() < file.size:
                before = output.tell()
                try:
                    self._receive(file, output, digest)
                except urllib.error.HTTPError as exc:
                    if exc.code < 500 and exc.code not in {408, 429}:
                        raise
                    reason = exc
                except (OSError, HTTPException) as exc:
                    if _disk_failed(exc):
                        raise
                    reason = exc
                else:
                    reason = ConnectionError("The connection ended early.")
                if output.tell() >= file.size:
                    break
                failures = 0 if output.tell() > before else failures + 1
                if failures > len(self.waits):
                    raise reason
                self.job.speed = 0.0
                if self._stop.wait(self.waits[max(0, failures - 1)]):
                    raise _Stopped()
        if part.stat().st_size != file.size or digest.hexdigest() != file.sha256:
            self.job.done -= min(part.stat().st_size, file.size)
            part.unlink()
            raise _Damaged()

    def _receive(self, file: CatalogFile, output, digest) -> None:
        start = output.tell()
        request = urllib.request.Request(file.url, headers={"User-Agent": "DarLLM", "Accept-Encoding": "identity"})
        if start:
            request.add_header("Range", f"bytes={start}-")
        with self.opener.open(request, timeout=30) as response:
            if start and not (
                response.status == 206 and str(response.headers.get("Content-Range")).startswith(f"bytes {start}-")
            ):
                # The server cannot go on from the middle, so read past what we have.
                left = start
                while left:
                    data = response.read1(min(_CHUNK, left))
                    if not data:
                        return
                    left -= len(data)
                    if self._stop.is_set():
                        raise _Stopped()
            while output.tell() < file.size:
                data = response.read1(min(_CHUNK, file.size - output.tell()))
                if not data:
                    return
                _write(output, data)
                digest.update(data)
                self._count(len(data))

    # The user's own files

    def _check_own(self, paths: list[Path]) -> str:
        """Return a name for the model, or say why these files are not one."""
        if len({path.name.casefold() for path in paths}) != len(paths):
            raise NotAModel("Two of these files have the same name. Choose the files of one model.")
        models = []
        for path in paths:
            try:
                info = read_metadata(path) if path.suffix.lower() == ".gguf" else {}
            except InvalidGGUF:
                info = {}
            if is_model(info):
                models.append(path)
            elif not is_projector(info):
                shard = SHARD.search(path.stem)
                if not shard or not info:
                    raise NotAModel(f"{path.name} is not a GGUF model.")
        first = {SHARD.sub("", path.stem) for path in models}
        if len(first) != 1:
            raise NotAModel("Choose the files of one model.")
        shard = SHARD.search(models[0].stem)
        if shard and {int(SHARD.search(p.stem)[1]) for p in paths if SHARD.search(p.stem)} != set(range(1, int(shard[2]) + 1)):
            raise NotAModel("Some parts of this model are missing. Choose all of them together.")
        if any(self.models_dir.resolve() in path.resolve().parents for path in paths):
            raise NotAModel("This model is already in the models folder.")
        return first.pop()

    def _add(self, paths: list[Path], target: Path) -> None:
        # Outside the name that the library reads, until every file is there.
        target.mkdir(parents=True)
        try:
            for path in paths:
                part = part_of(target / path.name)
                try:
                    os.link(path, part)  # At once, and with no second copy, on the same disk.
                    self._count(path.stat().st_size)
                except OSError:
                    # Never over a file that is there: it may be a link to one of the user's own files.
                    with path.open("rb") as source, part.open("xb") as output:
                        while data := source.read(_CHUNK):
                            _write(output, data)
                            self._count(len(data))
            for path in paths:
                _publish(part_of(target / path.name), target / path.name)
        except BaseException:
            shutil.rmtree(target, ignore_errors=True)
            raise


class _DiskError(OSError):
    """Writing failed. Trying the connection again does not help."""


def _write(output, data: bytes) -> None:
    try:
        output.write(data)
    except OSError as exc:
        raise _DiskError(exc.errno, str(exc)) from exc


def _disk_failed(exc: BaseException) -> bool:
    return isinstance(exc, _DiskError)


def _publish(part: Path, path: Path) -> None:
    for wait in (0.1, 0.5, 1, 3, None):
        try:
            part.replace(path)
            return
        except PermissionError:
            # An antivirus reads a new file for a moment.
            if wait is None:
                raise
            time.sleep(wait)


def remove_if_empty(place: Path) -> None:
    try:
        place.rmdir()
    except OSError:
        pass


def _reason(exc: Exception) -> str:
    if isinstance(exc, _Damaged):
        return "download_damaged"
    if isinstance(exc, urllib.error.HTTPError):
        return "download_refused"
    if isinstance(exc, OSError) and (exc.errno == errno.ENOSPC or getattr(exc, "winerror", None) == 112):
        return "disk_full"
    if isinstance(exc, (_DiskError, PermissionError, FileNotFoundError)):
        return "file_failed"
    if isinstance(exc, (OSError, HTTPException)):
        return "offline"
    return "core_error"
