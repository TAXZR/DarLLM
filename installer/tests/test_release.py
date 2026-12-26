"""The checks that keep a wrong file out of a release: python -m pytest installer/tests"""
from __future__ import annotations

import hashlib
import struct
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import release  # noqa: E402
from versions import apk_certificate, apk_manifest, program_version  # noqa: E402

CERTIFICATE = b"a certificate"


def program(path: Path, version: str) -> Path:
    major, minor, patch = map(int, version.split("."))
    numbers = struct.pack("<IIII", major << 16 | minor, patch << 16, major << 16 | minor, patch << 16)
    path.write_bytes(b"MZ" + "VS_VERSION_INFO".encode("utf-16-le") + b"\0" * 4 + struct.pack("<II", 0xFEEF04BD, 0x10000) + numbers)
    return path


def framed(*parts: bytes) -> bytes:
    return b"".join(struct.pack("<I", len(part)) + part for part in parts)


def manifest(values: dict[str, str | int], utf8: bool) -> bytes:
    texts = ["manifest", "uses-sdk", *values, *(value for value in values.values() if isinstance(value, str))]
    data, offsets = b"", []
    for text in texts:
        offsets.append(len(data))
        raw = text.encode("utf-8" if utf8 else "utf-16-le")
        data += (bytes([len(text), len(raw)]) + raw + b"\0") if utf8 else struct.pack("<H", len(text)) + raw + b"\0\0"
    data += b"\0" * (-len(data) % 4)
    begin = 28 + 4 * len(texts)
    pool = struct.pack("<HHIIIIII", 1, 28, begin + len(data), len(texts), 0, 0x100 if utf8 else 0, begin, 0)
    pool += struct.pack(f"<{len(texts)}I", *offsets) + data

    def element(name: str, keys: list[str]) -> bytes:
        body = struct.pack("<IIIIHHHHHH", 0, 0, 0xFFFFFFFF, texts.index(name), 20, 20, len(keys), 0, 0, 0)
        for key in keys:
            value = values[key]
            form, number = (3, texts.index(value)) if isinstance(value, str) else (16, value)
            body += struct.pack("<IIIHBBI", 0xFFFFFFFF, texts.index(key), 0xFFFFFFFF, 8, 0, form, number)
        return struct.pack("<HHI", 0x0102, 16, 8 + len(body)) + body

    chunks = pool + element("manifest", ["package", "versionCode", "versionName"]) + element("uses-sdk", ["minSdkVersion"])
    return struct.pack("<HHI", 3, 8, 8 + len(chunks)) + chunks


def apk(path: Path, utf8: bool = False, certificate: bytes = CERTIFICATE, **changed: str | int) -> Path:
    values = {"package": release.PACKAGE, "versionCode": 12_003, "versionName": "0.12.3", "minSdkVersion": 28, **changed}
    with zipfile.ZipFile(path, "w") as files:
        files.writestr("AndroidManifest.xml", manifest(values, utf8))
        files.writestr("lib/arm64-v8a/libdarllm_lib.so", b"x")
    content = path.read_bytes()
    end = content.rfind(b"PK\x05\x06")
    directory = struct.unpack_from("<I", content, end + 16)[0]
    signed = framed(b"digests", framed(certificate), b"")
    pair = struct.pack("<I", 0x7109871A) + framed(framed(framed(signed, b"signatures", b"key")))
    pair = struct.pack("<Q", len(pair)) + pair
    size = struct.pack("<Q", len(pair) + 24)
    block = size + pair + size + b"APK Sig Block 42"
    tail = bytearray(content[directory:])
    struct.pack_into("<I", tail, end - directory + 16, directory + len(block))
    path.write_bytes(content[:directory] + block + tail)
    return path


def test_the_version_of_a_setup(tmp_path):
    path = program(tmp_path / "a.exe", "0.12.3")
    assert program_version(path) == "0.12.3"
    release.check_setup(path, "0.12.3")
    with pytest.raises(SystemExit, match="0.12.3"):
        release.check_setup(path, "0.12.4")
    path.write_bytes(b"MZ")
    with pytest.raises(SystemExit, match="no version"):
        program_version(path)


@pytest.mark.parametrize("utf8", [True, False])
def test_an_apk_of_this_version_with_our_key_is_taken(tmp_path, monkeypatch, utf8):
    path = apk(tmp_path / "a.apk", utf8)
    assert apk_manifest(path) == {"package": "io.github.taxzr.darllm", "versionCode": 12_003, "versionName": "0.12.3", "minSdkVersion": 28}
    assert apk_certificate(path) == hashlib.sha256(CERTIFICATE).hexdigest()
    monkeypatch.setattr(release, "CERTIFICATE", hashlib.sha256(CERTIFICATE).hexdigest())
    assert release.check_apk(path, "0.12.3") == 28


@pytest.mark.parametrize("changed, reason", [
    ({"versionName": "0.12.2"}, "versionName"), ({"versionCode": 12_002}, "versionCode"), ({"package": "com.other"}, "package"),
    ({"certificate": b"another"}, "another key"),
])
def test_any_other_apk_is_refused(tmp_path, monkeypatch, changed, reason):
    monkeypatch.setattr(release, "CERTIFICATE", hashlib.sha256(CERTIFICATE).hexdigest())
    with pytest.raises(SystemExit, match=reason):
        release.check_apk(apk(tmp_path / "a.apk", **changed), "0.12.3")


def test_an_unsigned_apk_is_refused(tmp_path):
    path = tmp_path / "a.apk"
    with zipfile.ZipFile(path, "w") as files:
        files.writestr("a", b"x" * 100)
    with pytest.raises(SystemExit, match="not signed"):
        apk_certificate(path)


def test_the_signer_is_only_the_one_in_this_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(release, "APP", tmp_path)
    with pytest.raises(SystemExit, match="npm ci"):
        release.signer()


def test_the_oldest_android_and_windows_are_those_of_the_build():
    project = Path(__file__).resolve().parents[2]
    assert "${AtLeastWin10}" in (project / "installer" / "DarLLM.nsi").read_text(encoding="utf-8")
    assert "minSdk = 28" in (project / "DarLLM_App/src-tauri/gen/android/app/build.gradle.kts").read_text(encoding="utf-8")
