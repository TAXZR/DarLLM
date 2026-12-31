from __future__ import annotations

import argparse
import base64
import ipaddress
import json
import os
import re
import secrets
import select
import signal
import socket
import sys
import threading
import logging
from contextlib import contextmanager, nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterator

from app.core.config import get_config
from app.core.file_lock import file_lock
from app.core.memory import MemoryTooLong
from app.core.model_system.package_manager import UnsupportedModelFormat
from app.core.automation import AutomationClaimConflict
from app.core.confirmation import ConfirmationRequired, confirmation_id
from app.core.errors import (
    ChatBusy,
    CloudModel,
    ConversationChanged,
    DiskFull,
    ModelBusy,
    ModelLoadFailed,
    NoChatModel,
    NoConnection,
    NotAModel,
    RuntimeUnavailable,
    TooManyEdits,
    VisionUnavailable,
)
from app.core.file_types import UnreadableFile
from app.core.lending import Lending
from app.core.logging_config import configure_logging
from app.core.orchestrator import Orchestrator
from app.core.prompt_manager import is_former_prompt
from app.core.store_recovery import atomic_write_text, read_with_copy, renew_copy, write_with_copy
from app.core.token_budget import PromptTooLong
from app.core.turn import Turn
from app.core.user_data import prepare_user_data_dir
from app.core_service.protocol import public_dict
from app.media.catalog import MediaProblem
from app.media.draw import MODES
from app.edit.steps import BadStep, check, kind
from app.plugins.base import PluginError
from app.reader.box import ReaderStopped

# Process-wide guard: msvcrt byte-range locks are per handle, so threads in one
# process must also be serialized before taking the interprocess lock.
_OWNERSHIP_THREAD_LOCK = threading.RLock()


class CoreAPIRequestError(ValueError):
    """A client request failed Core API boundary validation."""


class CoreAPILimitError(RuntimeError):
    """The request is valid but exceeds a configured service limit."""


def failure(exc: Exception) -> tuple[int, dict]:
    """Return the status and body that explain an error. Every reply uses this one table.

    A server error (500) means a fault in Core itself, so what the user can fix,
    such as a missing model, never gets one.
    """
    if isinstance(exc, ConfirmationRequired):
        return 409, {
            "code": "confirmation_required",
            "capability_id": exc.capability_id,
            "confirmation_id": exc.confirmation_id,
            "description": exc.description,
            "arguments": exc.arguments,
        }
    if isinstance(exc, (PluginError, MediaProblem)):
        return 409, {"code": exc.code, "error": str(exc)}
    if isinstance(exc, UnreadableFile):  # A picture for the model. Other files say in the chat what is wrong.
        code = exc.code if isinstance(exc, ReaderStopped) else "picture_too_large" if exc.code == "too_large" else "picture_unreadable"
        return 422, {"code": code, "error": str(exc)}
    known = (
        (CoreAPIRequestError, 400, "invalid_request"),
        (CoreAPILimitError, 429, "limit_reached"),
        (AutomationClaimConflict, 409, "automation_busy"),
        (NoChatModel, 409, "no_model"),
        (CloudModel, 409, "cloud_model"),
        (VisionUnavailable, 409, "vision_unavailable"),
        (RuntimeUnavailable, 409, "runtime_unavailable"),
        (ModelBusy, 409, "model_busy"),
        (ChatBusy, 409, "chat_busy"),
        (ConversationChanged, 409, "chat_changed"),
        (TooManyEdits, 409, "too_many_edits"),
        (NoConnection, 502, "no_connection"),
        (DiskFull, 507, "disk_full"),
        (NotAModel, 415, "not_a_model"),
        (ModelLoadFailed, 422, "model_failed"),
        (PromptTooLong, 413, "prompt_too_long"),
        (MemoryTooLong, 413, "memory_too_long"),
        (UnsupportedModelFormat, 415, "unsupported_model"),
    )
    for error, status, code in known:
        if isinstance(exc, error):
            return status, {"code": code, "error": str(exc)}
    if isinstance(exc, (KeyError, FileNotFoundError)):
        return 404, {"code": "not_found", "error": "Requested resource was not found."}
    if isinstance(exc, PermissionError):
        return 403, {"code": "forbidden", "error": "Operation is not permitted."}
    logging.getLogger(__name__).error("Core request failed.", exc_info=exc)
    return 500, {"code": "core_error", "error": "Core operation failed. Check the local Core log for details."}


def _checked_ownership(raw: Any) -> dict[str, set[str]]:
    if not isinstance(raw, dict):
        raise ValueError("Expected ownership object.")
    ownership: dict[str, set[str]] = {}
    seen: set[str] = set()
    for session_id, ids in raw.items():
        if not isinstance(session_id, str) or not session_id.strip() or session_id != session_id.strip() or len(session_id) > 128:
            raise ValueError("Invalid owner.")
        if not isinstance(ids, list) or any(not isinstance(item, str) or not item or len(item) > 128 for item in ids):
            raise ValueError("Invalid conversation identifiers.")
        owned = set(ids)
        if seen & owned:
            raise ValueError("Conversation has conflicting owners.")
        seen.update(owned)
        ownership[session_id] = owned
    return ownership


def _ownership_text(ownership: dict[str, set[str]]) -> str:
    payload = {session_id: sorted(owned) for session_id, owned in ownership.items() if owned}
    return json.dumps(payload, ensure_ascii=False, indent=2)


class ChatStream:
    """The words of one answer, with the turn that can stop it."""

    def __init__(self, chunks: Iterator[str], turn: Turn) -> None:
        self._chunks = chunks
        self.turn = turn

    def __iter__(self) -> Iterator[str]:
        return self._chunks

    def __next__(self) -> str:
        return next(self._chunks)

    def close(self) -> None:
        self._chunks.close()


