from __future__ import annotations

from pathlib import Path
from typing import Any

from app.core.file_types import IMAGE_EXTENSIONS
from app.core.managed_files import ManagedFiles
from app.reader.box import stopped
from app.reader.client import ask


class ImageManager(ManagedFiles):
    """Safe local image workspace and metadata manager."""

    KEY = "images"
    LABEL = "Image"
    SUPPORTED = IMAGE_EXTENSIONS

    def __init__(self, base_dir: Path) -> None:
        folder = Path("data") / "workspace" / "images"
        super().__init__(base_dir, folder, folder)

    def inspect(self, path: str | Path) -> dict[str, Any]:
        source = Path(path).expanduser().resolve()
        managed_root = (self.base_dir / 'data' / 'workspace').resolve()
        try:
            source.relative_to(managed_root)
        except ValueError as exc:
            raise PermissionError("Image access is restricted to DarLLM's managed workspace.") from exc
        if not source.exists() or not source.is_file():
            raise FileNotFoundError(f'Image does not exist: {source}')
        if source.suffix.lower() not in self.SUPPORTED:
            raise ValueError(f'Unsupported image format: {source.suffix}')
        found = ask("about_picture", [source])
        try:
            # A file could have taken the reader over, so only what is expected comes in.
            known = {
                "format": str(found["format"])[:20], "width": int(found["width"]), "height": int(found["height"]),
                "mode": str(found["mode"])[:20], "frames": int(found["frames"]), "animated": bool(found["animated"]),
            }
        except (KeyError, TypeError, ValueError) as exc:
            raise stopped("reader_crashed") from exc
        return {**known, "path": str(source), "name": source.name, "size_bytes": source.stat().st_size}

    def ingest(self, path: str | Path) -> dict[str, Any]:
        info = self.inspect(path)
        return self._add(Path(path).expanduser().resolve(), lambda copy, digest: {**info, "id": digest, "path": str(copy), "sha256": digest})

    def list_images(self) -> list[dict[str, Any]]:
        return self._records()
