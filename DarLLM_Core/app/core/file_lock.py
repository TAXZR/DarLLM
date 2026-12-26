"""One lock shared by every process that uses the same data folder."""

from __future__ import annotations

import errno
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

if os.name == "nt":
    import msvcrt

    def _acquire(fd: int, wait: bool) -> None:
        msvcrt.locking(fd, msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)

    def _release(fd: int) -> None:
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _acquire(fd: int, wait: bool) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _release(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


@contextmanager
def file_lock(path: Path, *, wait: bool = True) -> Iterator[bool]:
    """Hold ``path`` until the block (or the whole process) ends.

    Yields True. With ``wait=False`` it yields False at once when someone else
    holds the lock. Windows locks belong to the open file, so threads of one
    process need their own lock around this one.
    """
    with path.open("a+b") as handle:
        # Windows permits locking a range past EOF. Writing here before
        # acquiring the lock races a process that already owns byte zero.
        handle.seek(0)
        try:
            _acquire(handle.fileno(), wait)
        except OSError as exc:
            if wait or exc.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                raise
            yield False
            return
        try:
            yield True
        finally:
            handle.seek(0)
            _release(handle.fileno())
