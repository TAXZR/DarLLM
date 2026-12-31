"""Reads from llama-server's log where a model went: the graphics card, the RAM, or both.

llama.cpp decides that by itself when it loads a model, and its log is the only
place that says it. Its line "offloaded 25/25 layers to GPU" is not used: it
says the same on a computer that has no graphics card at all.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# These lines come from the engine's own library, which this level of its log includes. Prompts are not in it.
LOG_LEVEL = "4"

_DEVICE = re.compile(r": using device (\S+) \((.+)\) \([^()]*\) - \d+ MiB free")
_BUFFER = re.compile(r"load_tensors:\s+(\S+) model buffer size =\s*([\d.]+) MiB")
_SIZE = re.compile(r"print_info: file size\s*=\s*([\d.]+) (MiB|GiB)")
# The part that sees pictures takes its place before the model does, so it can be there alone.
_EYES = re.compile(r"estimated worst-case memory usage of mmproj is ([\d.]+) MiB")
_EYES_PLACE = re.compile(r"mtmd_backends: using (\S+) backend")
# A model in the RAM still lends the card its long sums, and those need room there.
_SUMS = re.compile(r"sched_reserve:\s+(\S+) compute buffer size =\s*([\d.]+) MiB")
_UNIT = {"MiB": 1024**2, "GiB": 1024**3}
# The table of the input words always stays in the RAM, where it costs no time.
# A model with no more than this share there is on the card as a whole.
_WORDS_SHARE = 0.25
_MOVED = 512 * 1024**2
_OWN_MEMORY = 600 * 1024**2


@dataclass(frozen=True, slots=True)
class Placement:
    state: str  # "card", "split" or "cpu"
    # Why it is not all on the card: "failed", "no_room" or "no_card". None when that is how the model is made.
    reason: str | None
    card: str | None
    card_bytes: int
    ram_bytes: int
    # What Windows moved from a full card to the RAM: parts of the model, or of the conversation.
    spilled_bytes: int = 0
    # What the engine keeps on the card though the model did not fit there, and whether pictures are read there.
    held_bytes: int = 0
    pictures_on_card: bool = False


def spilled(memory: tuple[int, int] | None) -> int:
    """Return how much of a program's graphics memory was moved to the RAM, from what Windows counts."""
    on_card, in_ram = memory or (0, 0)
    # Every start keeps some 100 MB there. A card inside the processor has hardly any
    # memory of its own, so the RAM is where it works, and nothing was moved.
    return in_ram if in_ram >= _MOVED and on_card >= _OWN_MEMORY else 0


@dataclass(slots=True)
class PlacementLog:
    """Collects the few lines that matter. ``gpu`` is False for a start that was told to leave the card alone."""

    gpu: bool
    _cards: dict[str, str] = field(default_factory=dict)
    _buffers: dict[str, int] = field(default_factory=dict)
    _size: int = 0
    _fits: bool = False
    _eyes: int = 0
    _eyes_place: str = ""
    _sums: dict[str, int] = field(default_factory=dict)

    def read(self, line: str) -> None:
        if found := _DEVICE.search(line):
            self._cards[found[1]] = found[2]
        elif found := _BUFFER.search(line):
            self._buffers[found[1]] = self._buffers.get(found[1], 0) + int(float(found[2]) * _UNIT["MiB"])
        elif found := _SIZE.search(line):
            self._size = int(float(found[1]) * _UNIT[found[2]])
        elif found := _EYES.search(line):
            self._eyes = int(float(found[1]) * _UNIT["MiB"])
        elif found := _EYES_PLACE.search(line):
            self._eyes_place = found[1]
        elif found := _SUMS.search(line):
            self._sums[found[1]] = int(float(found[2]) * _UNIT["MiB"])
        elif "device memory, no changes needed" in line or "on all devices, no changes needed" in line:
            self._fits = True

    def result(self) -> Placement | None:
        """None when the log did not say it, which is better than a guess."""
        if not self._size:
            return None
        used = [name for name in self._cards if self._buffers.get(name)]
        # The parts in the RAM can be there twice, once as the processor likes them, so they are not added up.
        on_card = min(self._size, sum(self._buffers[name] for name in used))
        in_ram = self._size - on_card
        card = " + ".join(dict.fromkeys(self._cards[name] for name in used or self._cards)) or None
        if on_card:
            whole = self._fits and in_ram <= self._size * _WORDS_SHARE
            return Placement("card" if whole else "split", None if self._fits else "no_room", card, on_card, in_ram)
        reason = "failed" if not self.gpu else "no_room" if self._cards else "no_card"
        if reason != "no_room":
            return Placement("cpu", reason, card, 0, in_ram)
        pictures = self._eyes_place in self._cards
        held = sum(self._sums.get(name, 0) for name in self._cards) + (self._eyes if pictures else 0)
        return Placement("cpu", reason, card, 0, in_ram, held_bytes=held, pictures_on_card=pictures)
