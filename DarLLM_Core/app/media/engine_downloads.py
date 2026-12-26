"""Brings an engine from the internet and unpacks it."""
from __future__ import annotations

from pathlib import Path

from app.core.model_system.downloads import ModelDownloads, remove_if_empty
from app.media import engines
from app.media.catalog import Engine


class EngineDownloads(ModelDownloads):
    engines_dir: Path

    def _archives(self, engine: Engine) -> list[Path]:
        """Where the parts of the engine are until they are unpacked."""
        return [self.engines_dir / "downloads" / f"{part.file.sha256}.part" for part in engine.parts]

    def _begun(self, engine: Engine) -> int:
        return sum(path.stat().st_size for path in self._archives(engine) if path.is_file())

    def _bring_engine(self, engine: Engine) -> None:
        archives = self._archives(engine)
        for part, path in zip(engine.parts, archives, strict=True):
            path.parent.mkdir(parents=True, exist_ok=True)
            self._fetch(part.file, path)
        engines.install(self.engines_dir, engine, archives)
        for path in archives:
            path.unlink()
        remove_if_empty(archives[0].parent)
