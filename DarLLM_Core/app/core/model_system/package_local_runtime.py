from __future__ import annotations

from app.core.config import get_config

import hashlib
import json
import queue
import threading
import logging
import re
from collections.abc import Iterator
from pathlib import Path

from app.core.models import AIRequest, AIResponse, ModelInfo
from app.core.errors import RuntimeUnavailable
from app.core.model_system.package_manager import ModelPackageManager
from app.core.model_system.runtime import ModelRuntime
from app.core.model_system.transports import ModelTransport
from app.core.token_budget import PromptTooLong
from app.core.turn import TurnStopped, turn_of

logger = logging.getLogger(__name__)


class PackageLocalRuntime(ModelRuntime):
    """GGUF runtime over an injected model transport."""

    runtime_id = "gguf"
    supported_formats = frozenset({"gguf"})

    def __init__(self, package_manager: ModelPackageManager, transport: ModelTransport) -> None:
        if not isinstance(transport, ModelTransport):
            raise TypeError("PackageLocalRuntime requires a ModelTransport implementation.")
        self.package_manager = package_manager
        self.transport = transport
        self._known_models: set[str] = set()
        self._running_models: set[str] = set()

    def health(self) -> bool:
        return bool(self.transport.health())

    def status(self, model_id: str) -> str:
        package_id = self._package_id(model_id)
        runtime_name = self._runtime_model(package_id)
        if runtime_name in self._running_models:
            return "running"
        if runtime_name in self._known_models:
            return "idle"
        return "unloaded"

    def can_handle(self, model: ModelInfo) -> bool:
        formats = {
            str(item).strip().lower()
            for item in model.metadata.get("model_formats", [])
        }
        if not formats:
            model_format = str(model.metadata.get("model_format", "")).strip().lower()
            if model_format:
                formats.add(model_format)
        return bool(formats & self.supported_formats)

    @staticmethod
    def _safe_runtime_name(sha256: str, *, validation: bool = False) -> str:
        prefix = "darllm-validation-" if validation else "darllm-"
        return f"{prefix}{sha256[:16].lower()}:latest"

    @staticmethod
    def _is_safe_model_name(name: str) -> bool:
        return re.fullmatch(
            r"[a-z0-9][a-z0-9.-]{0,79}:"
            r"[a-z0-9][a-z0-9._-]{0,79}",
            name,
        ) is not None

    @staticmethod
    def _sha256_file(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def _runtime_model(self, package_id: str) -> str:
        record = self.package_manager.get(package_id)
        existing = str(record.get("runtime_model") or "").strip()
        if existing and self._is_safe_model_name(existing):
            return existing

        validation = record.get("model_info", {}).get("validator", {})
        digest = str(validation.get("gguf_sha256") or "").strip().lower()
        if not digest and record.get("install_dir"):
            ggufs = list(Path(str(record["install_dir"])).glob("*.gguf"))
            if len(ggufs) == 1:
                digest = self._sha256_file(ggufs[0])
                record.setdefault("model_info", {}).setdefault("validator", {})[
                    "gguf_sha256"
                ] = digest
                self.package_manager._save_registry()
        if not digest:
            raise RuntimeError("Could not determine the model fingerprint.")
        return self._safe_runtime_name(digest)

    def _runtime_exists(self, runtime_name: str) -> bool:
        if not self.health():
            return False
        self._known_models = self.transport.list_model_names(timeout=8)
        return runtime_name in self._known_models

    def _refresh_state(self) -> tuple[set[str], set[str]]:
        """Refresh known and running runtime inventories in one boundary call."""
        known = self.transport.list_model_names(timeout=8)
        running = self.transport.list_running_model_names(timeout=8)
        self._known_models = set(known)
        self._running_models = set(running)
        return self._known_models, self._running_models

    def _installed_gguf(self, package_id: str) -> tuple[Path, str]:
        record = self.package_manager.get(package_id)
        if not record.get("installed"):
            raise RuntimeError("The model package is not installed.")
        install_dir = Path(str(record["install_dir"])).resolve()
        ggufs = list(install_dir.glob("*.gguf"))
        if len(ggufs) != 1:
            raise RuntimeError("Validated package must contain exactly one GGUF file.")
        gguf = ggufs[0]
        validation = record.get("model_info", {}).get("validator", {})
        digest = str(validation.get("gguf_sha256") or "").strip().lower()
        if not digest:
            digest = self._sha256_file(gguf)
            record.setdefault("model_info", {}).setdefault("validator", {})[
                "gguf_sha256"
            ] = digest
            self.package_manager._save_registry()
        return gguf, digest

    def _blob_exists(self, digest: str) -> bool:
        return bool(self.transport.blob_exists(digest))

    def _upload_blob(self, gguf: Path, digest: str) -> None:
        if self._blob_exists(digest):
            return
        status = self.transport.upload_blob(
            digest,
            str(gguf),
            timeout=900,
        )
        if status != 201:
            raise RuntimeError(f"Runtime rejected GGUF blob upload (HTTP {status}).")

    def _create_from_gguf(self, model_name: str, gguf: Path, digest: str) -> None:
        self._upload_blob(gguf, digest)
        success = False
        for raw_line in self.transport.create_model_from_blob(
            model_name,
            gguf.name,
            digest,
            timeout=900,
        ):
            line = raw_line.strip()
            if not line:
                continue
            event = json.loads(line.decode("utf-8", errors="replace"))
            if event.get("error"):
                raise RuntimeError(str(event["error"]))
            if str(event.get("status", "")).lower() == "success":
                success = True
        if not success and not self._runtime_exists(model_name):
            raise RuntimeError("Runtime did not create the model.")

    def _delete_runtime(self, model_name: str) -> None:
        if not model_name:
            return
        try:
            if not self.health():
                raise RuntimeError("Model runtime is unavailable.")
            if model_name not in self.transport.list_model_names(timeout=8):
                return
            self.transport.delete_model(model_name, timeout=30)
        except Exception as exc:
            logger.exception("Failed to remove runtime model %s", model_name, exc_info=exc)
            raise RuntimeError(f"Could not remove runtime model '{model_name}'.") from exc

    def list_models(self) -> list[ModelInfo]:
        installed = [record for record in self.package_manager.all() if record.get("installed")]
        if not installed:
            return []
        if not self.health():
            raise RuntimeUnavailable("The runtime of the installed model packages is unavailable.")
        _, running = self._refresh_state()
        models: list[ModelInfo] = []
        for record in installed:
            package_id = str(record.get("id") or "").strip()
            if not package_id:
                continue
            try:
                model = self.package_manager.model_info(package_id)
                runtime_name = self._runtime_model(package_id)
            except Exception as exc:
                logger.exception("Failed to load package model %s", package_id, exc_info=exc)
                continue
            model.provider = "package-local"
            model.runtime = "gguf"
            model.source = "local-zip"
            model.status = "running" if runtime_name in running else "idle"
            model.metadata["runtime_model"] = runtime_name
            model.metadata["runtime_running"] = runtime_name in running
            models.append(model)
        return models

    def validate_package(self, package_id: str) -> None:
        gguf, digest = self._installed_gguf(package_id)
        runtime_name = self._safe_runtime_name(digest, validation=True)
        self._delete_runtime(runtime_name)
        try:
            self._create_from_gguf(runtime_name, gguf, digest)
            response = self.transport.validate_chat(
                runtime_name,
                "Reply with exactly this token and nothing else: DARLLM_VALIDATION_OK",
                timeout=180,
            )
            text = str(response.get("message", {}).get("content", "")).strip()
            if not text:
                raise RuntimeError("The model started but returned no usable response.")
            record = self.package_manager.get(package_id)
            record["validation_response"] = text[:200]
            record["validation_runtime"] = runtime_name
        finally:
            self._delete_runtime(runtime_name)

    def _create_runtime_model(self, package_id: str) -> str:
        record = self.package_manager.get(package_id)
        if not record.get("installed"):
            self.package_manager.install(package_id, validate_runtime=True)
            record = self.package_manager.get(package_id)
        if not record.get("runtime_validated"):
            raise RuntimeError("Model package has not passed live runtime validation.")
        gguf, digest = self._installed_gguf(package_id)
        runtime_name = self._runtime_model(package_id)
        if not self._runtime_exists(runtime_name):
            self._create_from_gguf(runtime_name, gguf, digest)
        record["runtime_model"] = runtime_name
        self.package_manager._save_registry()
        self._known_models.add(runtime_name)
        return runtime_name

    def _ensure_ready(self, package_id: str) -> str:
        runtime_name = self._create_runtime_model(package_id)
        if runtime_name not in self._known_models:
            self._known_models.add(runtime_name)
        return runtime_name

    @staticmethod
    def _package_id(model_id: str) -> str:
        if not model_id.startswith("package:"):
            raise ValueError(f"Unsupported package model ID: {model_id}")
        return model_id.split(":", 1)[1]

    def load(self, model_id: str) -> None:
        package_id = self._package_id(model_id)
        runtime_name = self._create_runtime_model(package_id)
        self.transport.load_model(runtime_name, timeout=120)
        self._running_models.add(runtime_name)

    def unload(self, model_id: str) -> None:
        runtime_name = self._runtime_model(self._package_id(model_id))
        try:
            self.transport.unload_model(runtime_name, timeout=30)
        finally:
            self._running_models.discard(runtime_name)

    def remove_runtime(self, package_id: str) -> None:
        record = self.package_manager.get(package_id)
        names: set[str] = set()
        old_name = str(record.get("runtime_model") or "").strip()
        if old_name:
            names.add(old_name)
        digest = str(record.get("model_info", {}).get("validator", {}).get("gguf_sha256") or "").strip().lower()
        if digest:
            names.add(self._safe_runtime_name(digest))
        for name in names:
            self._delete_runtime(name)
            self._known_models.discard(name)
            self._running_models.discard(name)

    def generate(self, request: AIRequest, model_id: str) -> AIResponse:
        tokens = list(self.generate_stream(request, model_id))
        runtime_name = self._runtime_model(self._package_id(model_id))
        return AIResponse("".join(tokens), model_id, "package-local", {"runtime_model": runtime_name})

    @staticmethod
    def _iter_generation_queue(output: queue.Queue[object], sentinel: object) -> Iterator[bytes]:
        while True:
            item = output.get()
            if item is sentinel:
                return
            if isinstance(item, (PromptTooLong, TurnStopped, RuntimeUnavailable)):
                raise item
            if isinstance(item, BaseException):
                raise RuntimeError("Local model generation failed.") from item
            yield bytes(item)

    def generate_stream(self, request: AIRequest, model_id: str) -> Iterator[str]:
        turn = turn_of(request.metadata)
        runtime_name = self._create_runtime_model(self._package_id(model_id))
        messages = request.turns()
        config = get_config()
        window = int(request.metadata.get("context_window") or config.model_context_window)
        payload = {
            "model": runtime_name,
            "messages": messages,
            "stream": True,
            "think": False,
            "options": {"temperature": (request.metadata.get("sampling") or {}).get("temperature", 0.15), "top_p": 0.85, "num_ctx": window,
                        "num_predict": config.output_tokens(window)},
        }
        output: queue.Queue[object] = queue.Queue(maxsize=32)
        sentinel = object()
        abandoned = threading.Event()  # Nobody reads the answer any more.

        def deliver(item: object) -> bool:
            while not abandoned.is_set():
                try:
                    output.put(item, timeout=0.2)
                    return True
                except queue.Full:
                    continue
            return False

        def worker() -> None:
            options = {} if turn is None else {"turn": turn}
            lines = iter(self.transport.generate_chat_stream(payload, timeout=300, **options))
            try:
                for raw_line in lines:
                    if not deliver(raw_line):
                        break
            except BaseException as exc:
                deliver(TurnStopped() if turn is not None and turn.stopped else exc)
            finally:
                if hasattr(lines, "close"):
                    lines.close()  # Tells the engine to stop working on the answer.
                deliver(sentinel)

        thread = threading.Thread(target=worker, name="darllm-package-runtime-generation", daemon=True)
        thread.start()
        try:
            for raw_line in self._iter_generation_queue(output, sentinel):
                line = raw_line.strip()
                if not line:
                    continue
                event = json.loads(line.decode("utf-8", errors="replace"))
                content = str(event.get("message", {}).get("content", ""))
                if content:
                    yield content
                if event.get("done"):
                    if turn is not None:
                        turn.cut = event.get("done_reason") == "length"
                    break
            if turn is not None:
                turn.check()
        finally:
            abandoned.set()
