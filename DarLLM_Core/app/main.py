from __future__ import annotations

import argparse
import os
import secrets
from pathlib import Path

from app.core.config import get_config
from app.core.logging_config import configure_logging
from app.core_service.server import run_server


def main() -> int:
    config = get_config()
    parser = argparse.ArgumentParser(description="DarLLM Core service")
    parser.add_argument("--host", default=config.host)
    parser.add_argument("--port", type=int, default=config.port)
    parser.add_argument("--ready-file", type=Path)
    parser.add_argument("--data-dir", type=Path, default=config.data_dir())
    args = parser.parse_args()
    configured_data_dir = args.data_dir or config.data_dir()
    if configured_data_dir is None:
        configured_data_dir = Path(os.environ.get("APPDATA", Path.home())) / "DarLLM" / "data"
    data_dir = Path(configured_data_dir).expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    log_root = data_dir
    configure_logging(log_root)
    token = os.environ.get("DARLLM_CORE_TOKEN", "")
    if len(token) < 32:
        token = secrets.token_urlsafe(48)
        os.environ["DARLLM_CORE_TOKEN"] = token
    run_server(Path(__file__).resolve().parent.parent, args.host, args.port, token, args.ready_file, data_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
