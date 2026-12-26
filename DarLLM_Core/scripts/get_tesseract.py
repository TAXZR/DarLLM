"""Gets the language files that read scanned pages: Tesseract's fast Arabic and English.

    python scripts/get_tesseract.py [folder]

They go to Engines/tesseract beside DarLLM_Core (6 MB). The program itself comes
with the ``tesserocr`` package in requirements-core.txt. Neither is an AI chat model.
"""
from __future__ import annotations

import hashlib
import shutil
import sys
import urllib.request
from pathlib import Path

VERSION = "4.1.0"
URL = f"https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/{VERSION}/"
FILES = {
    "ara.traineddata": "e3206d3dc87fd50c24a0fb9f01838615911d25168f4e64415244b67d2bb3e729",
    "eng.traineddata": "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
}
CORE = Path(__file__).resolve().parents[1]


def _digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def install(target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for name, digest in FILES.items():
        path = target / name
        if path.is_file() and _digest(path.read_bytes()) == digest:
            print(f"{name} is already installed.")
            continue
        print(f"Downloading {name}...")
        with urllib.request.urlopen(URL + name, timeout=60) as response:
            content = response.read()
        if _digest(content) != digest:
            raise SystemExit("The download is not the expected file, so nothing was installed.")
        fresh = path.with_suffix(".new")
        fresh.write_bytes(content)
        fresh.replace(path)
    shutil.copyfile(CORE / "licenses" / "tesseract.txt", target / "LICENSE-tesseract.txt")
    print(f"Installed in {target}")


if __name__ == "__main__":
    install(Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else CORE.parent / "Engines" / "tesseract")
