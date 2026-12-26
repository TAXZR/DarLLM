"""What every plugin offers: an account, the sources the user allows, and tools for the model.

A plugin connects DarLLM to one service. Its tools exist only while the user
allows at least one source (a repository, a folder, a calendar), so a plugin
that is not used costs the model nothing and reaches nothing.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


class PluginError(RuntimeError):
    """A failure that a screen explains by its code, and the model by its message."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class PluginTool:
    name: str
    title: str
    description: str
    parameters: dict[str, Any]
    run: Callable[..., str]
    # "confirm" shows the user an approval card first. Anything that writes must use it.
    permission: str = "safe"
    required: tuple[str, ...] = ()


@dataclass(slots=True)
class Source:
    """Something in the service that the user may let the model read."""

    id: str
    private: bool = False
    allowed: bool = False
    added: bool = False  # Named by the user, not offered by the account.


@dataclass(slots=True)
class SignIn:
    """state: "unavailable", "signed_out", "waiting" for the user, or "signed_in"."""

    state: str
    account: str | None = None
    code: str | None = None  # What the user types on the page at ``url``.
    url: str | None = None
    error: str | None = None


@dataclass(slots=True)
class PluginStatus:
    id: str
    name: str
    sign_in: SignIn
    sources: list[Source] = field(default_factory=list)
    choose_url: str | None = None  # Where the user picks what the service shares with DarLLM.


@dataclass(frozen=True, slots=True)
class LookUp:
    """A use of one of the plugin's tools that a message clearly asks for."""

    tool: str
    arguments: dict[str, Any]


class Plugin(ABC):
    id: str
    name: str
    # Called after any change to what the model may use.
    changed: Callable[[], None] = staticmethod(lambda: None)

    @abstractmethod
    def status(self) -> PluginStatus:
        """Say how things stand, without using the network."""

    @abstractmethod
    def tools(self, result_tokens: Callable[[], int]) -> list[PluginTool]:
        """Return what the model may use now. ``result_tokens`` is the room for one result."""

    @abstractmethod
    def sign_in(self) -> None: ...

    @abstractmethod
    def sign_out(self) -> None: ...

    @abstractmethod
    def refresh(self) -> None:
        """Look again at which sources the account offers."""

    @abstractmethod
    def allow(self, source: str, allowed: bool) -> None: ...

    @abstractmethod
    def add(self, source: str) -> None:
        """Allow a public source by its name or link."""

    @abstractmethod
    def remove(self, source: str) -> None:
        """Forget a source that ``add`` brought."""

    def look_ups(self, message: str, earlier: list[str]) -> list[LookUp]:
        """Say what to read before the model answers ``message``. ``earlier`` has the messages before it, newest first.

        Small models often answer from memory about a source that they could read,
        and invent what is in it. So a message that names a source is not left to them.
        """
        return []

    def close(self) -> None:
        """Stop background work."""
