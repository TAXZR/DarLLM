from __future__ import annotations
import hashlib
import json
from threading import Event, Lock
from typing import Any, Callable
ConfirmationHandler = Callable[[str, str, dict[str, Any], Event, dict[str, Any]], None]
def confirmation_id(capability_id: str, arguments: dict[str, Any]) -> str:
    """Identify one exact operation, so approval cannot carry over to other arguments."""
    payload = json.dumps([capability_id, arguments], ensure_ascii=True, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class ConfirmationRequired(RuntimeError):
    """The user must approve this exact operation before the request can continue."""
    def __init__(self, capability_id: str, description: str, arguments: dict[str, Any]) -> None:
        super().__init__(description)
        self.capability_id = capability_id
        self.description = description
        self.arguments = arguments
        self.confirmation_id = confirmation_id(capability_id, arguments)


class ConfirmationBroker:
    """Application-owned confirmation boundary; models cannot approve operations."""
    def __init__(self, timeout_seconds: float = 120.0) -> None:
        self.timeout_seconds = timeout_seconds
        self._handler: ConfirmationHandler | None = None
        self._lock = Lock()
    def set_handler(self, handler: ConfirmationHandler | None) -> None:
        with self._lock:
            self._handler = handler
    def request(self, capability_id: str, description: str, arguments: dict[str, Any]) -> bool:
        return bool(self._ask(capability_id, description, arguments).get("confirmed"))
    def perform(
        self,
        capability_id: str,
        description: str,
        arguments: dict[str, Any],
        operation: Callable[[], Any],
    ) -> tuple[bool, Any]:
        """Run an approved operation and return ``(approved, result)``.

        Asking about a second operation restarts the whole request. The handler
        may offer ``completed``, the results of that request so far, so that an
        operation which already ran is not run again.
        """
        answer = self._ask(capability_id, description, arguments)
        if not answer.get("confirmed"):
            return False, None
        completed = answer.get("completed")
        if completed is None:
            return True, operation()
        key = confirmation_id(capability_id, arguments)
        if key not in completed:
            completed[key] = operation()
        return True, completed[key]
    def _ask(self, capability_id: str, description: str, arguments: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            handler = self._handler
        if handler is None:
            return {}
        event = Event()
        result: dict[str, Any] = {"confirmed": False}
        handler(capability_id, description, arguments, event, result)
        return result if event.wait(self.timeout_seconds) else {}
