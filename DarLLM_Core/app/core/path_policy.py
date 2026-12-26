from __future__ import annotations
import os
from pathlib import Path
class PathPolicy:
    """Central policy for paths an LLM-driven capability may access."""
    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir).resolve()
        self.workspace = (self.base_dir / "data" / "workspace").resolve()
    @staticmethod
    def _inside(path: Path, root: Path) -> bool:
        return path.is_relative_to(root)
    def _resolve(self, value: str | Path) -> Path:
        """Resolve a path without letting the check itself reach another computer.

        On Windows, resolving ``\\\\server\\share`` connects to that server and may
        offer it the user's sign-in, so such a path is refused before it is touched.
        """
        raw = str(value).replace("\\", "/")
        if raw.startswith("//") or "??" in raw.split("/"):
            # The data folder itself may be on a network share the user chose.
            if not self._inside(Path(os.path.abspath(value)), self.workspace):
                raise PermissionError("Network and device paths are not allowed.")
        # A name alone means a file in the workspace, not in the folder Core runs from.
        return (self.workspace / Path(value).expanduser()).resolve()
    def resolve_managed(self, value: str | Path, *, allow_file: bool = True) -> Path:
        candidate = self._resolve(value)
        if not self._inside(candidate, self.workspace):
            raise PermissionError("File access is restricted to DarLLM's managed workspace.")
        if allow_file and candidate.exists() and not candidate.is_file():
            raise ValueError(f"Not a file: {candidate}")
        return candidate
    def resolve_search_root(self, value: str | Path | None) -> Path:
        candidate = self.workspace if not str(value or "").strip() else self._resolve(value)
        if not self._inside(candidate, self.workspace):
            raise PermissionError("Search is restricted to DarLLM's managed workspace.")
        if not candidate.exists():
            raise FileNotFoundError(f"Search root does not exist: {candidate}")
        return candidate
