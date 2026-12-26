"""Read whole files once, keep their text, and pick from it what a question needs."""
from __future__ import annotations

import hashlib
import logging
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from app.core.archive_text import ARCHIVES
from app.core.attachment_text import read_text
from app.core.config import get_config
from app.core.file_types import RECORDINGS
from app.core.ocr import Ocr
from app.core.passages import LongText, Query, choose, terms
from app.core.pdf_engine import PDFEngine
from app.core.store_recovery import atomic_write_text
from app.core.turn import Turn
from app.media.listen import Listener

logger = logging.getLogger(__name__)

VERSION = 1  # Raise it when files are read better than before, so kept texts are read again.
MAX_KEPT_BYTES = 200_000_000
MAX_INDEXES = 4


def _owner(path: Path) -> str:
    """Return the part of a kept text's name that belongs to one file, whatever is in it."""
    return hashlib.sha256(str(path.resolve()).encode("utf-8", "surrogatepass")).hexdigest()[:16]


class FileReader:
    """Reading a long PDF or a scan takes a while, and every question about it needs the text."""

    def __init__(self, data_dir: Path, pdf_engine: PDFEngine, ocr: Ocr, listener: Listener | None = None) -> None:
        self.folder = Path(data_dir) / "data" / "file_text"
        self.pdf_engine = pdf_engine
        self.ocr = ocr
        self.listener = listener
        self._indexes: OrderedDict[str, LongText] = OrderedDict()
        for old in self.folder.glob("*.txt"):
            if "-" not in old.name:  # From before 0.4.6. Such a name does not say whose text it is.
                old.unlink(missing_ok=True)

    def read(self, path: Path, turn: Turn) -> str:
        limit = get_config().attachment_max_chars
        kept = self._kept(path, limit)
        try:
            text = kept.read_text(encoding="utf-8")
            kept.touch()  # The least used texts are removed first.
            return text
        except FileNotFoundError:
            pass
        except (OSError, UnicodeDecodeError):
            logger.warning("The kept text of a file could not be read.", exc_info=True)
        text = read_text(
            path, self.pdf_engine, limit, self.ocr, turn, listen=self.listener.write_down if self.listener else None
        )
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            atomic_write_text(kept, text)
            self._make_room()
        except (OSError, UnicodeEncodeError):
            logger.warning("The text of a file could not be kept.", exc_info=True)
        return text

    def kept(self, path: Path) -> str | None:
        """Return the text of a file that was already read, without reading it."""
        try:
            return self._kept(path, get_config().attachment_max_chars).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None

    def forget(self, path: Path) -> None:
        """Remove the kept text of a file that is about to be deleted."""
        # Also what another model or an older reader understood of it.
        for kept in self.folder.glob(f"{_owner(path)}-*.txt"):
            kept.unlink(missing_ok=True)

    def _kept(self, path: Path, limit: int) -> Path:
        about = path.stat()
        helper = path.suffix.lower() in {".pdf", *ARCHIVES} and self.ocr.installed
        if path.suffix.lower() in RECORDINGS and self.listener:
            helper = self.listener.model_id
        key = f"{VERSION}|{path}|{about.st_size}|{about.st_mtime_ns}|{limit}|{helper}"
        return self.folder / f"{_owner(path)}-{hashlib.sha256(key.encode('utf-8', 'surrogatepass')).hexdigest()}.txt"

    def _make_room(self) -> None:
        files = sorted(((item.stat(), item) for item in self.folder.glob("*.txt")), key=lambda one: one[0].st_mtime)
        size = sum(about.st_size for about, _ in files)
        for about, item in files[:-1]:
            if size <= MAX_KEPT_BYTES:
                return
            item.unlink(missing_ok=True)
            size -= about.st_size

    def search(
        self,
        records: list[dict[str, str]],
        tokens: int,
        asked: Query,
        more_words: Callable[[str], str | None],
    ) -> list[str]:
        """Return the parts of each text that fit the question best.

        ``more_words`` may offer other words to look for, in the language of the file,
        or None when the question is about the file as a whole.
        """
        texts = [self._index(record["text"]) for record in records]
        if asked.terms:
            offered = more_words("\n".join(record["text"][:20_000] for record in records))
            if offered is None:
                asked = replace(asked, whole=True)
            elif offered:
                asked = replace(asked, terms={**terms(offered, 0.6), **asked.terms})
        return choose(texts, asked, tokens)

    def _index(self, text: str) -> LongText:
        key = hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()
        index = self._indexes.pop(key, None) or LongText(text)
        self._indexes[key] = index
        while len(self._indexes) > MAX_INDEXES:
            self._indexes.popitem(last=False)
        return index
