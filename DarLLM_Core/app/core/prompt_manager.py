from __future__ import annotations

import hashlib
from pathlib import Path

# The SHA-256 of every base prompt that came with an earlier version, with \n between the
# lines. Add the old one here whenever app/resources/base_prompt.md changes.
_FORMER = frozenset({
    "7032cf3f48997c6d3fffc2e3b069e68e8e3693f4066d5fe7cd11a11d0be18337",
    "0826862d6bfa861f4a1621674213775439f675c2ad2ab47b13ad37bcfee0550f",
    "37e0885474fd3c851edf0ceea0931fc235cc9bb0632b5ab8a18aa002f50fc68b",
    "f84e1e8929d42993fe7209ca737014ca9531899d23cdfbeb0abcfb5f41ee8f17",
    "ffb6692634b49768ec7289c6d300970099bba85c7be686b947b5d221e53d481d",
})


def is_former_prompt(path: Path) -> bool:
    """Whether this is the prompt of an earlier version, which nobody changed."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest() in _FORMER


class PromptManager:
    """Loads the shared DarLLM base prompt used by every model role."""

    DEFAULT_RELATIVE_PATH = Path("data") / "prompts" / "base_prompt.md"

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir).resolve()
        self.path = self.base_dir / self.DEFAULT_RELATIVE_PATH
        self._cached: str | None = None

    def load(self) -> str:
        if self._cached is None:
            if not self.path.exists():
                raise FileNotFoundError(
                    f"Base prompt was not found: {self.path}"
                )
            self._cached = self.path.read_text(encoding="utf-8").strip()
        return self._cached

    def reload(self) -> str:
        self._cached = None
        return self.load()

    def compose(self, role_context: str = "") -> str:
        base = self.load()
        role = str(role_context or "").strip()
        if not role:
            return base
        return f"{base}\n\n# Current model role\n\n{role}"
