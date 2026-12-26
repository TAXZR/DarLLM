"""Puts the engine into the Android app: the official llama.cpp build, one fixed version.

    python scripts/get_llama_cpp_android.py

It is the same build as DarLLM_Core/scripts/get_llama_cpp.py uses on Windows, so change
both together. No model is downloaded. Gradle removes the debug information later.
"""
from __future__ import annotations

import hashlib
import io
import shutil
import tarfile
import urllib.request
from pathlib import Path

BUILD = "b13368"  # The build of the tag v1.2.0.
SHA256 = "a0c7515f835dcc79ee53e67d4153fe90c7737539ef4d77ecacbe7ed3233f8c84"
URL = f"https://github.com/ggml-org/llama.cpp/releases/download/{BUILD}/llama-{BUILD}-bin-android-arm64.tar.gz"
MAIN = Path(__file__).resolve().parents[1] / "src-tauri" / "gen" / "android" / "app" / "src" / "main"
LIBRARIES = {"libllama-server-impl.so", "libllama-common.so", "libmtmd.so", "libllama.so", "libggml.so", "libggml-base.so"}


def target_name(name: str) -> str | None:
    if name == "llama-server":
        return "libllama-server.so"  # Android only unpacks files with such names. It is a program all the same.
    # One for each generation of processors. The engine picks the best that the phone can run.
    return name if name in LIBRARIES or name.startswith("libggml-cpu-") else None


def main() -> None:
    print("Downloading llama.cpp for Android (87 MB)...")
    with urllib.request.urlopen(URL, timeout=60) as response:
        archive = response.read()
    if hashlib.sha256(archive).hexdigest() != SHA256:
        raise SystemExit("The download is not the expected file, so nothing was installed.")
    libraries = MAIN / "jniLibs" / "arm64-v8a"
    shutil.rmtree(libraries, ignore_errors=True)
    libraries.mkdir(parents=True)
    found = set()
    with tarfile.open(fileobj=io.BytesIO(archive)) as files:
        for member in files:
            name = target_name(Path(member.name).name)
            if member.isfile() and name:
                (libraries / name).write_bytes(files.extractfile(member).read())
                found.add(name)
    missing = (LIBRARIES | {"libllama-server.so", "libggml-cpu-android_armv8.0_1.so"}) - found
    if missing:
        raise SystemExit(f"The archive lacks {', '.join(sorted(missing))}.")
    print(f"Installed {len(found)} files in {libraries}")


if __name__ == "__main__":
    main()
