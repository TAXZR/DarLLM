"""Whether DarLLM may search the web, and the user's own key for it. Off until the user turns it on."""
from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Any

from app.core.store_recovery import atomic_write_text
from app.plugins.secret_store import SecretStore

logger = logging.getLogger(__name__)


class WebSettings:
    def __init__(self, data_dir: Path) -> None:
        self._path = data_dir / "data" / "web_search.json"
        self._secret = SecretStore(data_dir / "data" / "web_search.key")
        self._lock = threading.Lock()
        self._enabled = self._read()

    def _read(self) -> bool:
        try:
            return json.loads(self._path.read_text(encoding="utf-8"))["enabled"] is True
        except FileNotFoundError:
            return False
        except (OSError, ValueError, KeyError, TypeError):
            logger.warning("The choice about web search could not be read, so it is off.")
            return False

    @property
    def enabled(self) -> bool:
        return self._enabled

    def key(self) -> str:
        return str((self._secret.load() or {}).get("key") or "")

    def status(self) -> dict[str, Any]:
        """What the screens show. The key itself never leaves Core."""
        return {"enabled": self._enabled, "has_key": bool(self.key())}

    def save(self, enabled: bool | None = None, key: str | None = None) -> None:
        """Change what is given. An empty key removes the one that is stored."""
        with self._lock:
            if key:
                self._secret.save({"key": key})
            elif key is not None:
                self._secret.clear()
            if enabled is not None:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write_text(self._path, json.dumps({"enabled": enabled}))
                self._enabled = enabled
