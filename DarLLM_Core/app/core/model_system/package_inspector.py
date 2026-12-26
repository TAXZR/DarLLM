from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import json
import zipfile
import re
from pathlib import Path
from typing import Any


def is_embedding_name(name: str) -> bool:
    """Return whether a name says that the model only makes embeddings."""
    return re.search(r"embed|(?:^|[/_-])(?:bge|gte|e5|minilm)(?:[-_:.]|$)", name.lower()) is not None


MAX_CONFIG_BYTES = 2 * 1024 * 1024


class ModelPackageInspector:
    """Inspects model archives without extracting them."""

    MODEL_EXTENSIONS = {
        ".gguf": "gguf",
        ".safetensors": "safetensors",
        ".bin": "pytorch/bin",
        ".pt": "pytorch",
        ".pth": "pytorch",
        ".onnx": "onnx",
    }

    CONFIG_NAMES = {
        "config.json",
        "generation_config.json",
        "tokenizer_config.json",
        "tokenizer.json",
    }

    def inspect(self, path: str | Path) -> dict[str, Any]:
        archive = Path(path).expanduser().resolve()

        if not archive.exists():
            raise FileNotFoundError(f"Package not found: {archive}")

        if not archive.is_file():
            raise ValueError(f"Not a file: {archive}")

        if archive.suffix.lower() != ".zip":
            raise ValueError("Only .zip model packages are supported by this inspector.")

        with zipfile.ZipFile(archive, "r") as zf:
            members = [
                name for name in zf.namelist()
                if not name.endswith("/")
            ]

            result = self._analyze_members(members)

            # Read small JSON files directly from the archive when available.
            config = self._read_json_candidate(zf, members, "config.json")
            result["config"] = config

        result["archive"] = str(archive)
        result["archive_name"] = archive.name
        result["archive_size_bytes"] = archive.stat().st_size
        result["valid_zip"] = True

        return result

    def _analyze_members(self, members: list[str]) -> dict[str, Any]:
        formats: set[str] = set()
        model_files: list[str] = []
        config_files: list[str] = []

        for member in members:
            path = Path(member)
            suffix = path.suffix.lower()

            if suffix in self.MODEL_EXTENSIONS:
                fmt = self.MODEL_EXTENSIONS[suffix]
                formats.add(fmt)
                model_files.append(member)

            if path.name.lower() in self.CONFIG_NAMES:
                config_files.append(member)

        # Strong signal for a single-file GGUF package.
        if len([x for x in model_files if x.lower().endswith(".gguf")]) == 1:
            package_kind = "single-file-gguf"

        elif any(x.lower().endswith(".safetensors") for x in model_files):
            package_kind = "safetensors"

        elif model_files:
            package_kind = "multi-file-model"

        else:
            package_kind = "unknown"

        capabilities = self._infer_capabilities(members)

        return {
            "member_count": len(members),
            "formats": sorted(formats),
            "model_files": sorted(model_files),
            "config_files": sorted(config_files),
            "package_kind": package_kind,
            "capabilities": sorted(capabilities),
        }

    @staticmethod
    def _infer_capabilities(members: list[str]) -> set[str]:
        names = " ".join(members).lower()
        capabilities = {"embedding"} if any(is_embedding_name(Path(name).name) for name in members) else {"chat"}

        vision_markers = (
            "vision",
            "image",
            "vision_config",
            "mm_projector",
            "mmproj",
            "qwen3-vl",
            "qwen2.5-vl",
            "llava",
        )

        if any(marker in names for marker in vision_markers):
            capabilities.add("vision")

        return capabilities

    @staticmethod
    def _read_json_candidate(
        zf: zipfile.ZipFile,
        members: list[str],
        filename: str,
    ) -> dict[str, Any]:
        candidates = [
            item for item in members
            if Path(item).name.lower() == filename.lower()
        ]

        for candidate in candidates:
            try:
                # Keep inspection cheap and safe. We only parse reasonably
                # small configuration files, and never unpack more to find out.
                with zf.open(candidate) as stream:
                    raw = stream.read(MAX_CONFIG_BYTES + 1)
                if len(raw) > MAX_CONFIG_BYTES:
                    continue

                value = json.loads(raw.decode("utf-8"))

                if isinstance(value, dict):
                    return value

            except Exception:
                logger.exception("%s in the package could not be read.", candidate)
                continue

        return {}
