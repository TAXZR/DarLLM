"""One answer in progress: how it is stopped, and whether it reached its length limit.

A request carries its turn as ``metadata["turn"]``, so an engine deep below the
server can notice a stop. Work without a user, such as an automation, has none.
"""
from __future__ import annotations

import http.client
import logging
import socket
import threading
import urllib.request
from typing import Any, Callable

logger = logging.getLogger(__name__)


class TurnStopped(Exception):
    """The user stopped the answer. This is not a failure."""


class Turn:
    def __init__(self, guest: bool = False) -> None:
        self.guest = guest  # The user's phone asks, and not the user at this computer.
        self.cut = False  # Set by an engine when the answer reached its length limit.
        # Told how far slow work before the answer is, such as reading a scanned file.
        self.on_report: Callable[[dict[str, Any]], object] | None = None
        self._stopped = threading.Event()
        self._lock = threading.Lock()
        self._callbacks: list[Callable[[], None]] = []

    @property
    def stopped(self) -> bool:
        return self._stopped.is_set()

    def stop(self) -> None:
        with self._lock:
            self._stopped.set()
            callbacks, self._callbacks = self._callbacks, []
        for callback in callbacks:
            try:
                callback()
            except Exception:
                logger.exception("A stop could not be passed on.")

    def on_stop(self, callback: Callable[[], None]) -> None:
        """Call back once on a stop, or now when it already happened."""
        with self._lock:
            if not self._stopped.is_set():
                self._callbacks.append(callback)
                return
        callback()

    def report(self, stage: str, done: int, total: int = 0, **more: Any) -> None:
        """Tell the user what is being done. Call it from the thread that runs the turn."""
        if self.on_report is not None:
            self.on_report({"stage": stage, "done": done, "total": total, **more})

    def check(self) -> None:
        if self.stopped:
            raise TurnStopped()


def turn_of(metadata: dict[str, Any]) -> Turn | None:
    turn = metadata.get("turn")
    return turn if isinstance(turn, Turn) else None


def open_url(request: urllib.request.Request, timeout: float | None, turn: Turn | None = None):
    """``urlopen`` that a stop can interrupt, even before the first byte arrives."""
    if turn is None:
        return urllib.request.urlopen(request, timeout=timeout)
    turn.check()
    # The engines run on this machine, so a system proxy must never see a request.
    direct = urllib.request.ProxyHandler({})
    return urllib.request.build_opener(direct, _StoppableHandler(turn)).open(request, timeout=timeout)


class _StoppableHandler(urllib.request.HTTPHandler):
    def __init__(self, turn: Turn) -> None:
        super().__init__()
        self._turn = turn

    def http_open(self, request):
        turn = self._turn

        class Connection(http.client.HTTPConnection):
            def connect(self) -> None:
                super().connect()
                turn.on_stop(lambda sock=self.sock: _hang_up(sock))

        return self.do_open(Connection, request)


def _hang_up(sock: socket.socket) -> None:
    try:
        sock.shutdown(socket.SHUT_RDWR)  # Wakes a read that is waiting in another thread.
    except OSError:
        pass  # Already closed.
