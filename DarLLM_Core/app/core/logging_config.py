from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import Lock

from app.core.config import get_config

_CONFIG_LOCK = Lock()
_CONFIGURED_PATH = None


class _SafeRotatingFileHandler(RotatingFileHandler):
    """File handler that degrades to stderr when the data directory is unavailable."""

    def handleError(self, record) -> None:
        try:
            sys.stderr.write("DarLLM logging handler failure\n")
        except Exception:
            pass


def configure_logging(data_dir: Path) -> Path:
    """Configure one bounded application log for the Core process."""
    global _CONFIGURED_PATH
    data_root = Path(data_dir).resolve()
    log_dir = data_root / "logs"
    with _CONFIG_LOCK:
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            log_path = log_dir / "darllm.log"
        except OSError:
            log_path = None
        if _CONFIGURED_PATH == log_path:
            return log_path or data_root
        root = logging.getLogger()
        root.setLevel(logging.INFO)
        config = get_config()
        for existing in list(root.handlers):
            if isinstance(existing, RotatingFileHandler) and existing.baseFilename.endswith("darllm.log"):
                root.removeHandler(existing)
                existing.close()
        if log_path is None:
            root.addHandler(logging.StreamHandler())
            _CONFIGURED_PATH = None
            return data_root
        handler = _SafeRotatingFileHandler(
            log_path,
            maxBytes=config.log_max_bytes,
            backupCount=config.log_backup_count,
            encoding="utf-8",
        )
        handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s: %(message)s"
        ))
        root.addHandler(handler)
        _CONFIGURED_PATH = log_path
    return log_path