class CoreAPI:
    # What these refuse is something the caller sent, not a fault in Core.
    INPUT_METHODS = frozenset({
        "run_skill", "save_memory", "set_main_model", "search_files",
        "automation_create", "automation_set_enabled", "add_and_install_model", "lend_stream",
    })
    MAX_SESSIONS = get_config().max_sessions
    MAX_CHAT_MESSAGE_CHARS = 100_000
    MAX_CHAT_ATTACHMENTS = 32
    MAX_TITLE_CHARS = 100
    MAX_SKILL_ARGUMENT_BYTES = 512_000


    def __init__(self, project_root: Path, data_dir: Path | None = None) -> None:
        self.project_root = project_root.resolve()
        self.data_dir = Path(data_dir).resolve() if data_dir else prepare_user_data_dir(self.project_root)
        self._ensure_data_layout()
        self.app = Orchestrator(self.project_root, data_dir=self.data_dir)
        self.lending = Lending(self.app)
        self.app.confirmation.set_handler(self._confirmation_handler)
        # For each request thread: the approved operations, and the results of those that ran.
        self._confirmation_contexts: dict[int, tuple[set[str], dict]] = {}
        # Results kept while a request waits for the user's next approval, by conversation.
        self._waiting_results: dict[str, tuple[str, dict]] = {}
        self._confirmation_lock = threading.Lock()
        self._session_conversations: dict[str, str] = {}
        with self._ownership_file_lock():
            self._session_owned_conversations: dict[str, set[str]] = self._open_session_ownership()
        self._session_chat_locks: dict[str, threading.Lock] = {}
        self._session_lock = threading.RLock()

    @property
    def _ownership_path(self) -> Path:
        return self.data_dir / "data" / "session_ownership.json"

    def _load_session_ownership(self) -> dict[str, set[str]]:
        if not self._ownership_path.exists():
            return {}
        try:
            return _checked_ownership(json.loads(self._ownership_path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as exc:
            raise RuntimeError("Conversation ownership store could not be loaded safely; preserve it for recovery.") from exc

    def _open_session_ownership(self) -> dict[str, set[str]]:
        """Load who owns which conversation, once when Core starts. A damaged file must not lock the user out.

        When its second copy is damaged too, every conversation goes to the window of this
        data folder, which is the only one that can reach Core.
        """
        damaged = self._ownership_path.exists()
        ownership = read_with_copy(self._ownership_path, _checked_ownership)
        if ownership is not None:
            renew_copy(self._ownership_path)
            return ownership
        if not damaged:
            return {}
        try:
            window = json.loads((self.data_dir / "ui_session.json").read_text(encoding="utf-8"))["session_id"]
            ownership = _checked_ownership({window: [item["id"] for item in self.app.conversations.conversations()]})
        except (OSError, ValueError, KeyError, TypeError):
            logging.getLogger(__name__).exception("The conversations have no owner now.")
            return {}
        write_with_copy(self._ownership_path, _ownership_text(ownership))
        return ownership

    def _file_path(self, item: dict) -> str:
        """Older messages keep a full path, which joining leaves as it is."""
        path = str(item.get("path") or "")
        return str(self.app.path_policy.workspace / path) if path else ""

    @contextmanager
    def _ownership_file_lock(self) -> Iterator[None]:
        """Serialize ownership read-modify-write across threads and processes."""
        lock_path = self.data_dir / "data" / "session_ownership.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with _OWNERSHIP_THREAD_LOCK, file_lock(lock_path):
            yield

    def _save_session_ownership(self) -> None:
        self._ownership_path.parent.mkdir(parents=True, exist_ok=True)
        write_with_copy(self._ownership_path, _ownership_text(self._session_owned_conversations))

    def _ensure_data_layout(self) -> None:
        prompt_source = self.project_root / "data" / "prompts"
        prompt_target = self.data_dir / "data" / "prompts"
        prompt_file = prompt_target / "base_prompt.md"
        if prompt_file.exists() and not is_former_prompt(prompt_file):
            return  # The user's own words stay.
        source_file = prompt_source / "base_prompt.md"
        if source_file.exists():
            template = source_file.read_text(encoding="utf-8")
        else:
            from importlib.resources import files
            template = files("app.resources").joinpath("base_prompt.md").read_text(encoding="utf-8")
        prompt_target.mkdir(parents=True, exist_ok=True)
        atomic_write_text(prompt_file, template)

    def start(self) -> None:
        configure_logging(self.data_dir)
        self.app.start()

    def shutdown(self) -> None:
        """Release application-owned services during an orderly server shutdown."""
        try:
            self.app.shutdown()
        except Exception:
            logging.getLogger(__name__).exception("Core service shutdown cleanup failed.")

    def _confirmation_handler(self, capability_id, description, arguments, event, result):
        request_id = threading.get_ident()
        with self._confirmation_lock:
            context = self._confirmation_contexts.get(request_id)
        if context is None:
            # Background work such as an automation has no user to ask.
            event.set()
            return
        approved, completed = context
        if confirmation_id(capability_id, arguments) in approved:
            result["confirmed"] = True
            result["completed"] = completed
            event.set()
            return
        raise ConfirmationRequired(capability_id, description, dict(arguments))

    @contextmanager
    def _confirmations(self, conversation_id: str, message: str, approved: list[str]) -> Iterator[None]:
        """Apply the user's approvals to the work done inside this block.

        Asking for one more approval ends the request, and the client sends it
        again. What already ran is remembered, so that it does not run twice.
        """
        request_id = threading.get_ident()
        with self._confirmation_lock:
            waiting = self._waiting_results.pop(conversation_id, None)
            completed = waiting[1] if approved and waiting and waiting[0] == message else {}
            self._confirmation_contexts[request_id] = (set(approved), completed)
        try:
            yield
        except ConfirmationRequired:
            with self._confirmation_lock:
                self._waiting_results[conversation_id] = (message, completed)
            raise
        finally:
            with self._confirmation_lock:
                self._confirmation_contexts.pop(request_id, None)

    def _session_id(self, params: dict) -> str:
        value = params.get("session_id")
        if not isinstance(value, str):
            raise CoreAPIRequestError("A valid session_id is required.")
        session_id = value.strip()
        if not session_id or len(session_id) > 128:
            raise CoreAPIRequestError("A valid session_id is required.")
        return session_id

    def _check_session_capacity(self, session_id: str) -> None:
        if session_id not in self._session_conversations and len(self._session_conversations) >= self.MAX_SESSIONS:
            raise CoreAPILimitError("Maximum Core sessions reached.")

    def _require_owned(self, session_id: str, conversation_id: str) -> None:
        with self._ownership_file_lock():
            self._session_owned_conversations = self._load_session_ownership()
        if conversation_id not in self._session_owned_conversations.get(session_id, set()):
            raise PermissionError("Conversation does not belong to this session.")
        self.app.conversations._load()

    def _new_owned_conversation(self, session_id: str) -> str:
        # Caller holds _session_lock. Publish selection only after durable ownership.
        self._check_session_capacity(session_id)
        conversation_id = self.app.conversations.new_conversation()
        with self._ownership_file_lock():
            # Another Core process may have published ownership since this
            # instance loaded it. Ownership only grows, so merge the durable
            # records before writing to avoid erasing another session's claims.
            for owner, owned_ids in self._load_session_ownership().items():
                self._session_owned_conversations.setdefault(owner, set()).update(owned_ids)
            previous = self._session_owned_conversations.get(session_id)
            self._session_owned_conversations[session_id] = set(previous or ()) | {conversation_id}
            try:
                self._save_session_ownership()
            except Exception:
                if previous is None:
                    self._session_owned_conversations.pop(session_id, None)
                else:
                    self._session_owned_conversations[session_id] = previous
                # Retain the unowned conversation for recovery; never delete user data.
                raise
        self._session_conversations[session_id] = conversation_id
        return conversation_id

    def _disown(self, session_id: str, conversation_id: str) -> None:
        # Caller holds _session_lock.
        with self._ownership_file_lock():
            self._session_owned_conversations = self._load_session_ownership()
            self._session_owned_conversations.get(session_id, set()).discard(conversation_id)
            self._save_session_ownership()
        if self._session_conversations.get(session_id) == conversation_id:
            del self._session_conversations[session_id]

    def _select_session(self, session_id: str, create: bool = True) -> str:
        with self._session_lock:
            self._check_session_capacity(session_id)
            conversation_id = self._session_conversations.get(session_id)
            with self._ownership_file_lock():
                self._session_owned_conversations = self._load_session_ownership()
            owned = self._session_owned_conversations.get(session_id, set())
            self.app.conversations._load()
            existing = self.app.conversations.conversations()
            existing_ids = {item["id"] for item in existing}
            if conversation_id in owned and conversation_id in existing_ids:
                return conversation_id
            # Restore the newest existing conversation owned by this session only.
            restored = next((item["id"] for item in reversed(existing) if item["id"] in owned), None)
            if restored is not None:
                self._session_conversations[session_id] = restored
                return restored
            if not create:
                raise KeyError("Core session was not found.")
            return self._new_owned_conversation(session_id)

    def _chat_params(self, params: dict) -> dict:
        """Check a chat request and return the arguments that answer it."""
        message = params.get("message")
        attachments = params.get("attachments", [])
        mode = params.get("mode", "auto")
        approved = params.get("confirmation_ids", [])
        if not isinstance(message, str) or not message.strip() or len(message) > self.MAX_CHAT_MESSAGE_CHARS:
            raise CoreAPIRequestError("Chat message must be non-empty and within the size limit.")
        if not isinstance(attachments, list) or len(attachments) > self.MAX_CHAT_ATTACHMENTS:
            raise CoreAPIRequestError("Chat attachments must be a list within the size limit.")
        if any(not isinstance(item, str) or not item or len(item) > 4096 or chr(0) in item for item in attachments):
            raise CoreAPIRequestError("Chat attachment paths must be valid strings.")
        if not isinstance(mode, str) or not mode or len(mode) > 64:
            raise CoreAPIRequestError("A valid chat mode is required.")
        if "confirmed_capabilities" in params:
            raise CoreAPIRequestError("Send confirmation_ids; approving a capability by its name is not supported.")
        if not isinstance(approved, list) or len(approved) > 32 or any(
            not isinstance(item, str) or re.fullmatch(r"[0-9a-f]{64}", item) is None for item in approved
        ):
            raise CoreAPIRequestError("confirmation_ids must be a bounded list of ids from confirmation_required.")
        conversation_id = self._chat_conversation(params)
        replaces = None
        if params.get("edit") is not None:
            if attachments or mode != "auto":
                raise CoreAPIRequestError("An edited message keeps the files and the mode it had.")
            number, text = self._question(params["edit"])
            if approved and self.app.conversations.is_pending(message, conversation_id):
                text = message  # It took its place before the approval was asked for.
            else:
                replaces = (number, text)
            before = self.app.file_answers.sent_with(*self.app.conversations.asked(conversation_id, number, text))
            attachments, mode = before["attachments"], before["mode"]
        return {
            "message": message,
            "attachments": attachments,
            "mode": mode,
            "conversation_id": conversation_id,
            "approved": approved,
            "steps": self._edit_steps(params, attachments, mode),
            "replaces": replaces,
        }

    @staticmethod
    def _question(value: Any) -> tuple[int, str]:
        """Read which question of a conversation is meant: its number from zero, and its words as a check."""
        number, text = (value.get("question"), value.get("text")) if isinstance(value, dict) else (None, None)
        if not isinstance(number, int) or isinstance(number, bool) or number < 0 or not isinstance(text, str):
            raise CoreAPIRequestError("Name a question by its number and its text.")
        return number, text

    @staticmethod
    def _edit_steps(params: dict, attachments: list[str], mode: str) -> list[dict] | None:
        """Read what a button asks to do to the attached files."""
        if mode != "edit":
            return None
        try:
            steps = check(params.get("steps"))
        except BadStep as exc:
            raise CoreAPIRequestError(str(exc)) from exc
        if not any(map(kind, attachments)):
            raise CoreAPIRequestError("Attach a file that the tools can change.")
        return steps

    def _chat_conversation(self, params: dict) -> str:
        session_id = self._session_id(params)
        requested_id = params.get("conversation_id")
        if requested_id is None:
            return self._select_session(session_id)
        if not isinstance(requested_id, str) or not requested_id or len(requested_id) > 128:
            raise CoreAPIRequestError("A valid conversation_id is required.")
        with self._session_lock:
            # The selection is lost when Core restarts, so the caller's choice wins.
            self._require_owned(session_id, requested_id)
            self._check_session_capacity(session_id)
            self.app.conversations.get_conversation(requested_id)
            self._session_conversations[session_id] = requested_id
        return requested_id

    @contextmanager
    def _chat_turn(self, params: dict, chat: dict) -> Iterator[dict]:
        """Hold the session's chat lock and approvals around one answer."""
        with self._session_lock:
            chat_lock = self._session_chat_locks.setdefault(self._session_id(params), threading.Lock())
        chat = dict(chat)
        approved, replaces = chat.pop("approved"), chat.pop("replaces")
        place = self.app.conversations.replacing(chat["conversation_id"], *replaces) if replaces else nullcontext()
        with chat_lock, self._confirmations(chat["conversation_id"], chat["message"], approved), place:
            yield {**chat, "resume_pending": bool(approved)}

    def chat_stream(self, params: dict) -> ChatStream:
        chat = self._chat_params(params)
        if chat["mode"] not in MODES and not chat["steps"] and not self.app.is_clear_order(
            chat["message"], chat["attachments"], chat["conversation_id"]
        ):
            self.app.ensure_chat_model()
        turn = Turn()

        def generate() -> Iterator[str]:
            with self._chat_turn(params, chat) as options:
                if turn.stopped:  # While it waited for the answer before it.
                    self.app.keep_question(**options)
                else:
                    yield from self.app.chat_stream(**options, turn=turn)

        return ChatStream(generate(), turn)

    def _lend_status(self, params: dict) -> dict:
        return self.lending.status()

    def _lend_stream(self, params: dict) -> ChatStream:
        """Answer the user's phone, which keeps the conversation itself."""
        turn = Turn(guest=True)
        return ChatStream(self.lending.stream(params.get("messages"), params.get("sampling"), turn), turn)

    def dispatch(self, payload: dict) -> dict | ChatStream:
        try:
            return self._dispatch(payload)
        except (CoreAPIRequestError, AutomationClaimConflict):
            raise
        except (ValueError, ArithmeticError, SyntaxError) as exc:
            if payload.get("method") not in self.INPUT_METHODS:
                raise
            raise CoreAPIRequestError(str(exc)) from exc

    def _dispatch(self, payload: dict) -> dict | ChatStream:
        if not isinstance(payload, dict):
            raise CoreAPIRequestError("Request body must be a JSON object.")
        method = payload.get("method")
        params = payload.get("params", {})
        if not isinstance(method, str) or not method or len(method) > 64:
            raise CoreAPIRequestError("A valid API method is required.")
        if not isinstance(params, dict):
            raise CoreAPIRequestError("Request params must be a JSON object.")
        answer = self.METHODS.get(method)
        if answer is None:
            raise CoreAPIRequestError(f"Unknown core API method: {method}")
        return answer(self, params)

    @staticmethod
    def _named_model(params: dict) -> str:
        model_id = params.get("model_id")
        if not isinstance(model_id, str) or not model_id or len(model_id) > 256:
            raise CoreAPIRequestError("A valid model_id is required.")
        return model_id

    def _health(self, params: dict) -> dict:
        return {"healthy": True}

    def _resources(self, params: dict) -> dict:
        return {"resources": self.app.resources()}

    def _storage(self, params: dict) -> dict:
        return {"storage": public_dict(self.app.storage_usage())}

    def _runtime_health(self, params: dict) -> dict:
        return {"healthy": self.app.runtime_health()}

    def _engine_status(self, params: dict) -> dict:
        return self.app.engine_status()

    def _engine_placement(self, params: dict) -> dict:
        return {"placement": public_dict(self.app.engine_placement())}

    def _model_weight(self, params: dict) -> dict:
        return {"weight": self.app.model_weight()}

    def _retry_card(self, params: dict) -> dict:
        self.app.retry_card()
        return {"ok": True}

    def _models(self, params: dict) -> dict:
        return {"models": public_dict(self.app.model_manager.installed())}

    def _main_model(self, params: dict) -> dict:
        try:
            model = self.app.main_model()
            return {"model": public_dict(model)}
        except Exception as exc:
            logging.getLogger(__name__).exception("Failed to resolve the main model.", exc_info=exc)
            return {"model": None}

    def _memory(self, params: dict) -> dict:
        return {"memory": public_dict(self.app.memory.get())}

    def _save_memory(self, params: dict) -> dict:
        fields = [params.get(key, "") for key in ("name", "university", "major", "language", "notes")]
        enabled = params.get("enabled", True)
        if any(not isinstance(value, str) or len(value) > 10_000 for value in fields):
            raise CoreAPIRequestError("Memory fields must be strings within the size limit.")
        if not isinstance(enabled, bool):
            raise CoreAPIRequestError("Memory enabled must be a boolean.")
        self.app.memory.save(*fields, enabled)
        return {"ok": True}

    def _web_search(self, params: dict) -> dict:
        return {"web": self.app.web_settings.status()}

    def _set_web_search(self, params: dict) -> dict:
        enabled, key = params.get("enabled"), params.get("key")
        if enabled is not None and not isinstance(enabled, bool):
            raise CoreAPIRequestError("Web search enabled must be a boolean.")
        # It goes into a header, so nothing but plain letters, digits and signs.
        if key is not None and (not isinstance(key, str) or re.fullmatch(r"[A-Za-z0-9._-]{0,200}", key) is None):
            raise CoreAPIRequestError("The web search key is not valid.")
        self.app.web_settings.save(enabled, key)
        return {"web": self.app.web_settings.status()}

    def _prompt_path(self, params: dict) -> dict:
        return {"path": str(self.app.prompt_manager.path)}

    def _models_path(self, params: dict) -> dict:
        self.app.models_dir.mkdir(parents=True, exist_ok=True)
        return {"path": str(self.app.models_dir)}

    def _reload_base_prompt(self, params: dict) -> dict:
        return {"prompt": self.app.reload_base_prompt()}

    def _set_main_model(self, params: dict) -> dict:
        model_id = params.get("model_id")
        if model_id is not None and (not isinstance(model_id, str) or len(model_id) > 256):
            raise CoreAPIRequestError("model_id must be a string or null.")
        self.app.set_main_model(model_id)
        return {"ok": True}

    def _skills(self, params: dict) -> dict:
        return {"skills": public_dict(self.app.list_skills())}

    def _search_skills(self, params: dict) -> dict:
        query = params.get("query", "")
        if not isinstance(query, str) or len(query) > 4096:
            raise CoreAPIRequestError("Skill search query must be a bounded string.")
        return {"skills": public_dict(self.app.search_skills(query))}

    def _search_files(self, params: dict) -> dict:
        query = params.get("query", "")
        root = params.get("root")
        max_results = params.get("max_results", 20)
        if not isinstance(query, str) or not query.strip() or len(query) > 4096:
            raise CoreAPIRequestError("A non-empty bounded search query is required.")
        if root is not None and (not isinstance(root, str) or len(root) > 4096 or chr(0) in root):
            raise CoreAPIRequestError("Search root must be a valid bounded string.")
        if isinstance(max_results, bool) or not isinstance(max_results, int) or not 1 <= max_results <= 100:
            raise CoreAPIRequestError("max_results must be an integer between 1 and 100.")
        return {"results": public_dict(self.app.search_files(query, root, max_results))}

    def _run_skill(self, params: dict) -> dict:
        skill_id = params.get("skill_id")
        arguments = params.get("arguments", {})
        confirmed = params.get("confirmed", False)
        if not isinstance(skill_id, str) or not skill_id or len(skill_id) > 256:
            raise CoreAPIRequestError("A valid skill_id is required.")
        if not isinstance(arguments, dict):
            raise CoreAPIRequestError("Skill arguments must be a JSON object.")
        try:
            argument_size = len(
                json.dumps(
                    arguments,
                    ensure_ascii=False,
                    separators=(",", ":"),
                    allow_nan=False,
                ).encode("utf-8")
            )
        except (TypeError, ValueError, RecursionError) as exc:
            raise CoreAPIRequestError("Skill arguments must contain bounded JSON values.") from exc
        if argument_size > self.MAX_SKILL_ARGUMENT_BYTES:
            raise CoreAPIRequestError("Skill arguments exceed the size limit.")
        if not isinstance(confirmed, bool):
            raise CoreAPIRequestError("Skill confirmation must be a boolean.")
        return {"result": public_dict(self.app.run_skill(skill_id, arguments=arguments, confirmed=confirmed))}

    def _new_chat(self, params: dict) -> dict:
        session_id = self._session_id(params)
        with self._session_lock:
            conversation_id = self._new_owned_conversation(session_id)
        return {"conversation_id": conversation_id}

    def _conversations(self, params: dict) -> dict:
        session_id = self._session_id(params)
        with self._session_lock:
            current = self._select_session(session_id)
            owned = self._session_owned_conversations.get(session_id, set())
            items = []
            for conversation in self.app.conversations.conversations():
                if conversation.get("id") not in owned:
                    continue
                messages = conversation.get("messages") or []
                asked = [str(message.get("content") or "") for message in messages if message.get("role") == "user"]
                items.append({
                    "id": str(conversation.get("id") or ""),
                    "title": str(conversation.get("title") or "New Chat"),
                    # For the suggestions of the start screen, which only need the subject.
                    "asked": [text[:200] for text in asked[-5:]],
                    "created_at": str(conversation.get("created_at") or ""),
                    "updated_at": str(conversation.get("updated_at") or ""),
                    "message_count": len(messages),
                    "current": str(conversation.get("id") or "") == current,
                })
        return {"conversations": items}

    def _select_chat(self, params: dict) -> dict:
        session_id = self._session_id(params)
        raw_conversation_id = params.get("conversation_id")
        if not isinstance(raw_conversation_id, str):
            raise CoreAPIRequestError("A valid conversation_id is required.")
        conversation_id = raw_conversation_id.strip()
        if not conversation_id or len(conversation_id) > 128:
            raise CoreAPIRequestError("A valid conversation_id is required.")
        with self._session_lock:
            self._require_owned(session_id, conversation_id)
            self._check_session_capacity(session_id)
            self.app.conversations.get_conversation(conversation_id)
            self._session_conversations[session_id] = conversation_id
        return {"conversation_id": conversation_id}

    def _current_chat(self, params: dict) -> dict:
        session_id = self._session_id(params)
        raw_requested_id = params.get("conversation_id", "")
        if not isinstance(raw_requested_id, str):
            raise CoreAPIRequestError("A valid conversation_id is required.")
        requested_id = raw_requested_id.strip()
        if len(requested_id) > 128:
            raise CoreAPIRequestError("A valid conversation_id is required.")
        with self._session_lock:
            if requested_id:
                self._require_owned(session_id, requested_id)
                self._check_session_capacity(session_id)
                self.app.conversations.get_conversation(requested_id)
                conversation_id = requested_id
                self._session_conversations[session_id] = requested_id
            else:
                conversation_id = self._select_session(session_id)
            current = self.app.conversations.get_conversation(conversation_id)
        for message in current.get("messages") or []:
            # Screens need the files; their stored text can be large.
            if message.get("files"):
                message["files"] = [
                    {"name": str(item.get("name") or ""), "path": self._file_path(item)}
                    for item in message["files"]
                ]
            if message.get("versions"):
                message["versions"] = {"at": message["versions"]["at"], "count": len(message["versions"]["others"]) + 1}
        return {
            "conversation": public_dict(current) if current else None,
            "conversation_id": conversation_id,
        }

    def _delegation_specs(self, params: dict) -> dict:
        self.app.delegation.refresh_catalog()
        return {"specs": public_dict(self.app.delegation.catalog.all())}

    def _capability_specs(self, params: dict) -> dict:
        return {"specs": public_dict(self.app.capabilities.all())}

    def _automations(self, params: dict) -> dict:
        return {"automations": public_dict(self.app.automation.list())}

    def _automation_create(self, params: dict) -> dict:
        name = params.get("name")
        prompt = params.get("prompt")
        interval_seconds = params.get("interval_seconds")
        enabled = params.get("enabled", True)
        if not isinstance(name, str) or not isinstance(prompt, str):
            raise CoreAPIRequestError("Automation name and prompt must be strings.")
        if len(name) > 128 or len(prompt) > 4096:
            raise CoreAPIRequestError("Automation fields exceed the size limit.")
        if isinstance(interval_seconds, bool) or not isinstance(interval_seconds, int):
            raise CoreAPIRequestError("Automation interval must be an integer.")
        if not isinstance(enabled, bool):
            raise CoreAPIRequestError("Automation enabled must be a boolean.")
        return {"automation": public_dict(self.app.automation.create(name, prompt, interval_seconds, enabled))}

    def _automation_set_enabled(self, params: dict) -> dict:
        automation_id = params.get("automation_id")
        enabled = params.get("enabled")
        if not isinstance(automation_id, str) or not automation_id or len(automation_id) > 64:
            raise CoreAPIRequestError("A valid automation_id is required.")
        if not isinstance(enabled, bool):
            raise CoreAPIRequestError("Automation enabled must be a boolean.")
        return {"automation": public_dict(self.app.automation.set_enabled(automation_id, enabled))}

    def _automation_delete(self, params: dict) -> dict:
        automation_id = params.get("automation_id")
        if not isinstance(automation_id, str) or not automation_id or len(automation_id) > 64:
            raise CoreAPIRequestError("A valid automation_id is required.")
        self.app.automation.delete(automation_id)
        return {"ok": True}

    def _refresh_capabilities(self, params: dict) -> dict:
        self.app.delegation.refresh_catalog()
        return {"ok": True}

    def _model_operation(self, params: dict) -> dict:
        operation = params.get("operation")
        model_id = params.get("model_id")
        if not isinstance(operation, str) or not isinstance(model_id, str) or not model_id or len(model_id) > 256:
            raise CoreAPIRequestError("A valid model operation and model_id are required.")
        if operation not in {"load", "unload", "remove"}:
            raise CoreAPIRequestError("Unsupported model operation.")
        manager_operation = "remove_model" if operation == "remove" else operation
        getattr(self.app.model_manager, manager_operation)(model_id)
        return {"ok": True}

    def _plugins(self, params: dict) -> dict:
        return {"plugins": self.app.plugins.status()}

    def _plugin_action(self, params: dict) -> dict:
        plugin_id, action, source = params.get("plugin_id"), params.get("action"), params.get("source", "")
        if not isinstance(plugin_id, str) or len(plugin_id) > 64:
            raise CoreAPIRequestError("A valid plugin_id is required.")
        if not isinstance(action, str) or action not in self.app.plugins.ACTIONS:
            raise CoreAPIRequestError("A known plugin action is required.")
        if not isinstance(source, str) or len(source) > 500 or (
            action in self.app.plugins.SOURCE_ACTIONS and not source.strip()
        ):
            raise CoreAPIRequestError("This plugin action needs a source.")
        self.app.plugins.act(plugin_id, action, source.strip())
        return {"plugins": self.app.plugins.status()}

    def _model_list(self, params: dict) -> dict:
        return self.app.model_list()

    def _search_models(self, params: dict) -> dict:
        text = params.get("text", "")
        if not isinstance(text, str) or len(text) > 100:
            raise CoreAPIRequestError("text must be a short string.")
        return self.app.model_offers.search(text)

    def _model_job(self, params: dict) -> dict:
        return {"job": self.app.model_offers.job()}

    def _allow_device_specs(self, params: dict) -> dict:
        allowed = params.get("allowed")
        if not isinstance(allowed, bool):
            raise CoreAPIRequestError("allowed must be a boolean.")
        self.app.model_offers.allow(allowed)
        return {"ok": True}

    def _download_model(self, params: dict) -> dict:
        self.app.model_offers.download(self._named_model(params))
        return {"ok": True}

    def _discard_download(self, params: dict) -> dict:
        self.app.model_offers.discard(self._named_model(params))
        return {"ok": True}

    def _remove_model_file(self, params: dict) -> dict:
        self.app.remove_model_file(self._named_model(params))
        return {"ok": True}

    def _pause_download(self, params: dict) -> dict:
        self.app.model_offers.downloads.pause()
        return {"ok": True}

    def _media_status(self, params: dict) -> dict:
        return self.app.media.status()

    def _media_list(self, params: dict) -> dict:
        return self.app.media_list()

    def _download_media(self, params: dict) -> dict:
        self.app.media.download(self._named_model(params))
        return {"ok": True}

    def _discard_media(self, params: dict) -> dict:
        self.app.media.discard(self._named_model(params))
        return {"ok": True}

    def _remove_media(self, params: dict) -> dict:
        self.app.media.remove(self._named_model(params))
        return {"ok": True}

    def _choose_media(self, params: dict) -> dict:
        self.app.media.choose(self._named_model(params))
        return {"ok": True}

    def _pause_media(self, params: dict) -> dict:
        self.app.media.downloads.pause()
        return {"ok": True}

    def _keep_picture(self, params: dict) -> dict:
        title = params.get("title")
        if not isinstance(title, str):
            raise CoreAPIRequestError("A title is required.")
        try:
            return self.app.keep_picture(base64.b64decode(str(params.get("image") or ""), validate=True), title)
        except (ValueError, OSError, SyntaxError) as exc:  # Pillow says OSError or SyntaxError for a broken picture.
            raise CoreAPIRequestError("The picture must be PNG in base64.") from exc

    def _speak(self, params: dict) -> dict:
        text, part = params.get("text"), params.get("part", 0)
        if not isinstance(text, str) or len(text) > self.MAX_CHAT_MESSAGE_CHARS:
            raise CoreAPIRequestError("The text must be a string within the size limit.")
        if not isinstance(part, int) or isinstance(part, bool) or part < 0:
            raise CoreAPIRequestError("part must be a whole number from zero.")
        try:
            return self.app.speak(text, part)
        except IndexError as exc:
            raise CoreAPIRequestError("The text has no such part.") from exc

    def _add_model_files(self, params: dict) -> dict:
        paths = params.get("paths")
        if not isinstance(paths, list) or not 0 < len(paths) <= 100 or any(
            not isinstance(item, str) or not item or len(item) > 4096 or chr(0) in item for item in paths
        ):
            raise CoreAPIRequestError("paths must be a list of files.")
        self.app.model_offers.downloads.add([Path(item) for item in paths])
        return {"ok": True}

    def _add_and_install_model(self, params: dict) -> dict:
        path = params.get("path")
        if not isinstance(path, str) or not path.strip() or len(path) > 4096 or chr(0) in path:
            raise CoreAPIRequestError("A valid model package path is required.")
        manager = self.app.model_manager.package_manager
        record = manager.add_model_file(path)
        if not record.get("already_exists"):
            package_id = record["id"]
            try:
                manager.install(package_id, validate_runtime=True)
            except Exception:
                try:
                    manager.remove(package_id, remove_runtime=True)
                except Exception as cleanup_exc:
                    logging.getLogger(__name__).exception("Model install rollback failed for %s", package_id, exc_info=cleanup_exc)
                raise
        self.app.refresh_models()
        return {"record": public_dict(record)}

    def _chat(self, params: dict) -> dict:
        with self._chat_turn(params, self._chat_params(params)) as options:
            if options.pop("steps"):
                raise CoreAPIRequestError("Files are changed with chat_stream.")
            return {"response": public_dict(self.app.chat(**options))}

    def _attachment_preview(self, params: dict) -> dict:
        path, page = params.get("path"), params.get("page", 0)
        if not isinstance(path, str) or not path or len(path) > 4096 or chr(0) in path:
            raise CoreAPIRequestError("A valid attachment path is required.")
        if not isinstance(page, int) or isinstance(page, bool) or page < 0:
            raise CoreAPIRequestError("page must be a whole number from zero.")
        try:
            return self.app.attachment_preview(path, page)
        except IndexError as exc:
            raise CoreAPIRequestError("The file has no such page.") from exc

    def _refresh_models(self, params: dict) -> dict:
        self.app.refresh_models()
        return {"ok": True}

    @contextmanager
    def _idle_chat(self, params: dict) -> Iterator[tuple[str, str]]:
        """Hold a conversation of this session that gets no answer now."""
        session_id = self._session_id(params)
        conversation_id = params.get("conversation_id")
        if not isinstance(conversation_id, str) or not conversation_id or len(conversation_id) > 128:
            raise CoreAPIRequestError("A valid conversation_id is required.")
        with self._session_lock:
            chat_lock = self._session_chat_locks.setdefault(session_id, threading.Lock())
        if not chat_lock.acquire(blocking=False):
            raise ChatBusy("An answer is still being written.")
        try:
            with self._session_lock:
                self._require_owned(session_id, conversation_id)
                yield session_id, conversation_id
        finally:
            chat_lock.release()

    def _delete_chat(self, params: dict) -> dict:
        with self._idle_chat(params) as (session_id, conversation_id):
            self.app.delete_chat(conversation_id)
            self._disown(session_id, conversation_id)
            with self._confirmation_lock:
                self._waiting_results.pop(conversation_id, None)
        return {"ok": True}

    def _rename_chat(self, params: dict) -> dict:
        title = params.get("title")
        title = " ".join(title.split()) if isinstance(title, str) else ""
        if not 0 < len(title) <= self.MAX_TITLE_CHARS:
            raise CoreAPIRequestError(f"A title has 1 to {self.MAX_TITLE_CHARS} characters.")
        with self._idle_chat(params) as (_, conversation_id):
            self.app.conversations.rename(conversation_id, title)
        return {"ok": True}

    def _show_version(self, params: dict) -> dict:
        number, text = self._question(params)
        version = params.get("version")
        if not isinstance(version, int) or isinstance(version, bool):
            raise CoreAPIRequestError("A valid version is required.")
        with self._idle_chat(params) as (_, conversation_id):
            self.app.conversations.show_version(conversation_id, number, text, version)
            with self._confirmation_lock:
                self._waiting_results.pop(conversation_id, None)
        return {"ok": True}

    # What a request may ask for, and what answers it.
    METHODS = {
        "health": _health,
        "resources": _resources,
        "storage": _storage,
        "runtime_health": _runtime_health,
        "engine_status": _engine_status,
        "engine_placement": _engine_placement,
        "model_weight": _model_weight,
        "retry_card": _retry_card,
        "models": _models,
        "main_model": _main_model,
        "memory": _memory,
        "save_memory": _save_memory,
        "web_search": _web_search,
        "set_web_search": _set_web_search,
        "prompt_path": _prompt_path,
        "models_path": _models_path,
        "reload_base_prompt": _reload_base_prompt,
        "set_main_model": _set_main_model,
        "skills": _skills,
        "search_skills": _search_skills,
        "search_files": _search_files,
        "run_skill": _run_skill,
        "new_chat": _new_chat,
        "conversations": _conversations,
        "select_chat": _select_chat,
        "current_chat": _current_chat,
        "delete_chat": _delete_chat,
        "rename_chat": _rename_chat,
        "show_version": _show_version,
        "delegation_specs": _delegation_specs,
        "capability_specs": _capability_specs,
        "automations": _automations,
        "automation_create": _automation_create,
        "automation_set_enabled": _automation_set_enabled,
        "automation_delete": _automation_delete,
        "refresh_capabilities": _refresh_capabilities,
        "model_operation": _model_operation,
        "plugins": _plugins,
        "plugin_action": _plugin_action,
        "model_list": _model_list,
        "search_models": _search_models,
        "model_job": _model_job,
        "allow_device_specs": _allow_device_specs,
        "download_model": _download_model,
        "discard_download": _discard_download,
        "remove_model_file": _remove_model_file,
        "pause_download": _pause_download,
        "media_status": _media_status,
        "media_list": _media_list,
        "download_media": _download_media,
        "discard_media": _discard_media,
        "remove_media": _remove_media,
        "choose_media": _choose_media,
        "pause_media": _pause_media,
        "keep_picture": _keep_picture,
        "speak": _speak,
        "add_model_files": _add_model_files,
        "add_and_install_model": _add_and_install_model,
        "chat": _chat,
        "attachment_preview": _attachment_preview,
        "chat_stream": chat_stream,
        "lend_status": _lend_status,
        "lend_stream": _lend_stream,
        "refresh_models": _refresh_models,
    }


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        server: CoreHTTPServer = self.server  # type: ignore[assignment]
        if self.path != "/api":
            self.send_error(404)
            return
        supplied = self.headers.get("Authorization", "").encode("utf-8")
        if not secrets.compare_digest(supplied, f"Bearer {server.token}".encode("utf-8")):
            self.send_error(401)
            return
        try:
            raw_length = self.headers.get("Content-Length", "")
            if not raw_length.isdecimal() or len(raw_length) > 7:
                raise CoreAPIRequestError("Invalid request size.")
            length = int(raw_length)
            if length <= 0 or length > 2_000_000:
                raise CoreAPIRequestError("Invalid request size.")
            self.connection.settimeout(server.REQUEST_BODY_TIMEOUT_SECONDS)
            try:
                body = self.rfile.read(length)
            except TimeoutError:
                self._write_json(408, {"code": "request_timeout", "error": "Request body timed out."})
                return
            finally:
                self.connection.settimeout(None)
            if len(body) != length:
                raise CoreAPIRequestError("Request body did not match Content-Length.")
            try:
                payload = json.loads(body.decode("utf-8"))
            except (ValueError, RecursionError) as exc:
                raise CoreAPIRequestError("Request body must contain valid UTF-8 JSON within supported nesting limits.") from exc
            result = server.api.dispatch(payload)
            if isinstance(result, ChatStream):
                self._write_stream(result)
                return
            self._write_json(200, result)
        except Exception as exc:
            self._write_json(*failure(exc))

    def _write_stream(self, stream) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        turn = getattr(stream, "turn", None) or Turn()
        turn.on_report = lambda progress: self._write_event({"progress": progress})
        finished = threading.Event()
        threading.Thread(
            target=self._stop_on_hang_up, args=(turn, finished), name="core-stream-watch", daemon=True
        ).start()
        try:
            try:
                for chunk in stream:
                    if not self._write_event({"chunk": str(chunk)}):
                        break  # Nobody is listening any more.
                else:
                    self._write_event({"done": True, "cut": True} if turn.cut else {"done": True})
            except Exception as exc:
                self._write_event({"error": failure(exc)[1]})
        finally:
            finished.set()
            if hasattr(stream, "close"):
                stream.close()  # Saves what was written and frees the conversation.

    def _write_event(self, event: dict) -> bool:
        try:
            self.wfile.write(json.dumps(event, ensure_ascii=False, default=str).encode("utf-8", errors="backslashreplace") + b"\n")
            self.wfile.flush()
            return True
        except OSError:
            return False

    def _stop_on_hang_up(self, turn: Turn, finished: threading.Event) -> None:
        """Stop the answer when the client leaves, also while a model is still thinking.

        The client sends nothing after its request, so a readable connection is a closed one.
        """
        while not finished.is_set():
            try:
                if not select.select([self.connection], [], [], 0.2)[0]:
                    continue
                if finished.is_set() or self.connection.recv(1, socket.MSG_PEEK):
                    return
            except (OSError, ValueError):
                pass
            if not finished.is_set():
                turn.stop()
            return

    def _write_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8", errors="backslashreplace")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args) -> None:
        return


def _loopback_address(host: str):
    if host.lower() == "localhost":
        host = "127.0.0.1"
    try:
        address = ipaddress.ip_address(host)
    except ValueError as exc:
        raise ValueError("Core requires a loopback IP address or localhost.") from exc
    if not address.is_loopback:
        raise ValueError("Core can only bind to a loopback address.")
    return address


class CoreHTTPServer(ThreadingHTTPServer):
    daemon_threads = False
    block_on_close = True
    REQUEST_BODY_TIMEOUT_SECONDS = 10.0

    def get_request(self):
        request, client_address = super().get_request()
        request.settimeout(self.REQUEST_BODY_TIMEOUT_SECONDS)
        return request, client_address

    def __init__(self, address, api: CoreAPI, token: str):
        host, port = address
        local = _loopback_address(host)
        self.address_family = socket.AF_INET6 if local.version == 6 else socket.AF_INET
        super().__init__((str(local), port), Handler)
        self.api = api
        self.token = token


def take_token() -> str:
    """Read the token the app gave Core, and take it out of the environment.

    Every program that Core starts inherits the environment, and some of them read files
    from strangers. With the token they could use the whole API.
    """
    return os.environ.pop("DARLLM_CORE_TOKEN", "")


def run_server(project_root: Path, host: str, port: int, token: str, ready_file: Path | None = None, data_dir: Path | None = None) -> None:
    host = str(_loopback_address(host))
    api = CoreAPI(project_root, data_dir=data_dir)
    api.start()
    server = CoreHTTPServer((host, port), api, token)
    if ready_file:
        ready_file.parent.mkdir(parents=True, exist_ok=True)
        temporary = ready_file.with_name(f".{ready_file.name}.{secrets.token_hex(8)}.tmp")
        try:
            temporary.write_text(json.dumps({"host": host, "port": server.server_port}), encoding="utf-8")
            temporary.replace(ready_file)
        finally:
            temporary.unlink(missing_ok=True)
    def request_shutdown(signum, _frame):
        logging.getLogger(__name__).info("Received shutdown signal %s.", signum)
        threading.Thread(target=server.shutdown, name="core-shutdown", daemon=True).start()

    previous_handlers = {}
    for signum in (signal.SIGINT, signal.SIGTERM):
        try:
            previous_handlers[signum] = signal.getsignal(signum)
            signal.signal(signum, request_shutdown)
        except (ValueError, OSError):
            # Signal registration is only available from the main interpreter thread.
            pass
    try:
        if os.environ.get("DARLLM_PARENT_PIPE") == "1":
            def watch_parent():
                try:
                    while os.read(sys.stdin.fileno(), 1):
                        pass
                finally:
                    server.shutdown()
            threading.Thread(target=watch_parent, name="core-parent-watch", daemon=True).start()
        server.serve_forever()
    finally:
        api.app.automation_scheduler.request_stop()
        server.server_close()
        api.shutdown()
        if ready_file:
            ready_file.unlink(missing_ok=True)
        for signum, previous in previous_handlers.items():
            try:
                signal.signal(signum, previous)
            except (ValueError, OSError):
                pass


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--ready-file", type=Path)
    parser.add_argument("--data-dir", type=Path)
    args = parser.parse_args()
    token = take_token()
    if len(token) < 32:
        raise SystemExit("DARLLM_CORE_TOKEN must be at least 32 characters.")
    run_server(Path(__file__).resolve().parents[2], args.host, args.port, token, args.ready_file, args.data_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
