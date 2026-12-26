"""Makes the files of one release: what goes on DarLLM's page on GitHub, and nothing else does.

    python installer/release.py DarLLM-Setup-0.3.0.exe DarLLM-0.3.0.apk notes.md --key ../keys/darllm-update.key --password ../keys/password.txt --output ../release-0.3.0

Keep the key, its password and the output outside this folder, so that they can never get into Git.
Tauri calls the apk app-universal-release.apk (gen/android/app/build/outputs): copy it under the name above.

The output has four files: the setup, the apk, update.json and notes.md. Publish them as ONE
release with the tag v<version> and the text of notes.md. Upload all files before it is published
(a draft first), because the app looks at the newest published release as soon as there is one.

update.json says what the release is, and is signed. A copy of DarLLM accepts only the key in
DarLLM_App/src-tauri/src/update_source.json, so the key must be the same for every release. It
never goes into Git. Afterwards let the app itself read the result, as the last test in
DarLLM_App/src-tauri/src/updates/tests.rs says. Needs Node, for the signer that comes with Tauri (npm ci in DarLLM_App).
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import shutil
import sys
import subprocess
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from versions import apk_certificate, apk_manifest, program_version  # noqa: E402

PROJECT = HERE.parent
APP = PROJECT / "DarLLM_App"
MOST_NOTES = 20_000
PACKAGE = "io.github.taxzr.darllm"
# Android takes an update only from the same key. It is the certificate of all apks, and no secret.
CERTIFICATE = "6120be4a63b35512dc30cbda0932fa37bbc8e32285e062e8c90e15676b279773"
WINDOWS_BUILD = 10240  # The first Windows 10, as in DarLLM.nsi. The app tells an older system, and downloads nothing.


def signer() -> Path:
    """The program of Tauri in this folder. npx would fetch any package of that name, and hand it the key."""
    path = APP / "node_modules" / ".bin" / ("tauri.cmd" if os.name == "nt" else "tauri")
    if not path.is_file():
        raise SystemExit("Run npm ci in DarLLM_App first.")
    return path


def check_setup(path: Path, version: str) -> None:
    if program_version(path) != version:
        raise SystemExit(f"{path.name} says that it is version {program_version(path)}.")


def check_apk(path: Path, version: str) -> int:
    """Stop unless it is DarLLM of this version, signed with our key. Returns the oldest Android that it runs on."""
    with zipfile.ZipFile(path) as files:
        if "lib/arm64-v8a/libdarllm_lib.so" not in files.namelist():
            raise SystemExit("The apk is not one of DarLLM for phones.")
    about = apk_manifest(path)
    major, minor, patch = map(int, version.split("."))
    wanted = {"package": PACKAGE, "versionName": version, "versionCode": major * 1_000_000 + minor * 1000 + patch}
    for name, value in wanted.items():
        if about[name] != value:
            raise SystemExit(f"The {name} of the apk is {about[name]} and not {value}.")
    if apk_certificate(path) != CERTIFICATE:
        raise SystemExit("The apk is signed with another key, so no phone would take it as an update.")
    return int(about["minSdkVersion"])


def package(path: Path, min_os: int) -> dict:
    return {"min_os": min_os, "size": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def sign(text: str, key: Path, password: str) -> str:
    """A minisign signature of the text."""
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "release.json"
        file.write_bytes(text.encode())
        # The password goes in the environment, so that no list of programs shows it.
        subprocess.run([str(signer()), "signer", "sign", str(file)], cwd=APP, check=True, timeout=300,
                       stdout=subprocess.DEVNULL,
                       env={**os.environ, "TAURI_SIGNING_PRIVATE_KEY_PATH": str(key.resolve()), "TAURI_SIGNING_PRIVATE_KEY_PASSWORD": password})
        return base64.b64decode((Path(folder) / "release.json.sig").read_text()).decode()


def key_id(minisign: str) -> bytes:
    """Which key made a signature, or which one a public key is."""
    return base64.b64decode(minisign)[2:10]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("setup", type=Path)
    parser.add_argument("apk", type=Path)
    parser.add_argument("notes", type=Path, help="What is new, in Markdown. The app shows it.")
    parser.add_argument("--key", type=Path, required=True)
    parser.add_argument("--password", type=Path, required=True, help="A file with the password of the key")
    parser.add_argument("--output", type=Path, required=True, help="A new folder")
    args = parser.parse_args()

    version = json.loads((APP / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))["version"]
    # The app makes the names from the version, so they have to be exactly these.
    for path, name in ((args.setup, f"DarLLM-Setup-{version}.exe"), (args.apk, f"DarLLM-{version}.apk")):
        if path.name != name:
            raise SystemExit(f"{path.name} should be {name}.")
    for place in (args.key, args.password, args.output):
        if PROJECT in place.resolve().parents:
            raise SystemExit(f"{place} is inside the project's folder. Keep it elsewhere.")
    check_setup(args.setup, version)
    android = check_apk(args.apk, version)
    notes = args.notes.read_text(encoding="utf-8").strip()
    if not notes or len(notes) > MOST_NOTES:
        raise SystemExit("The notes are empty or too long.")

    release = json.dumps({"version": version, "notes": notes, "windows": package(args.setup, WINDOWS_BUILD),
                          "android": package(args.apk, android)}, ensure_ascii=False)
    signature = sign(release, args.key, args.password.read_text(encoding="utf-8").strip())
    source = json.loads((APP / "src-tauri" / "src" / "update_source.json").read_text(encoding="utf-8"))
    if key_id(signature.splitlines()[1]) != key_id(source["key"]):
        raise SystemExit("This is not the key that DarLLM accepts.")

    args.output.mkdir(parents=True)
    for path in (args.setup, args.apk):
        shutil.copyfile(path, args.output / path.name)
    (args.output / "notes.md").write_text(notes + "\n", encoding="utf-8", newline="\n")
    (args.output / "update.json").write_text(json.dumps({"release": release, "signature": signature}, ensure_ascii=False), encoding="utf-8")
    print(f"Release v{version} for {source['page']} is in {args.output}")


if __name__ == "__main__":
    main()
