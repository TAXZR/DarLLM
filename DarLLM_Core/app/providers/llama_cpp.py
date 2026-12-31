"""The built-in engine: GGUF models through llama.cpp, with no other program needed."""
from __future__ import annotations

import base64
import json
import logging
import urllib.error
import urllib.request
from collections.abc import Iterator
from http.client import HTTPException
from pathlib import Path
from typing import Any, Protocol

from app.core.config import get_config
from app.core.errors import ModelBusy, RuntimeUnavailable, VisionUnavailable
from app.core.file_types import IMAGE_EXTENSIONS
from app.core.model_system.gguf_library import LocalModel, ModelFolder, OllamaStore, PackageStore
from app.core.model_system.runtime import ModelRuntime
from app.core.models import AIRequest, AIResponse, ModelInfo
from app.core.token_budget import PromptTooLong
from app.core.turn import Turn, TurnStopped, open_url, turn_of
from app.reader.pictures import for_model
from app.providers.llama_server import LlamaServer, Loaded

logger = logging.getLogger(__name__)


class EngineBroke(RuntimeError):
    """The server went away in the middle of its work."""


class ModelSource(Protocol):
    source: str

    def models(self) -> list[LocalModel]: ...


class LlamaCppProvider(ModelRuntime):
    """Answers with the models of the given places, all through one server."""

    runtime_id = "llama-cpp"
    supported_formats = frozenset({"gguf"})

    def __init__(self, server: LlamaServer, sources: list[ModelSource]) -> None:
        self.server = server
        self.sources = sources
        self._models: dict[str, LocalModel] = {}

    def health(self) -> bool:
        return self.server.installed

    def can_handle(self, model: ModelInfo) -> bool:
        return model.provider == self.runtime_id

    def _find(self) -> dict[str, LocalModel]:
        found: dict[str, LocalModel] = {}
        for source in self.sources:
            for model in source.models():
                found.setdefault(model.id, model)
        self._models = found
        return found

    def local_model(self, model_id: str) -> LocalModel:
        """Return the files of a model and what they say about it."""
        return self._model(model_id)

    def _model(self, model_id: str) -> LocalModel:
        model = self._models.get(model_id)
        if model is None or not model.path.is_file():
            model = self._find().get(model_id)
        if model is None:
            raise RuntimeError(f"The model '{model_id}' is not on this computer any more.")
        return model

    def list_models(self) -> list[ModelInfo]:
        if not self.server.installed:
            raise RuntimeUnavailable("The built-in engine is not installed.")
        return [self._info(model) for model in self._find().values()]

    def _info(self, model: LocalModel) -> ModelInfo:
        size = round(model.size / 1024**3, 2)
        metadata: dict[str, Any] = {
            "local": True,
            "runtime": self.runtime_id,
            "family": model.architecture,
            "parameter_size": str(model.info.get("general.size_label") or ""),
            "parameters": model.parameters,
            "maker": str(model.info.get("general.organization") or "")[:100],
            "installed_size_gb": size,
            "model_format": "gguf",
            # Preferred when nobody chose a model yet: it needs no other program.
            "main_ai_priority": 50,
        }
        if model.context_length:
            metadata["context_window"] = model.context_length
        if model.same_as:
            metadata["same_as"] = model.same_as
        return ModelInfo(
            id=model.id,
            name=model.name,
            provider=self.runtime_id,
            kind="local",
            status=self.status(model.id),
            capabilities=model.capabilities,
            ram_gb=size,
            metadata=metadata,
            runtime=self.runtime_id,
            source=model.source,
            location=str(model.path),
        )

    def status(self, model_id: str) -> str:
        model = self._models.get(model_id)
        if model is None:
            return "unloaded"
        loaded = self.server.loaded()
        return "running" if loaded and loaded.model == model.path else "idle"

    @staticmethod
    def _load_plan(model: LocalModel) -> Loaded:
        window = get_config().model_context_window
        return Loaded(model.path, min(window, model.context_length or window), model.projector)

    def load(self, model_id: str) -> None:
        with self.server.use(self._load_plan(self._model(model_id))):
            pass

    def unload(self, model_id: str) -> None:
        self.server.unload(self._model(model_id).path)

    def remove_model(self, model_id: str) -> None:
        """Delete a model file from the models folder."""
        model = self._model(model_id)
        if model.source != ModelFolder.source:
            raise RuntimeError("This model belongs to another program. Remove it there.")
        self.server.unload(model.path)
        loaded = self.server.loaded()
        if loaded and loaded.model == model.path:
            raise ModelBusy("This model is answering now. Try again when it is done.")
        for source in self.sources:
            if isinstance(source, ModelFolder):
                source.remove(model)
        self._models.pop(model_id, None)

    def generate(self, request: AIRequest, model_id: str) -> AIResponse:
        hidden: list[str] = []
        text = "".join(self.generate_stream(request, model_id, hidden))
        return AIResponse(text, model_id, self.runtime_id, {"model": model_id, "hidden_thinking": "".join(hidden)})

    def generate_stream(
        self,
        request: AIRequest,
        model_id: str,
        hidden: list[str] | None = None,
    ) -> Iterator[str]:
        """Yield the answer. Private reasoning goes to ``hidden``, never to the caller."""
        turn = turn_of(request.metadata)
        model = self._model(model_id)
        plan = self._load_plan(model)
        images = [path for path in map(Path, request.attachments) if path.suffix.lower() in IMAGE_EXTENSIONS]
        if images and not model.projector:
            raise VisionUnavailable(f"{model.name} cannot see images.")
        payload = {
            "messages": _messages(request, images, turn),
            "stream": True,
            "temperature": 0.2 if images else 0.15,
            "top_p": 0.85,
            "max_tokens": get_config().output_tokens(plan.context),
            **(request.metadata.get("sampling") or {}),
        }
        with self.server.use(plan, turn) as (url, key):
            try:
                yield from _stream(url, key, payload, turn, hidden)
            except EngineBroke:
                self.server.discard(url)
                raise


