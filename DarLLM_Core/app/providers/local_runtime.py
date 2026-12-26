from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import base64
import json
import os
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
import urllib.parse
from http.client import HTTPConnection
from pathlib import Path
from typing import Any, Iterator

from app.core.config import get_config
from app.core.file_types import IMAGE_EXTENSIONS
from app.core.pictures import CONVERTED, for_model
from app.core.models import AIRequest, AIResponse, ModelInfo
from app.core.model_system.package_inspector import is_embedding_name
from app.core.model_system.transports import ModelTransport
from app.core.errors import RuntimeUnavailable
from app.core.token_budget import PromptTooLong
from app.core.turn import Turn, TurnStopped, open_url, turn_of
from app.providers.base import AIProvider

_KNOCK = 0.3  # Seconds. An open port on the same computer accepts in far less, however busy its program is.


class LocalRuntimeProvider(AIProvider, ModelTransport):

    """Compatibility runtime for local model execution.

    The implementation currently speaks to the configured local engine API;
    the application-facing contract remains backend-agnostic."""

    def __init__(
        self,
        base_url: str | None = None,
        *,
        request_timeout: float | None = None,
        stream_timeout: float | None = None,
        context_window: int | None = None,
        max_output_tokens: int | None = None,
    ) -> None:
        config = get_config()
        configured = base_url or config.local_runtime_url
        self._base_url = configured.rstrip("/")
        self.request_timeout = request_timeout if request_timeout is not None else config.runtime_request_timeout
        self.stream_timeout = stream_timeout if stream_timeout is not None else config.runtime_stream_timeout
        self.context_window = context_window if context_window is not None else config.model_context_window
        self.max_output_tokens = max_output_tokens if max_output_tokens is not None else config.model_max_output_tokens
        self._server_process: subprocess.Popen[str] | None = None
        self._known_models: set[str] = set()
        self._running_models: set[str] = set()
        self._was_healthy = True

    @property
    def executable(self) -> str | None:
        found = shutil.which("ollama")

        if found:
            return found

        candidates = [
            r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe",
            r"%ProgramFiles%\Ollama\ollama.exe",
        ]

        for raw in candidates:
            path = os.path.expandvars(raw)
            if os.path.exists(path):
                return path

        return None

    def _request(
        self,
        path: str,
        payload: dict[str, Any] | None = None,
        timeout: float | None = None,
        http_method: str | None = None,
    ) -> dict[str, Any]:
        timeout = self.request_timeout if timeout is None else timeout
        data = None
        headers = {"Content-Type": "application/json"}

        if payload is not None:
            data = json.dumps(payload).encode("utf-8")

        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers=headers,
            method=http_method or ("POST" if data is not None else "GET"),
        )

        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read()
            if not raw:
                return {}
            return json.loads(
                raw.decode("utf-8")
            )

    @property
    def base_url(self) -> str:
        return self._base_url

    def request(
        self,
        path: str,
        payload: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        timeout = self.request_timeout if timeout is None else timeout
        return self._request(path, payload, timeout)

    def stream_request(
        self,
        path: str,
        payload: dict[str, Any],
        timeout: float | None = None,
        turn: Turn | None = None,
    ) -> Iterator[bytes]:
        timeout = self.stream_timeout if timeout is None else timeout
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with open_url(req, timeout, turn) as response:
                yield from response
        except urllib.error.HTTPError as exc:
            raise self._refusal("Local runtime", exc) from exc

    @staticmethod
    def _refusal(name: str, exc: urllib.error.HTTPError) -> RuntimeError:
        detail = exc.read().decode("utf-8", errors="replace")
        kind = PromptTooLong if exc.code == 400 and "context length" in detail else RuntimeError
        return kind(f"{name} returned HTTP {exc.code}: {detail[:500]}")

    def generate_chat_stream(
        self,
        payload: dict[str, Any],
        timeout: float | None = None,
        turn: Turn | None = None,
    ) -> Iterator[bytes]:
        yield from self.stream_request("/api/chat", payload, timeout=timeout, turn=turn)

    def validate_chat(
        self,
        model_name: str,
        prompt: str,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        return self._request(
            "/api/chat",
            {
                "model": model_name,
                "messages": [{"role": "user", "content": prompt}],
                "stream": False,
                "think": False,
                "options": {"temperature": 0, "num_predict": 8},
            },
            timeout=timeout,
        )

    def blob_exists(self, digest: str, timeout: float | None = None) -> bool:
        request = urllib.request.Request(
            f"{self.base_url}/api/blobs/sha256:{digest}",
            method="HEAD",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.status == 200
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return False
            raise

    def upload_blob(self, digest: str, source_path: str, timeout: float | None = None) -> int:
        path = f"/api/blobs/sha256:{digest}"
        parsed = urllib.parse.urlparse(self.base_url)
        connection = HTTPConnection(
            parsed.hostname or "127.0.0.1",
            parsed.port or 11434,
            timeout=timeout,
        )
        source = Path(source_path)
        try:
            connection.putrequest("POST", path)
            connection.putheader("Content-Type", "application/octet-stream")
            connection.putheader("Content-Length", str(source.stat().st_size))
            connection.endheaders()
            with source.open("rb") as stream:
                for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
                    connection.send(chunk)
            response = connection.getresponse()
            response.read()
            return response.status
        finally:
            connection.close()

    def status(self, model_id: str) -> str:
        model_name = self._backend_name(model_id)
        if model_name in self._running_models:
            return "running"
        if model_name in self._known_models:
            return "idle"
        return "unloaded"

    def health(self) -> bool:
        try:
            self._knock()
            req = urllib.request.Request(self.base_url, method="GET")

            with urllib.request.urlopen(req, timeout=self.request_timeout) as response:
                healthy = response.status == 200
        except Exception as exc:
            # Screens ask every few seconds, so only the change is worth a line.
            if self._was_healthy:
                logger.warning("Local runtime does not answer: %s", exc)
            healthy = False
        self._was_healthy = healthy
        return healthy

    def _knock(self) -> None:
        """Fail at once when nothing listens on this computer. Windows takes two seconds to refuse a closed port."""
        address = urllib.parse.urlsplit(self.base_url)
        if address.hostname in {"127.0.0.1", "::1", "localhost"}:
            socket.create_connection((address.hostname, address.port or 80), timeout=_KNOCK).close()

    def delete_model(self, model_name: str, timeout: float | None = None) -> None:
        config = get_config()
        self._request(
            "/api/delete",
            {"model": model_name},
            timeout=config.delete_timeout if timeout is None else timeout,
            http_method="DELETE",
        )

    def create_model_from_blob(
        self,
        model_name: str,
        filename: str,
        digest: str,
        timeout: float | None = None,
    ) -> Iterator[bytes]:
        payload = {
            "model": model_name,
            "files": {filename: f"sha256:{digest}"},
            "stream": True,
        }
        yield from self.stream_request("/api/create", payload, timeout=timeout)

    def list_model_names(self, timeout: float | None = None) -> set[str]:
        data = self._request("/api/tags", timeout=timeout)
        return {
            str(item.get("name"))
            for item in data.get("models", [])
            if item.get("name")
        }

    def list_running_model_names(self, timeout: float | None = None) -> set[str]:
        data = self._request("/api/ps", timeout=timeout)
        return {
            str(item.get("name"))
            for item in data.get("models", [])
            if item.get("name")
        }

    def load_model(self, model_name: str, timeout: float | None = None) -> None:
        self._request(
            "/api/generate",
            {
                "model": model_name,
                "prompt": "",
                "stream": False,
                "think": False,
                "keep_alive": "10m",
                "options": {"num_predict": 1},
            },
            timeout=timeout,
        )

    def unload_model(self, model_name: str, timeout: float | None = None) -> None:
        self._request(
            "/api/generate",
            {
                "model": model_name,
                "prompt": "",
                "stream": False,
                "think": False,
                "keep_alive": 0,
            },
            timeout=timeout,
        )
        self._running_models.discard(model_name)

    def cleanup_runtime_memory(self) -> None:
        """Reconcile the external runtime after a lifecycle transition."""
        try:
            self._running_details()
        except Exception as exc:
            logger.exception("Failed to refresh local runtime memory state", exc_info=exc)

    def ensure_server(self) -> bool:
        if self.health():
            return True

        executable = self.executable
        if not executable:
            return False

        try:
            self._server_process = subprocess.Popen(
                [executable, "serve"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:
            logger.exception("Ollama could not be started.")
            return False

        for _ in range(30):
            if self.health():
                return True
            time.sleep(0.25)

        return False

    def _running_details(self) -> dict[str, dict[str, Any]]:
        try:
            data = self._request("/api/ps")
            details = {str(item["name"]): item for item in data.get("models", []) if item.get("name")}
        except Exception:
            logger.exception("Ollama did not say which models are loaded.")
            return {name: {} for name in self._running_models}
        self._running_models = set(details)
        return details

    @staticmethod
    def _gb(value: Any) -> float | None:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None

        return round(number / (1024 ** 3), 2)

    def _show_model(self, model_name: str) -> dict[str, Any]:
        try:
            return self._request(
                "/api/show",
                {"name": model_name},
                timeout=self.request_timeout,
            )
        except Exception:
            logger.exception("Ollama did not describe %s.", model_name)
            return {}

    @staticmethod
    def _capabilities(
        model_name: str,
        tag_data: dict[str, Any],
        show_data: dict[str, Any],
    ) -> list[str]:
        raw_caps = show_data.get("capabilities")
        family = str((tag_data.get("details") or {}).get("family") or "").lower()
        # A model that only turns text into numbers cannot answer anyone.
        embeds = "bert" in family or is_embedding_name(model_name)
        capabilities: set[str] = set() if raw_caps or embeds else {"chat"}

        if isinstance(raw_caps, list):
            aliases = {
                "completion": "chat",
                "generate": "chat",
                "thinking": "reasoning",
            }

            for item in raw_caps:
                cap = str(item).strip().lower()

                if cap:
                    capabilities.add(aliases.get(cap, cap))

        model_info = show_data.get("model_info")

        if isinstance(model_info, dict):
            text = " ".join(
                f"{key} {value}"
                for key, value in model_info.items()
            ).lower()

            if "vision" in text or "image" in text:
                capabilities.add("vision")

        lowered = model_name.lower()

        vision_markers = (
            "vision",
            "-vl",
            ":vl",
            "llava",
            "minicpm-v",
            "qwen2.5-vl",
            "qwen3-vl",
            "gemma3",
        )

        if any(marker in lowered for marker in vision_markers):
            capabilities.add("vision")

        return sorted(capabilities)

    @staticmethod
    def _in_the_cloud(model_name: str, tag_data: dict[str, Any]) -> bool:
        """Whether Ollama only passes the conversation on to its own servers."""
        return bool(tag_data.get("remote_host") or tag_data.get("remote_model")) or model_name.lower().endswith(("-cloud", ":cloud"))

    def _model_info(
        self,
        model_name: str,
        status: str,
        tag_data: dict[str, Any] | None = None,
        running_data: dict[str, Any] | None = None,
        show_data: dict[str, Any] | None = None,
    ) -> ModelInfo:
        tag_data = tag_data or {}
        running_data = running_data or {}
        show_data = show_data or {}

        details = tag_data.get("details") or {}

        family = str(details.get("family") or "unknown")
        parameter_size = str(details.get("parameter_size") or "")
        quantization = str(details.get("quantization_level") or "")

        vram_gb = self._gb(running_data.get("size_vram"))
        total_size_gb = self._gb(tag_data.get("size"))

        cloud = self._in_the_cloud(model_name, tag_data)
        metadata: dict[str, Any] = {
            "backend_model": model_name,
            "local": not cloud,
            "cloud": cloud,
            "runtime": "local",
            "family": family,
            "parameter_size": parameter_size,
            "quantization": quantization,
            "installed_size_gb": total_size_gb,
        }

        lengths = [
            value for key, value in (show_data.get("model_info") or {}).items()
            if str(key).endswith(".context_length") and isinstance(value, int) and value > 0
        ]
        if lengths:
            metadata["context_window"] = min(lengths)

        if isinstance(show_data.get("details"), dict):
            metadata["show_details"] = show_data["details"]

        if running_data:
            metadata["expires_at"] = running_data.get("expires_at")
            metadata["context_length"] = running_data.get("context_length")

        return ModelInfo(
            id=f"local:{model_name}",
            name=model_name if cloud else f"{model_name} • Local",
            provider="local-runtime",
            kind="local",
            status=status,
            capabilities=self._capabilities(
                model_name,
                tag_data,
                show_data,
            ),
            vram_gb=vram_gb,
            ram_gb=total_size_gb,
            metadata=metadata,
            runtime="local",
            source="local-runtime",
        )

    def list_models(self) -> list[ModelInfo]:
        # Looking for models does not open Ollama: whoever closed it wants it closed.
        if not self.health():
            # An empty list would mean that every local model was removed.
            raise RuntimeUnavailable("Local runtime service is unavailable.")

        try:
            tags = self._request("/api/tags")

            installed = {
                str(item.get("name")): item
                for item in tags.get("models", [])
                if item.get("name")
                and not str(item.get("name")).startswith(
                    ("darllm-package-", "darllm-validation-")
                )
            }

            running_details = self._running_details()
            self._known_models = set(installed)
            models: list[ModelInfo] = []

            for model_name, tag_data in installed.items():
                status = "running" if model_name in running_details else "idle"

                models.append(
                    self._model_info(
                        model_name,
                        status,
                        tag_data=tag_data,
                        running_data=running_details.get(model_name),
                        show_data=self._show_model(model_name),
                    )
                )

            return models

        except urllib.error.HTTPError as exc:
            raise RuntimeError(
                f"Local runtime returned HTTP {exc.code}."
            ) from exc
        except Exception as exc:
            raise RuntimeError(
                f"Could not inspect local runtime models: {exc}"
            ) from exc

    @staticmethod
    def _backend_name(model_id: str) -> str:
        return (
            model_id.split(":", 1)[1]
            if model_id.startswith("local:")
            else model_id
        )

    def load(self, model_id: str) -> None:
        config = get_config()
        if not self.ensure_server():
            raise RuntimeError(
                "Local runtime is not running. Install the configured local engine or restart DarLLM."
            )

        model_name = self._backend_name(model_id)

        if not self._known_models:
            self.list_models()

        if model_name not in self._known_models:
            raise RuntimeError(
                f"Local model '{model_name}' is not installed."
            )

        payload = {
            "model": model_name,
            "prompt": "",
            "stream": False,
            "think": False,
            "keep_alive": "5m",
        }

        self._request(
            "/api/generate",
            payload,
            timeout=config.load_timeout,
        )

        self._running_models.add(model_name)

    def unload(self, model_id: str) -> None:
        model_name = self._backend_name(model_id)
        self._running_models.discard(model_name)

        try:
            self.unload_model(model_name, timeout=30)
        except Exception:
            logger.exception("Ollama did not unload %s.", model_name)
            pass

    def remove_model(self, model_id: str) -> None:
        """Permanently delete a user-managed local model."""
        if not self.ensure_server():
            raise RuntimeError("Local runtime service is unavailable.")

        model_name = self._backend_name(model_id)
        self.unload(model_id)
        # Ollama exposes model deletion as HTTP DELETE. The generic request
        # helper defaults to POST when a JSON body is present, which caused
        # Model Manager's Remove action to fail with HTTP 405.
        self.delete_model(model_name, timeout=60)
        self._known_models.discard(model_name)
        self._running_models.discard(model_name)

    def generate(
        self,
        request: AIRequest,
        model_id: str,
    ) -> AIResponse:
        hidden: list[str] = []
        tokens = list(self.generate_stream(request, model_id, hidden))

        return AIResponse(
            text="".join(tokens),
            model_id=model_id,
            provider="local-runtime",
            metadata={
                "model": model_id,
                "hidden_thinking": "".join(hidden),
            },
        )

    def generate_stream(
        self,
        request: AIRequest,
        model_id: str,
        hidden: list[str] | None = None,
    ) -> Iterator[str]:
        """Yield the answer. Private reasoning goes to ``hidden``, never to the answer."""
        if not self.ensure_server():
            raise RuntimeUnavailable("Local runtime service is unavailable.")

        turn = turn_of(request.metadata)
        window = int(request.metadata.get("context_window") or self.context_window)
        model_name = self._backend_name(model_id)

        messages = request.turns()

        message: dict[str, Any] = messages[-1]
        images: list[str] = []

        for attachment in request.attachments:
            path = Path(str(attachment)).expanduser().resolve()

            if path.suffix.lower() not in IMAGE_EXTENSIONS:
                continue

            if not path.exists():
                raise FileNotFoundError(f"Image not found: {path}")

            if not path.is_file():
                raise ValueError(f"Not a file: {path}")

            raw = for_model(path)[1] if path.suffix.lower() in CONVERTED else path.read_bytes()
            images.append(base64.b64encode(raw).decode("ascii"))

        if images:
            message["images"] = images

        sampling = request.metadata.get("sampling") or {}
        payload = {
            "model": model_name,
            "messages": messages,
            "stream": True,
            "think": False,
            "options": {
                "temperature": sampling.get("temperature", 0.2 if images else 0.15),
                "top_p": 0.85,
                "num_ctx": window,
                "num_predict": min(self.max_output_tokens, window // 4),
            },
        }

        data = json.dumps(payload).encode("utf-8")

        req = urllib.request.Request(
            f"{self.base_url}/api/chat",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        try:
            with open_url(req, self.stream_timeout, turn) as response:
                self._running_models.add(model_name)

                for line in response:
                    line = line.strip()

                    if not line:
                        continue

                    chunk = json.loads(line.decode("utf-8"))
                    message_data = chunk.get("message", {})
                    content = message_data.get("content", "")
                    thinking = message_data.get("thinking", "")

                    # Hidden reasoning is never yielded to the UI, but it is
                    # retained internally so the Main AI can recover a
                    # structured delegation directive when a model emits it
                    # through its private channel.
                    if thinking and hidden is not None:
                        hidden.append(str(thinking))
                    if content:
                        yield content

                    if chunk.get("done", False):
                        if turn is not None:
                            turn.cut = chunk.get("done_reason") == "length"
                        break

            if turn is not None:
                turn.check()

        except urllib.error.HTTPError as exc:
            raise self._refusal("Local runtime", exc) from exc

        except TurnStopped:
            raise

        except Exception as exc:
            if turn is not None and turn.stopped:
                raise TurnStopped() from exc
            if isinstance(exc, (urllib.error.URLError, ConnectionError)):
                raise RuntimeUnavailable(f"Could not contact local runtime: {exc}") from exc
            raise RuntimeError(
                f"Could not contact local runtime: {exc}"
            ) from exc

