from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

from pathlib import Path
from typing import Any

from app.core.models import AIRequest, AIResponse, ModelInfo
from app.core.model_system.package_manager import ModelPackageManager
from app.core.model_system.runtime import ModelRuntime


class OnnxRuntime(ModelRuntime):
    runtime_id = "onnx"
    supported_formats = frozenset({"onnx"})

    def __init__(self, package_manager: ModelPackageManager) -> None:
        self.package_manager = package_manager
        self._sessions: dict[str, Any] = {}

    @staticmethod
    def _import_ort() -> Any:
        try:
            import onnxruntime as ort
        except ImportError as exc:
            raise RuntimeError("onnxruntime is not installed") from exc
        return ort

    @staticmethod
    def _package_id(model_id: str) -> str:
        if not model_id.startswith("package:"):
            raise ValueError(f"Unsupported ONNX model ID: {model_id}")
        return model_id.split(":", 1)[1]

    def _onnx_path(self, package_id: str) -> Path:
        record = self.package_manager.get(package_id)
        if not record.get("installed"):
            raise RuntimeError("The model package is not installed.")
        root = Path(str(record["install_dir"])).resolve()
        candidates = list(root.glob("*.onnx"))
        if len(candidates) != 1:
            raise RuntimeError("Installed ONNX package must contain exactly one ONNX file.")
        return candidates[0]

    def can_handle(self, model: ModelInfo) -> bool:
        formats = {str(x).strip().lower() for x in model.metadata.get("model_formats", [])}
        formats.add(str(model.metadata.get("model_format", "")).strip().lower())
        return "onnx" in formats

    def list_models(self) -> list[ModelInfo]:
        result: list[ModelInfo] = []
        for record in self.package_manager.all():
            if not record.get("installed"):
                continue
            try:
                model = self.package_manager.model_info(record["id"])
            except Exception:
                logger.exception("Package %s could not be listed.", record.get("id"))
                continue
            if not self.can_handle(model):
                continue
            model.provider = self.runtime_id
            model.runtime = self.runtime_id
            model.status = "running" if model.id in self._sessions else "idle"
            result.append(model)
        return result

    def health(self) -> bool:
        try:
            self._import_ort()
            return True
        except RuntimeError:
            return False

    def status(self, model_id: str) -> str:
        return "running" if model_id in self._sessions else "unloaded"

    def load(self, model_id: str) -> None:
        if model_id in self._sessions:
            return
        ort = self._import_ort()
        session = ort.InferenceSession(str(self._onnx_path(self._package_id(model_id))))
        self._sessions[model_id] = session

    def unload(self, model_id: str) -> None:
        self._sessions.pop(model_id, None)

    def generate(self, request: AIRequest, model_id: str) -> AIResponse:
        raise RuntimeError("ONNX session loading works, but a model-specific inference adapter is required for text generation.")
