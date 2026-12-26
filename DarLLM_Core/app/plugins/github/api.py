"""Ask GitHub over HTTPS. Only reading, apart from the sign-in itself."""
from __future__ import annotations

import http.client
import json
import time
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

from app.plugins.base import PluginError

TIMEOUT = 20.0
MAX_REPLY = 20_000_000


class _Redirects(urllib.request.HTTPRedirectHandler):
    """Follow GitHub only to itself, and give the sign-in to no other address.

    The download of a repository is on another host, with its own short-lived key in the link.
    """

    def __init__(self, hosts: set[str], scheme: str) -> None:
        self._hosts = hosts
        self._scheme = scheme

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != self._scheme or target.netloc not in self._hosts:
            raise PluginError("plugin_refused", "GitHub pointed to an address outside GitHub.")
        request = super().redirect_request(req, fp, code, msg, headers, newurl)
        if request is not None and target.netloc != urlsplit(req.full_url).netloc:
            request.remove_header("Authorization")
        return request


class GitHubApi:
    def __init__(self, api: str = "https://api.github.com", web: str = "https://github.com") -> None:
        self.api = api
        self.web = web
        address = urlsplit(api)
        hosts = {address.netloc, "codeload.github.com"}
        self._opener = urllib.request.build_opener(_Redirects(hosts, address.scheme))

    def open(self, path: str, token: str | None = None, /, *, accept: str = "application/vnd.github+json", **query: Any):
        """Return the open reply to ``path``. The caller closes it."""
        wanted = urlencode({key: value for key, value in query.items() if value is not None})
        request = urllib.request.Request(
            f"{self.api}{quote(path, safe='/%')}{'?' + wanted if wanted else ''}",
            headers={"Accept": accept, "User-Agent": "DarLLM", "X-GitHub-Api-Version": "2022-11-28"},
        )
        if token:
            request.add_header("Authorization", f"Bearer {token}")
        return self._send(request)

    def get(self, path: str, token: str | None = None, /, **query: Any) -> Any:
        with self.open(path, token, **query) as reply:
            return _json(reply)

    def text(self, path: str, token: str | None = None, *, accept: str) -> str:
        with self.open(path, token, accept=accept) as reply:
            return _read(reply).decode("utf-8", errors="replace")

    def post(self, path: str, **form: str) -> dict[str, Any]:
        """Send a step of the sign-in. GitHub answers 200 with an "error" field when it says no."""
        request = urllib.request.Request(
            f"{self.web}{path}",
            data=urlencode(form).encode("ascii"),
            headers={"Accept": "application/json", "User-Agent": "DarLLM"},
        )
        with self._send(request) as reply:
            answer = _json(reply)
        if not isinstance(answer, dict):
            raise PluginError("plugin_failed", "GitHub sent an answer that makes no sense.")
        return answer

    def _send(self, request: urllib.request.Request):
        try:
            return self._opener.open(request, timeout=TIMEOUT)
        except urllib.error.HTTPError as exc:
            with exc:
                raise _refusal(exc) from None
        except (OSError, http.client.HTTPException) as exc:
            raise PluginError("plugin_offline", "GitHub cannot be reached. Check the internet connection.") from exc


def _read(reply) -> bytes:
    try:
        body = reply.read(MAX_REPLY + 1)
    except (OSError, http.client.HTTPException) as exc:
        raise PluginError("plugin_offline", "The connection to GitHub was lost.") from exc
    if len(body) > MAX_REPLY:
        raise PluginError("plugin_failed", "GitHub sent more than expected.")
    return body


def _json(reply) -> Any:
    try:
        return json.loads(_read(reply))
    except (ValueError, RecursionError) as exc:
        raise PluginError("plugin_failed", "GitHub sent an answer that makes no sense.") from exc


def _refusal(exc: urllib.error.HTTPError) -> PluginError:
    if exc.code == 401:
        return PluginError("plugin_signed_out", "GitHub no longer accepts the sign-in. The user must sign in again.")
    if exc.code == 429 or (
        exc.code == 403 and (exc.headers.get("X-RateLimit-Remaining") == "0" or exc.headers.get("Retry-After"))
    ):
        wait = exc.headers.get("Retry-After", "")
        reset = exc.headers.get("X-RateLimit-Reset", "")
        seconds = int(wait) if wait.isdecimal() else int(reset) - time.time() if reset.isdecimal() else 3600
        return PluginError(
            "plugin_limit", f"GitHub allows no more requests for about {max(1, round(seconds / 60))} minutes."
        )
    if exc.code in {403, 404, 451}:
        return PluginError("plugin_not_found", "GitHub has nothing there, or does not share it with DarLLM.")
    if exc.code == 409:
        return PluginError("plugin_empty", "The repository is empty.")
    if exc.code == 422:
        return PluginError("plugin_not_found", "GitHub knows no such branch, commit or number.")
    return PluginError("plugin_failed", f"GitHub could not answer (status {exc.code}).")
