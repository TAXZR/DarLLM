"""Ask Tavily, the only address that a web search talks to.

Tavily reads the pages and returns their text. DarLLM never opens a page itself, so a
page cannot run anything here, learn the user's address or send DarLLM into the local
network. Without a key Tavily gives a few searches; a free key gives far more.
"""
from __future__ import annotations

import http.client
import json
import socket
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlsplit

from app.core.turn import Turn

ADDRESS = "https://api.tavily.com"
TIMEOUT = 20.0
MAX_REPLY = 3_000_000
MAX_QUERY = 380


class WebError(RuntimeError):
    """``code`` is "offline", "limit", "key" (Tavily refuses the user's key) or "failed"."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Then the redirect arrives as an error.


class Tavily:
    def __init__(self, address: str = ADDRESS) -> None:
        self.address = address
        self._opener = urllib.request.build_opener(_NoRedirects)

    def search(
        self, query: str, *, key: str = "", results: int, never: list[str], period: str = "", timeout: float = TIMEOUT, turn: Turn | None = None
    ) -> list[dict[str, Any]]:
        """Return the results that make sense, each with url, title, content, score and date. ``period`` is "month" or "year"."""
        wanted = {
            "query": query[:MAX_QUERY], "max_results": results, "search_depth": "basic", "chunks_per_source": 3,
            "exclude_domains": never, "safe_search": True, "include_published_date": True,
        }
        if period:
            wanted["time_range"] = period
        headers = {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "DarLLM"}
        # Never both: with a key, the key's own limits count.
        headers |= {"Authorization": f"Bearer {key}"} if key else {"X-Tavily-Access-Mode": "keyless"}
        request = urllib.request.Request(f"{self.address}/search", data=json.dumps(wanted).encode("utf-8"), headers=headers)
        if turn is not None:
            turn.check()
        try:
            with self._opener.open(request, timeout=min(timeout, TIMEOUT)) as reply:
                body = reply.read(MAX_REPLY + 1)
        except urllib.error.HTTPError as exc:
            with exc:
                raise _refusal(exc.code, bool(key)) from None
        except urllib.error.URLError as exc:
            raise _unreachable(exc.reason) from exc
        except (OSError, http.client.HTTPException) as exc:
            raise _unreachable(exc) from exc
        if len(body) > MAX_REPLY:
            raise WebError("failed", "Tavily sent more than expected.")
        try:
            found = json.loads(body)["results"]
            return [clean for item in found if (clean := _clean(item)) is not None]
        except (ValueError, KeyError, TypeError, RecursionError) as exc:
            raise WebError("failed", "Tavily sent an answer that makes no sense.") from exc


def _clean(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    url, content, score = item.get("url"), item.get("content"), item.get("score")
    if not isinstance(url, str) or not isinstance(content, str) or not content.strip() or len(url) > 2000:
        return None
    try:
        address = urlsplit(url)
        host = (address.hostname or "").removeprefix("www.")
    except ValueError:
        return None
    if address.scheme not in {"https", "http"} or "." not in host:
        return None
    title, published = item.get("title"), item.get("published_date")
    return {
        "url": url,
        "host": host,
        "title": " ".join(title.split())[:200] if isinstance(title, str) and title.strip() else host,
        "content": content,
        "date": published[:16] if isinstance(published, str) else "",  # Tue, 22 Dec 2026
        "score": float(score) if isinstance(score, (int, float)) else 0.0,
    }


def _refusal(status: int, keyed: bool) -> WebError:
    if status in {429, 432, 433, 434}:
        return WebError("limit", "Tavily allows no more searches now.")
    if status in {401, 403} and keyed:
        return WebError("key", "Tavily does not accept this key.")
    return WebError("failed", f"Tavily could not answer (status {status}).")


def _unreachable(reason: object) -> WebError:
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return WebError("failed", "Tavily took too long.")
    return WebError("offline", "Tavily cannot be reached.")
