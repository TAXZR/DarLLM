"""Reads what a finished file says about itself, so that a file of another version is never published.

Only the parts that are needed: the version in a Windows program, and the manifest and the
certificate of an Android package. No Android tools are needed for it.
"""
from __future__ import annotations

import hashlib
import struct
import zipfile
from pathlib import Path


def program_version(path: Path) -> str:
    """The product version of a Windows program, such as 0.4.5."""
    content = path.read_bytes()
    block = content.find("VS_VERSION_INFO".encode("utf-16-le"))
    start = content.find(struct.pack("<I", 0xFEEF04BD), block) if block >= 0 else -1
    if start < 0:
        raise SystemExit(f"{path.name} says no version.")
    high, low = struct.unpack_from("<II", content, start + 16)
    return f"{high >> 16}.{high & 0xFFFF}.{low >> 16}"


def _strings(chunk: bytes) -> list[str]:
    """The texts of a compiled XML file."""
    header, _, count, _, flags, begin = struct.unpack_from("<HHxxxxIIII", chunk)[:6]
    texts = []
    for offset in struct.unpack_from(f"<{count}I", chunk, 28):
        at = begin + offset
        if flags & 0x100:  # UTF-8: the length in letters, then in bytes, each in one or two bytes.
            at += 2 if chunk[at] & 0x80 else 1
            size = chunk[at]
            at += 1
            if size & 0x80:
                size = (size & 0x7F) << 8 | chunk[at]
                at += 1
            texts.append(chunk[at:at + size].decode("utf-8", "replace"))
        else:
            size = struct.unpack_from("<H", chunk, at)[0]
            at += 2
            if size & 0x8000:
                size = (size & 0x7FFF) << 16 | struct.unpack_from("<H", chunk, at)[0]
                at += 2
            texts.append(chunk[at:at + 2 * size].decode("utf-16-le", "replace"))
    return texts


def apk_manifest(path: Path) -> dict[str, str | int]:
    """The package, versionCode, versionName and minSdkVersion of an Android package."""
    with zipfile.ZipFile(path) as files:
        manifest = files.read("AndroidManifest.xml")
    found: dict[str, str | int] = {}
    texts: list[str] = []
    at = 8
    while at < len(manifest):
        kind, _, size = struct.unpack_from("<HHI", manifest, at)
        if kind == 0x0001:
            texts = _strings(manifest[at:at + size])
        elif kind == 0x0102:  # The start of an element.
            name, start, width, count = struct.unpack_from("<4xIHHH", manifest, at + 16)
            for number in range(count if texts[name] in ("manifest", "uses-sdk") else 0):
                _, key, raw, _, form, value = struct.unpack_from("<IIIHxBI", manifest, at + 16 + start + number * width)
                found[texts[key]] = texts[value] if form == 0x03 else value
        at += size
    return {key: found[key] for key in ("package", "versionCode", "versionName", "minSdkVersion")}


def _parts(content: bytes) -> list[bytes]:
    """What follows each other as a length and that many bytes."""
    found, at = [], 0
    while at < len(content):
        size = struct.unpack_from("<I", content, at)[0]
        found.append(content[at + 4:at + 4 + size])
        at += 4 + size
    return found


def apk_certificate(path: Path) -> str:
    """The SHA-256 of the certificate that signed an Android package (scheme 2, or 3 where there is no 2).

    Android itself checks the signature. This only says whose it is.
    """
    content = path.read_bytes()
    end = content.rfind(b"PK\x05\x06")
    directory = struct.unpack_from("<I", content, end + 16)[0]
    if content[directory - 16:directory] != b"APK Sig Block 42":
        raise SystemExit(f"{path.name} is not signed.")
    size = struct.unpack_from("<Q", content, directory - 24)[0]
    at, blocks = directory - size, {}
    while at < directory - 24:
        length, name = struct.unpack_from("<QI", content, at)
        blocks[name] = content[at + 12:at + 8 + length]
        at += 8 + length
    signers = blocks.get(0x7109871A) or blocks.get(0xF05368C0)
    if not signers:
        raise SystemExit(f"{path.name} has no signature that Android 9 reads.")
    signer = _parts(_parts(signers)[0])[0]
    signed = _parts(signer)[0]
    certificate = _parts(_parts(signed)[1])[0]
    return hashlib.sha256(certificate).hexdigest()
