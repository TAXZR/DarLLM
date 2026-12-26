"""Installs the built-in engine: the official llama.cpp build, one fixed version.

    python scripts/get_llama_cpp.py [folder]

It goes to Engines/llama.cpp beside DarLLM_Core. No model is downloaded. To move
to a newer version change BUILD, VERSION and SHA256, then run the engine tests.
"""
from __future__ import annotations

import hashlib
import io
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path

VERSION = "1.2.0"
BUILD = "b13368"  # The build of the tag v1.2.0. It uses any graphics card through Vulkan, or the processor.
SHA256 = "77549767d85ad0fa04d8c5823394baad7b24ee032e2f444b065c65d51e125a07"
URL = f"https://github.com/ggml-org/llama.cpp/releases/download/{BUILD}/llama-{BUILD}-bin-win-vulkan-x64.zip"
CORE = Path(__file__).resolve().parents[1]
# The archive also has command line tools that DarLLM never runs.
WANTED = {"llama-server.exe", "llama-server-impl.dll", "llama.dll", "llama-common.dll", "mtmd.dll", "libomp.dll",
          "ggml.dll", "ggml-base.dll", "ggml-vulkan.dll", "LICENSE-LLVM-OpenMP"}


def wanted(name: str) -> bool:
    return name in WANTED or (name.startswith("ggml-cpu-") and name.endswith(".dll"))


def install(target: Path) -> None:
    stamp = f"{VERSION} {BUILD} {SHA256}\n"
    version_file = target / "VERSION"
    if version_file.is_file() and version_file.read_text(encoding="utf-8") == stamp:
        print(f"llama.cpp {VERSION} is already installed.")
        return
    print(f"Downloading llama.cpp {VERSION} (31 MB)...")
    with urllib.request.urlopen(URL, timeout=60) as response:
        archive = response.read()
    if hashlib.sha256(archive).hexdigest() != SHA256:
        raise SystemExit("The download is not the expected file, so nothing was installed.")
    fresh = target.with_name(target.name + ".new")
    shutil.rmtree(fresh, ignore_errors=True)
    fresh.mkdir(parents=True)
    with zipfile.ZipFile(io.BytesIO(archive)) as files:
        names = [name for name in files.namelist() if wanted(name)]
        missing = WANTED - set(names)
        if missing:
            raise SystemExit(f"The archive lacks {', '.join(sorted(missing))}.")
        for name in names:
            (fresh / name).write_bytes(files.read(name))
    shutil.copyfile(CORE / "licenses" / "llama.cpp.txt", fresh / "LICENSE-llama.cpp.txt")
    (fresh / "VERSION").write_text(stamp, encoding="utf-8", newline="")
    old = target.with_name(target.name + ".old")
    shutil.rmtree(old, ignore_errors=True)
    if target.exists():
        try:
            target.rename(old)
        except OSError as exc:
            raise SystemExit("The engine is in use. Close DarLLM and try again.") from exc
    fresh.rename(target)
    shutil.rmtree(old, ignore_errors=True)
    print(f"Installed in {target}")


if __name__ == "__main__":
    install(Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else CORE.parent / "Engines" / "llama.cpp")
