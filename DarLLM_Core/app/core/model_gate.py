"""Who uses the memory of the chat model now: this computer's user, their phone, or a drawing."""
from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from app.core.errors import ModelBusy
from app.core.turn import Turn


class ModelGate:
    """The engine answers one question at a time, and a drawing needs the memory for itself.

    Whoever waits here is told why. In the engine they would wait without a word.
    """

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._users: list[Turn | None] = []
        self._drawing = False

    @property
    def drawing(self) -> bool:
        return self._drawing

    @contextmanager
    def use(self, turn: Turn | None) -> Iterator[None]:
        """Hold the chat model for one answer. The user of the computer waits for the phone's answer to end."""
        with self._changed:
            # A turn that is in already may ask the model again before its first answer is read to the end.
            if turn is None or all(turn is not user for user in self._users):
                if turn is not None and turn.guest and self._drawing:
                    raise ModelBusy("The computer is making a picture.")
                self._wait(turn, lambda: "drawing" if self._drawing else "" if turn and turn.guest else self._phone())
            self._users.append(turn)
        try:
            yield
        finally:
            with self._changed:
                self._users.remove(turn)
                self._changed.notify_all()

    @contextmanager
    def alone(self, turn: Turn) -> Iterator[None]:
        """Keep every chat model out while a picture is made."""
        with self._changed:
            self._wait(turn, lambda: self._phone() or ("model" if self._users or self._drawing else ""))
            self._drawing = True
        try:
            yield
        finally:
            with self._changed:
                self._drawing = False
                self._changed.notify_all()

    def _phone(self) -> str:
        return "phone" if any(user and user.guest for user in self._users) else ""

    def _wait(self, turn: Turn | None, reason: Callable[[], str]) -> None:
        told = ""
        while why := reason():
            if turn is not None:
                turn.check()
                if why != told:
                    turn.report(f"wait_{why}", 0)
                    told = why
            self._changed.wait(0.2)
        if told:
            turn.report("", 0)  # The wait is over, and what comes next has its own words.
