from __future__ import annotations

from pathlib import Path
from typing import Any

from app.core.managed_files import ManagedFiles


class FileManager(ManagedFiles):
    """Safe local file workspace used by DarLLM."""

    KEY = "files"
    LABEL = "File"

    def __init__(self, base_dir: Path) -> None:
        folder = Path("data") / "workspace"
        super().__init__(base_dir, folder, folder / "uploads")

    def ingest(self, path: str | Path) -> dict[str, Any]:
        source = Path(path).expanduser().resolve()
        if self.workspace.resolve() not in source.parents:
            raise PermissionError("File ingestion is restricted to DarLLM's managed workspace.")

        if not source.exists():
            raise FileNotFoundError(f"File does not exist: {source}")
        if not source.is_file():
            raise ValueError(f"Not a file: {source}")

        return self._add(source, lambda copy, digest: {
            "id": digest,
            "name": copy.name,
            "source": str(source),
            "path": str(copy),
            "extension": copy.suffix.lower(),
            "size_bytes": copy.stat().st_size,
            "sha256": digest,
        })

    def list_files(self) -> list[dict[str, Any]]:
        return self._records()
