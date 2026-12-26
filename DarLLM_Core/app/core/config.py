from __future__ import annotations

import math
import os
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class CoreConfig:
    host: str = "127.0.0.1"
    port: int = 0
    local_runtime_url: str = "http://127.0.0.1:11434"
    context_max_chars: int = 32_000
    context_max_messages: int = 12
    context_max_message_chars: int = 8_000
    attachment_max_chars: int = 5_000_000  # Of one file; a search picks what the model sees.
    tool_result_max_tokens: int = 6_000
    max_agent_steps: int = 12
    max_agent_attempts: int = 2
    agent_step_timeout: float = 60.0
    runtime_request_timeout: float = 8.0
    runtime_stream_timeout: float = 300.0
    model_context_window: int = 32768
    model_max_output_tokens: int = 2048
    load_timeout: float = 120.0
    unload_timeout: float = 30.0
    delete_timeout: float = 60.0
    model_validation_timeout: float = 180.0
    blob_timeout: float = 900.0
    log_max_bytes: int = 10_000_000
    log_backup_count: int = 3
    max_sessions: int = 16
    engine_idle_seconds: float = 600.0
    engine_start_timeout: float = 600.0
    engine_cache_mb: int = 1024
    catalog_url: str = ""  # Empty means the list of models that comes with DarLLM.

    # The app registered on GitHub, whose sign-in the GitHub plugin uses. Both are public, not secrets.
    # Empty means no sign-in: only public repositories.
    github_client_id: str = "Iv23li8HjxW3VKe0zl0L"
    github_app_slug: str = "darllm-by-taxzr"

    @classmethod
    def from_env(cls) -> "CoreConfig":
        def integer(
            name: str,
            default: int,
            minimum: int = 0,
            maximum: int = 2_000_000_000,
        ) -> int:
            try:
                value = int(os.environ.get(name, str(default)))
            except ValueError as exc:
                raise ValueError(f"{name} must be an integer.") from exc
            if not minimum <= value <= maximum:
                raise ValueError(f"{name} must be between {minimum} and {maximum}.")
            return value

        def number(name: str, default: float, minimum: float = 0.1) -> float:
            try:
                value = float(os.environ.get(name, str(default)))
            except ValueError as exc:
                raise ValueError(f"{name} must be numeric.") from exc
            if not math.isfinite(value) or not minimum <= value <= 3600:
                raise ValueError(f"{name} must be finite and between {minimum} and 3600 seconds.")
            return value

        defaults = cls()
        return cls(
            host=os.environ.get("DARLLM_CORE_HOST", defaults.host),
            port=integer("DARLLM_CORE_PORT", defaults.port, 0, 65535),
            local_runtime_url=os.environ.get("DARLLM_LOCAL_RUNTIME_URL", defaults.local_runtime_url),
            context_max_chars=integer("DARLLM_CONTEXT_MAX_CHARS", defaults.context_max_chars, 1024, 1_000_000),
            context_max_messages=integer("DARLLM_CONTEXT_MAX_MESSAGES", defaults.context_max_messages, 2, 200),
            context_max_message_chars=integer("DARLLM_CONTEXT_MAX_MESSAGE_CHARS", defaults.context_max_message_chars, 256, 250_000),
            attachment_max_chars=integer("DARLLM_ATTACHMENT_MAX_CHARS", defaults.attachment_max_chars, 1_000, 20_000_000),
            tool_result_max_tokens=integer("DARLLM_TOOL_RESULT_MAX_TOKENS", defaults.tool_result_max_tokens, 200, 100_000),
            max_agent_steps=integer("DARLLM_AGENT_MAX_STEPS", defaults.max_agent_steps, 1, 100),
            max_agent_attempts=integer("DARLLM_AGENT_MAX_ATTEMPTS", defaults.max_agent_attempts, 1, 20),
            agent_step_timeout=number("DARLLM_AGENT_STEP_TIMEOUT", defaults.agent_step_timeout),
            runtime_request_timeout=number("DARLLM_RUNTIME_REQUEST_TIMEOUT", defaults.runtime_request_timeout),
            runtime_stream_timeout=number("DARLLM_RUNTIME_STREAM_TIMEOUT", defaults.runtime_stream_timeout),
            model_context_window=integer("DARLLM_MODEL_CONTEXT_WINDOW", defaults.model_context_window, 1024, 1_000_000),
            model_max_output_tokens=integer("DARLLM_MODEL_MAX_OUTPUT_TOKENS", defaults.model_max_output_tokens, 1, 32768),
            load_timeout=number("DARLLM_LOAD_TIMEOUT", defaults.load_timeout),
            unload_timeout=number("DARLLM_UNLOAD_TIMEOUT", defaults.unload_timeout),
            delete_timeout=number("DARLLM_DELETE_TIMEOUT", defaults.delete_timeout),
            model_validation_timeout=number("DARLLM_MODEL_VALIDATION_TIMEOUT", defaults.model_validation_timeout),
            blob_timeout=number("DARLLM_BLOB_TIMEOUT", defaults.blob_timeout),
            log_max_bytes=integer("DARLLM_LOG_MAX_BYTES", defaults.log_max_bytes, 64_000, 100_000_000),
            log_backup_count=integer("DARLLM_LOG_BACKUP_COUNT", defaults.log_backup_count, 0, 20),
            max_sessions=integer("DARLLM_MAX_SESSIONS", defaults.max_sessions, 1, 256),
            engine_idle_seconds=number("DARLLM_ENGINE_IDLE_SECONDS", defaults.engine_idle_seconds, 1.0),
            engine_start_timeout=number("DARLLM_ENGINE_START_TIMEOUT", defaults.engine_start_timeout, 1.0),
            engine_cache_mb=integer("DARLLM_ENGINE_CACHE_MB", defaults.engine_cache_mb, 0, 1_000_000),
            github_client_id=os.environ.get("DARLLM_GITHUB_CLIENT_ID", defaults.github_client_id).strip(),
            github_app_slug=os.environ.get("DARLLM_GITHUB_APP_SLUG", defaults.github_app_slug).strip(),
            catalog_url=os.environ.get("DARLLM_CATALOG_URL", defaults.catalog_url).strip(),
        )

    # Models differ in how much they can hold, so each limit below is for one window.
    def output_tokens(self, window: int | None = None) -> int:
        return min(self.model_max_output_tokens, (window or self.model_context_window) // 4)

    def tool_result_tokens(self, window: int | None = None) -> int:
        return min(self.tool_result_max_tokens, (window or self.model_context_window) // 5)

    def prompt_tokens(self, window: int | None = None) -> int:
        """Room for a prompt beside an answer and one tool result."""
        window = window or self.model_context_window
        return max(window // 3, window - self.output_tokens(window) - self.tool_result_tokens(window))

    def data_dir(self) -> Path | None:
        raw = os.environ.get("DARLLM_DATA_DIR", "").strip()
        return Path(raw).expanduser() if raw else None

    def models_dir(self, core_root: Path) -> Path:
        """Where the user keeps GGUF files: Models/gguf beside Core unless configured."""
        raw = os.environ.get("DARLLM_MODELS_DIR", "").strip()
        return Path(raw).expanduser() if raw else core_root.parent / "Models" / "gguf"

    def _engines(self, core_root: Path) -> Path:
        raw = os.environ.get("DARLLM_ENGINES_DIR", "").strip()
        return Path(raw).expanduser() if raw else core_root.parent / "Engines"

    def downloaded_engines(self, core_root: Path) -> Path:
        """Where engines go that come later, with a model. An update of an installed DarLLM leaves them alone."""
        raw = os.environ.get("DARLLM_DOWNLOADED_ENGINES_DIR", "").strip()
        return Path(raw).expanduser() if raw else core_root.parent / "Engines"

    def media_dir(self, core_root: Path) -> Path:
        """Where models for pictures, recordings and speech go: Models/media, beside those for chat."""
        return self.models_dir(core_root).with_name("media")

    def tesseract(self, core_root: Path) -> Path:
        """The language files of the scan reader. scripts/get_tesseract.py puts them there."""
        return self._engines(core_root) / "tesseract"

    def llama_server(self, core_root: Path) -> Path:
        """The program of the built-in engine. scripts/get_llama_cpp.py puts it there."""
        return self._engines(core_root) / "llama.cpp" / ("llama-server.exe" if sys.platform == "win32" else "llama-server")


def get_config() -> CoreConfig:
    return CoreConfig.from_env()
