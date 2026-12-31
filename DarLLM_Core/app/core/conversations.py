from __future__ import annotations

import json
import threading
import uuid
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from app.core.config import get_config
from app.core.errors import ConversationChanged, TooManyEdits
from app.core.file_lock import file_lock
from app.core.store_recovery import read_with_copy, renew_copy, write_with_copy


def _checked(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict) or not isinstance(data.get("conversations"), list):
        raise ValueError("Conversation store has an invalid structure.")
    return data


class ConversationManager:
    """Persistent conversation/session manager for DarLLM."""

    def __init__(self, base_dir: Path) -> None:
        self._lock = threading.RLock()
        self.base_dir = base_dir
        self.data_dir = base_dir / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)

        self.store_path = self.data_dir / "conversations.json"
        self.lock_path = self.store_path.with_suffix(".lock")
        self._store: dict[str, Any] = {
            "current_id": None,
            "conversations": [],
        }
        # Where the next message of the user goes, by conversation, while an edited one is answered.
        self._replacing: dict[str, int] = {}

        with self._file_lock():
            self._load_unlocked()
            renew_copy(self.store_path)

    @contextmanager
    def _file_lock(self) -> Iterator[None]:
        with self._lock, file_lock(self.lock_path):
            yield

    def _now(self) -> str:
        """In UTC, so that a journey or a changed clock setting does not reorder the list."""
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def _load(self) -> None:
        with self._file_lock():
            self._load_unlocked()

    def _load_unlocked(self) -> None:
        data = read_with_copy(self.store_path, _checked)
        if data is not None:
            self._store = data
            return
        self._store = {"current_id": None, "conversations": []}
        self._save_unlocked()

    @contextmanager
    def _update_store(self, *, keep_selection: bool = False) -> Iterator[str | None]:
        """Hold the file lock from refresh through atomic publication."""
        with self._file_lock():
            previous = self._store
            try:
                data = _checked(json.loads(self.store_path.read_text(encoding="utf-8")))
            except (OSError, ValueError, RecursionError) as exc:
                raise RuntimeError("Conversation history could not be refreshed safely.") from exc
            self._store = data
            selected = previous.get("current_id")
            try:
                yield selected
                self._save_unlocked()
            except BaseException:
                self._store = previous
                raise
            if keep_selection and selected is not None:
                # Keep this caller's view without publishing it over another writer's selection.
                self._store["current_id"] = selected

    def _save_unlocked(self) -> None:
        write_with_copy(self.store_path, json.dumps(self._store, ensure_ascii=False, indent=2))

    def new_conversation(self, title: str = "New Chat") -> str:
        with self._update_store():
            return self._new_unlocked(title)["id"]

    def _new_unlocked(self, title: str) -> dict[str, Any]:
        conversation = {
            "id": str(uuid.uuid4()),
            "title": title,
            "created_at": self._now(),
            "updated_at": self._now(),
            "messages": [],
        }
        self._store["conversations"].append(conversation)
        self._store["current_id"] = conversation["id"]
        return conversation

    def current_id(self) -> str | None:
        with self._lock:
            return self._store.get("current_id")

    def _find_conversation(self, conversation_id: str) -> dict[str, Any] | None:
        wanted = str(conversation_id).strip()
        return next(
            (item for item in self._store.get("conversations", []) if item.get("id") == wanted),
            None,
        )

    def get_conversation(self, conversation_id: str) -> dict[str, Any]:
        with self._lock:
            conversation = self._find_conversation(conversation_id)
            if conversation is None:
                raise KeyError(f"Conversation '{conversation_id}' was not found.")
            return deepcopy(conversation)

    def select(self, conversation_id: str) -> None:
        with self._update_store():
            wanted = str(conversation_id).strip()
            if self._find_conversation(wanted) is None:
                raise KeyError(f"Conversation '{wanted}' was not found.")
            self._store["current_id"] = wanted

    def current(self) -> dict[str, Any] | None:
        with self._lock:
            current = self._find_conversation(str(self._store.get("current_id") or ""))
            return deepcopy(current) if current is not None else None

    def add_message(
        self,
        role: str,
        content: str,
        conversation_id: str | None = None,
        files: list[dict[str, str]] | None = None,
        cut: bool = False,
        web: dict[str, Any] | None = None,
        mode: str | None = None,
    ) -> None:
        with self._update_store(keep_selection=True) as selected:
            wanted = selected if conversation_id is None else conversation_id
            if wanted is None:
                conversation = self._new_unlocked("New Chat")
            else:
                conversation = self._find_conversation(wanted)
                if conversation is None:
                    raise KeyError(f"Conversation '{wanted}' was not found.")

            message: dict[str, Any] = {
                "role": role,
                "content": content,
                "timestamp": self._now(),
            }
            if files:
                message["files"] = files
            if cut:
                message["cut"] = True  # It was stopped or reached its limit, so the question is still open.
            if web:
                message["web"] = web  # What was searched for, and the pages that the answer comes from.
            if mode:
                message["mode"] = mode  # It asked for a picture, which its words alone do not say.
            messages = conversation.setdefault("messages", [])
            place = self._replacing.pop(conversation["id"], None) if role == "user" else None
            if place is not None:
                others = _set_aside(messages, place)
                message["versions"] = {"at": len(others), "others": others}
            messages.append(message)
            conversation["updated_at"] = self._now()

            if role == "user" and conversation.get("title") == "New Chat":
                clean = " ".join(content.split())
                if len(clean) > 42:
                    clean = clean[:42].rstrip() + "..."
                if clean:
                    conversation["title"] = clean

    def rename(self, conversation_id: str, title: str) -> None:
        """Give a conversation another title. It keeps its place in the list."""
        with self._update_store(keep_selection=True):
            self._wanted(conversation_id)["title"] = title

    def asked(self, conversation_id: str, number: int, text: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """Return a question, counted from zero, and what came after it. ``text`` is what the screen shows there."""
        with self._lock:
            conversation = self._wanted(conversation_id)
            messages = conversation.get("messages", [])
            place = _place(conversation, number, text)
            return deepcopy(messages[place]), deepcopy(messages[place + 1]) if place + 1 < len(messages) else None

    @contextmanager
    def replacing(self, conversation_id: str, number: int, text: str) -> Iterator[None]:
        """Put the next message of the user in the place of an earlier one.

        Until it is stored, the conversation reads as if it ended before that place, and nothing on the disk
        changes. Then the earlier message and all that followed it stay as another version.
        """
        with self._lock:
            conversation = self._wanted(conversation_id)
            place = _place(conversation, number, text)
            if _depth(conversation["messages"][place:]) >= MAX_DEPTH:
                raise TooManyEdits("This message has too many versions inside each other.")
            self._replacing[conversation["id"]] = place
        try:
            yield
        finally:
            with self._lock:
                self._replacing.pop(conversation["id"], None)

    def show_version(self, conversation_id: str, number: int, text: str, version: int) -> None:
        """Bring back another version of a question, with all that followed it."""
        with self._update_store(keep_selection=True):
            conversation = self._wanted(conversation_id)
            messages = conversation["messages"]
            place = _place(conversation, number, text)
            others = _set_aside(messages, place)
            if not 0 <= version < len(others):
                raise ConversationChanged("This version does not exist.")
            chosen = others.pop(version)
            if others:
                chosen[0]["versions"] = {"at": version, "others": others}
            # Going back hides what is shown now, with the versions in it, so this gets deeper too.
            if _depth(chosen) > MAX_DEPTH:
                raise TooManyEdits("This message has too many versions inside each other.")
            messages.extend(chosen)

    def _wanted(self, conversation_id: str) -> dict[str, Any]:
        conversation = self._find_conversation(conversation_id)
        if conversation is None:
            raise KeyError(f"Conversation '{conversation_id}' was not found.")
        return conversation

    def _read(self, conversation: dict[str, Any]) -> list[dict[str, Any]]:
        """Return the messages that the next answer may know."""
        return conversation.get("messages", [])[: self._replacing.get(str(conversation.get("id")))]

    def history(self, conversation_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if conversation_id is None:
                conversation_id = str(self._store.get("current_id") or "")
            conversation = self._find_conversation(conversation_id)
            if conversation is None:
                return []
            return [
                {
                    "role": str(message.get("role", "")),
                    "content": str(message.get("content", "")),
                    **({"cut": True} if message.get("cut") else {}),
                }
                for message in self._read(conversation)
                if message.get("role") in {"user", "assistant"}
                and message.get("content")
            ]

    def recent_files(self, conversation_id: str | None = None) -> list[dict[str, str]]:
        """Return the files last attached in a conversation, for questions that follow."""
        with self._lock:
            wanted = str(self._store.get("current_id") or "") if conversation_id is None else conversation_id
            conversation = self._find_conversation(wanted) or {}
            for message in reversed(self._read(conversation)):
                files = message.get("files") or []
                # A picture has no text to repeat, so it must not hide an earlier document.
                if any(item.get("text") or item.get("problem") or item.get("unread") for item in files):
                    return deepcopy(files)
            return []

    def last_files(self, conversation_id: str | None = None, reach: int | None = None) -> list[dict[str, str]]:
        """Return the files that were last sent or made in a conversation, of any kind.

        With ``reach``, only those with fewer than that many messages of the user after them.
        """
        with self._lock:
            wanted = str(self._store.get("current_id") or "") if conversation_id is None else conversation_id
            conversation = self._find_conversation(wanted) or {}
            asked = 0
            for message in reversed(self._read(conversation)):
                if message.get("files"):
                    return deepcopy(message["files"])
                asked += message.get("role") == "user"
                if reach is not None and asked >= reach:
                    break
            return []

    def last_answer(self, conversation_id: str | None = None) -> str:
        """Return the assistant's last message, or an empty text."""
        said = [item["content"] for item in self.history(conversation_id) if item["role"] == "assistant"]
        return said[-1] if said else ""

    _config = get_config()
    MAX_CONTEXT_MESSAGES = _config.context_max_messages
    MAX_MESSAGE_CHARS = _config.context_max_message_chars
    MAX_CONTEXT_CHARS = _config.context_max_chars
    MAX_CONTEXT_BYTES = MAX_CONTEXT_CHARS * 4
    # Stored history is durable, but only a bounded recent window is sent to the model.

    @staticmethod
    def _trim_text(value: str, limit: int) -> str:
        text = str(value or "")
        if len(text) <= limit:
            return text
        return text[: max(0, limit - 24)].rstrip() + "… [truncated]"

    def is_pending(self, message: str, conversation_id: str | None = None) -> bool:
        """Return whether this user message is stored last and still has no answer."""
        source = self.history(conversation_id)
        return bool(source) and source[-1] == {"role": "user", "content": message}

    def chat_messages(
        self,
        current_message: str,
        conversation_id: str | None = None,
        *,
        skip_pending: bool = False,
    ) -> list[dict[str, str]]:
        """Return a bounded chat window using message, character, and UTF-8 byte budgets."""
        source = self.history(conversation_id)
        if skip_pending:
            # The unanswered message is appended below as the current message.
            source = source[:-1]
        messages: list[dict[str, str]] = []
        used_chars = 0
        used_bytes = 0
        byte_budget = self.MAX_CONTEXT_BYTES
        for message in reversed(source):
            content = self._trim_text(message["content"], self.MAX_MESSAGE_CHARS)
            cost = len(content) + len(message["role"]) + 8
            encoded_cost = len(content.encode("utf-8")) + len(message["role"].encode("utf-8")) + 8
            if messages and (
                len(messages) >= self.MAX_CONTEXT_MESSAGES
                or used_chars + cost > self.MAX_CONTEXT_CHARS
                or used_bytes + encoded_cost > byte_budget
            ):
                break
            if not messages and (cost > self.MAX_CONTEXT_CHARS or encoded_cost > byte_budget):
                content = self._trim_text(content, min(self.MAX_CONTEXT_CHARS - 32, max(1, byte_budget // 4 - 32)))
                cost = len(content) + len(message["role"]) + 8
                encoded_cost = len(content.encode("utf-8")) + len(message["role"].encode("utf-8")) + 8
            messages.append({"role": message["role"], "content": content})
            used_chars += cost
            used_bytes += encoded_cost
        messages.reverse()
        # The caller fits the current message to the model; cutting its end here lost questions.
        messages.append({"role": "user", "content": current_message})
        return messages

    def build_prompt(self, current_message: str) -> str:
        messages = self.chat_messages(current_message)

        parts = [
            "You are DarLLM, a personal AI assistant.",
            "Answer the user directly and naturally.",
            "Match the requested length and format.",
            "Use previous messages only as relevant context; do not repeat them.",
            "",
            "Conversation history:",
        ]

        for message in messages[:-1]:
            role = "User" if message["role"] == "user" else "Assistant"
            parts.append(f"{role}: {message['content']}")

        parts.extend([
            "",
            f"User: {messages[-1]['content']}",
            "",
            "Assistant:",
        ])

        return "\n".join(parts)

    def conversations(self) -> list[dict[str, Any]]:
        with self._lock:
            return deepcopy(self._store.get("conversations", []))

    def delete(self, conversation_id: str) -> list[dict[str, str]]:
        """Remove a conversation and return the files that were in it."""
        with self._lock:
            with self._update_store(keep_selection=True):
                gone = self._find_conversation(conversation_id)
                if gone is None:
                    raise KeyError(f"Conversation '{conversation_id}' was not found.")
                self._store["conversations"] = [item for item in self._store["conversations"] if item is not gone]
                if self._store.get("current_id") == conversation_id:
                    self._store["current_id"] = None
            if self._store.get("current_id") == conversation_id:
                self._store["current_id"] = None
        return _files_of(gone)

    def files(self) -> list[dict[str, str]]:
        """Return every file of every conversation."""
        with self._lock:
            return [file for item in self._store.get("conversations", []) for file in _files_of(item)]


def _files_of(conversation: dict[str, Any]) -> list[dict[str, str]]:
    return [file for message in _every(conversation.get("messages", [])) for file in message.get("files") or []]


# Versions inside versions. The phone keeps the same layout, and its reader takes 128 levels of JSON.
MAX_DEPTH = 20


def _others(message: dict[str, Any]) -> list[list[dict[str, Any]]]:
    return (message.get("versions") or {}).get("others") or []


def _every(messages: list[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    """Give each message, also those of the versions that are not shown."""
    for message in messages:
        yield message
        for other in _others(message):
            yield from _every(other)


def _depth(messages: list[dict[str, Any]]) -> int:
    return max((1 + _depth(other) for message in messages for other in _others(message)), default=0)


def _place(conversation: dict[str, Any], number: int, text: str) -> int:
    questions = [at for at, message in enumerate(conversation.get("messages", [])) if message.get("role") == "user"]
    if number < len(questions) and conversation["messages"][questions[number]].get("content") == text:
        return questions[number]
    raise ConversationChanged("The conversation is not what the screen shows.")


def _set_aside(messages: list[dict[str, Any]], place: int) -> list[list[dict[str, Any]]]:
    """Take a question and all after it out, and return every version of it in order."""
    tail = messages[place:]
    del messages[place:]
    versions = tail[0].pop("versions", None) or {"at": 0, "others": []}
    versions["others"].insert(versions["at"], tail)
    return versions["others"]
