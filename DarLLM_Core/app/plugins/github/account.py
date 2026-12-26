"""Sign in to GitHub by typing a short code on GitHub's own page (the device flow).

DarLLM never sees the password and needs no secret of its own. GitHub gives a
key that lasts eight hours, and another one that renews it.
"""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from app.core.file_lock import file_lock
from app.plugins.base import PluginError, SignIn
from app.plugins.github.api import GitHubApi
from app.plugins.secret_store import SecretStore

logger = logging.getLogger(__name__)

RENEW_BEFORE = 300  # Seconds.


class GitHubAccount:
    def __init__(self, api: GitHubApi, client_id: str, secrets: SecretStore, on_change: Callable[[], None]) -> None:
        self._api = api
        self._client_id = client_id
        self._secrets = secrets
        self._on_change = on_change
        self._lock = threading.RLock()  # Guards the fields below.
        self._renewing = threading.Lock()
        self._keys = secrets.load() if client_id else None
        self._waiting: dict[str, str] | None = None
        self._cancel = threading.Event()
        self._error: str | None = None

    @property
    def signed_in(self) -> bool:
        with self._lock:
            return self._keys is not None

    def status(self) -> SignIn:
        with self._lock:
            if not self._client_id:
                return SignIn("unavailable")
            if self._waiting:
                return SignIn("waiting", code=self._waiting["code"], url=self._waiting["url"])
            if self._keys:
                return SignIn("signed_in", account=self._keys.get("login"))
            return SignIn("signed_out", error=self._error)

    def sign_in(self) -> None:
        if not self._client_id:
            raise PluginError("plugin_no_sign_in", "This build of DarLLM has no GitHub sign-in.")
        answer = self._api.post("/login/device/code", client_id=self._client_id)
        if "device_code" not in answer or "user_code" not in answer:
            raise PluginError("plugin_failed", f"GitHub refused the sign-in: {answer.get('error')}")
        with self._lock:
            self._cancel.set()  # An earlier code is no longer shown.
            self._cancel = cancel = threading.Event()
            self._error = None
            # A fixed page, so that no answer can send the user anywhere else.
            self._waiting = {"code": str(answer["user_code"]), "url": f"{self._api.web}/login/device"}
        threading.Thread(
            target=self._wait,
            args=(str(answer["device_code"]), int(answer.get("interval", 5)), int(answer.get("expires_in", 900)), cancel),
            name="github-sign-in",
            daemon=True,
        ).start()

    def _wait(self, device_code: str, interval: int, lasts: int, cancel: threading.Event) -> None:
        """Ask GitHub until the user has typed the code, refused, or let it run out."""
        deadline = time.monotonic() + lasts
        error: str | None = "plugin_code_expired"
        keys: dict[str, Any] | None = None
        while time.monotonic() < deadline and not cancel.wait(interval):
            try:
                answer = self._api.post(
                    "/login/oauth/access_token",
                    client_id=self._client_id,
                    device_code=device_code,
                    grant_type="urn:ietf:params:oauth:grant-type:device_code",
                )
                if "access_token" in answer:
                    keys = _keys(answer)
                    keys["login"] = str(self._api.get("/user", keys["access"]).get("login") or "")
                    error = None
                    break
            except PluginError as exc:
                if exc.code == "plugin_offline" and keys is None:
                    continue  # The code still counts when the connection returns.
                error = exc.code
                break
            except Exception:
                logger.exception("The GitHub sign-in failed.")
                error = "plugin_failed"
                break
            reason = answer.get("error")
            if reason == "slow_down":
                interval = int(answer.get("interval", interval + 5))
            elif reason != "authorization_pending":
                error = {"access_denied": "plugin_denied", "expired_token": "plugin_code_expired"}.get(
                    str(reason), "plugin_failed"
                )
                break
        with self._lock:
            if cancel.is_set():
                return
            self._waiting = None
            self._error = error
            if keys and not error:
                self._keep(keys)
        if not error:
            self._on_change()

    def _keep(self, keys: dict[str, Any]) -> None:
        with self._lock:
            self._keys = keys
        try:
            self._secrets.save(keys)
        except OSError:
            logger.exception("The GitHub sign-in could not be saved; it lasts until DarLLM closes.")

    def cancel(self) -> None:
        with self._lock:
            self._cancel.set()
            self._waiting = None

    def sign_out(self, error: str | None = None) -> None:
        with self._lock:
            self.cancel()
            self._keys = None
            self._error = error
            self._secrets.clear()

    def token(self) -> str | None:
        """Return a key that works now, or None for someone who did not sign in."""
        with self._lock:
            keys = self._keys
        if keys is None or not _ends_soon(keys):
            return keys["access"] if keys else None
        # A renewal ends the old pair, so two of them must never run at once, also not in two processes.
        self._secrets.path.parent.mkdir(parents=True, exist_ok=True)
        with self._renewing, file_lock(self._secrets.path.with_suffix(".lock")):
            keys = self._secrets.load() or keys
            if _ends_soon(keys):
                answer = self._api.post(
                    "/login/oauth/access_token",
                    client_id=self._client_id,
                    grant_type="refresh_token",
                    refresh_token=str(keys.get("refresh") or ""),
                )
                if "access_token" not in answer:
                    self.sign_out("plugin_signed_out")
                    self._on_change()
                    raise PluginError("plugin_signed_out", "The GitHub sign-in ended. The user must sign in again.")
                keys = {**_keys(answer), "login": keys.get("login")}
            with self._lock:
                if self._keys is None:  # Signed out while the renewal was on its way.
                    return None
                self._keep(keys)
        return keys["access"]


def _keys(answer: dict[str, Any]) -> dict[str, Any]:
    lasts = answer.get("expires_in")
    return {
        "access": str(answer["access_token"]),
        "refresh": answer.get("refresh_token"),
        "until": time.time() + int(lasts) if lasts else None,
    }


def _ends_soon(keys: dict[str, Any]) -> bool:
    return bool(keys.get("until")) and keys["until"] - time.time() < RENEW_BEFORE