def _messages(request: AIRequest, images: list[Path], turn: Turn | None = None) -> list[dict[str, Any]]:
    history = [
        (str(item.get("role", "user")), str(item["content"]))
        for item in request.metadata.get("chat_messages") or []
        if isinstance(item, dict) and item.get("content")
    ] or [("user", request.message)]
    # The templates of many models refuse a chat that does not start with a
    # question, or where one side speaks twice in a row.
    if history[0][0] == "assistant":
        history.insert(0, ("user", "…"))
    messages: list[dict[str, Any]] = []
    for role, content in history:
        if messages and messages[-1]["role"] == role:
            messages[-1]["content"] += "\n\n" + content
        else:
            messages.append({"role": role, "content": content})
    if images:
        text = messages[-1]["content"]
        messages[-1]["content"] = [
            *({"type": "image_url", "image_url": {"url": _picture(path, turn)}} for path in images),
            {"type": "text", "text": text},
        ]
    system = str(request.metadata.get("system_context") or "").strip()
    if system:
        messages.insert(0, {"role": "system", "content": system})
    return messages


def _picture(path: Path, turn: Turn | None = None) -> str:
    kind, raw = for_model(path, turn)
    return f"data:image/{kind};base64,{base64.b64encode(raw).decode('ascii')}"


def _failure(error: Any) -> RuntimeError:
    details = error if isinstance(error, dict) else {"message": str(error)}
    message = f"The built-in engine refused the request: {str(details.get('message'))[:500]}"
    return PromptTooLong(message) if details.get("type") == "exceed_context_size_error" else RuntimeError(message)


def _stream(
    url: str,
    key: str,
    payload: dict[str, Any],
    turn: Turn | None,
    hidden: list[str] | None,
) -> Iterator[str]:
    request = urllib.request.Request(
        f"{url}/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
        method="POST",
    )
    turn = turn or Turn()
    finished = False
    try:
        with open_url(request, get_config().runtime_stream_timeout, turn) as response:
            for raw in response:
                name, _, value = raw.decode("utf-8").strip().partition(":")
                if name not in {"data", "error"}:
                    continue  # An empty line, or a sign that the server is still busy.
                if value.strip() == "[DONE]":
                    finished = True
                    break
                event = json.loads(value)
                if name == "error" or event.get("error"):
                    raise _failure(event.get("error", event))
                for choice in event.get("choices") or []:
                    delta = choice.get("delta") or {}
                    if hidden is not None and delta.get("reasoning_content"):
                        hidden.append(str(delta["reasoning_content"]))
                    if delta.get("content"):
                        yield str(delta["content"])
                    if choice.get("finish_reason"):
                        turn.cut = choice["finish_reason"] == "length"
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            error = json.loads(body)["error"]
        except (ValueError, KeyError, TypeError):
            error = body
        raise _failure(error) from exc
    except (OSError, HTTPException) as exc:
        if turn.stopped:
            raise TurnStopped() from exc
        if isinstance(exc, TimeoutError):  # Busy with another answer, perhaps. Not a reason to end that one.
            raise RuntimeError("The built-in engine took too long to answer.") from exc
        raise EngineBroke(f"The built-in engine stopped while answering: {exc}") from exc
    turn.check()
    if not finished:
        raise EngineBroke("The built-in engine stopped while answering.")


class LlamaCppPackages(LlamaCppProvider):
    """Models that were imported into DarLLM, answered by the same server."""

    runtime_id = "gguf"

    def __init__(self, server: LlamaServer, packages: PackageStore) -> None:
        super().__init__(server, [packages])
        self.store = packages

    def can_handle(self, model: ModelInfo) -> bool:
        return model.id.startswith("package:") and "gguf" in {
            str(item).lower() for item in model.metadata.get("model_formats") or [model.metadata.get("model_format")]
        }

    def _info(self, model: LocalModel) -> ModelInfo:
        info = super()._info(model)
        package = self.store.packages.model_info(model.id.removeprefix("package:"))
        info.provider = "package-local"
        info.metadata = {**package.metadata, **info.metadata}
        return info

    def validate_package(self, package_id: str) -> None:
        """Load a new package and make it say something, so a broken model is refused at once."""
        model = self.store.model(package_id)
        payload = {
            "messages": [{"role": "user", "content": "Say hello."}],
            "stream": True,
            "temperature": 0,
            "max_tokens": 8,
        }
        if model.capabilities == ["embedding"]:
            raise RuntimeError("This model only makes embeddings, so it cannot answer.")
        with self.server.use(self._load_plan(model)) as (url, key):
            hidden: list[str] = []
            text = "".join(_stream(url, key, payload, None, hidden))
        if not (text + "".join(hidden)).strip():
            raise RuntimeError("The model started but returned no usable response.")

    def remove_runtime(self, package_id: str) -> None:
        """Let go of the file, so that the package can be deleted."""
        model = self._models.get(f"package:{package_id}")
        if model:
            self.server.unload(model.path)


def built_in_sources(models_dir: Path) -> list[ModelSource]:
    return [ModelFolder(models_dir), OllamaStore()]
