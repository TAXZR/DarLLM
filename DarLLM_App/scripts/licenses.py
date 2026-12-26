"""Writes src/licenses.txt: the terms of DarLLM itself and of every program inside it.

    python scripts/licenses.py

Run it again when package-lock.json, Cargo.lock or DarLLM_Core/licenses changes. Settings shows the
file. What Python brings has its own files in the installed folder.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
PROJECT = APP.parent
CORE_LICENSES = APP.parent / "DarLLM_Core" / "licenses"
TARGETS = ("x86_64-pc-windows-msvc", "aarch64-linux-android")
NAMES = ("licen", "copying", "notice", "copyright", "unlicense", "ofl")

ABOUT = """DarLLM
Copyright (C) 2026 طلال الشهري

This program is free software: you can redistribute it and/or modify it under the terms of the
GNU General Public License, version 3, as published by the Free Software Foundation. It comes
WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
PARTICULAR PURPOSE. The name and the logo of DarLLM are not covered by it.

The complete source code of this version: {page}"""


def texts(folder: Path) -> list[str]:
    """The license files in the top of a package."""
    found = sorted(path for path in folder.iterdir() if path.is_file() and path.name.lower().startswith(NAMES))
    return ["\n".join(line.rstrip() for line in path.read_text(encoding="utf-8", errors="replace").splitlines()).strip() for path in found]


def npm() -> list[tuple[str, str, list[str]]]:
    lock = json.loads((APP / "package-lock.json").read_text(encoding="utf-8"))
    packages = []
    for place, about in lock["packages"].items():
        if place and not about.get("dev") and not about.get("optional"):
            folder = APP / place
            own = json.loads((folder / "package.json").read_text(encoding="utf-8"))
            packages.append((f"{own['name']} {own['version']}", str(own.get("license") or "see below"), texts(folder)))
    return packages


def cargo() -> list[tuple[str, str, list[str]]]:
    packages = {}
    for target in TARGETS:
        told = json.loads(subprocess.run(
            ["cargo", "metadata", "--format-version", "1", "--locked", "--filter-platform", target],
            cwd=APP / "src-tauri", check=True, capture_output=True, text=True, encoding="utf-8", timeout=900).stdout)
        by_id = {package["id"]: package for package in told["packages"]}
        nodes = {node["id"]: node for node in told["resolve"]["nodes"]}
        # Only what is linked into the program: tools of the build and of the tests stay out.
        todo, seen = [told["resolve"]["root"]], set()
        while todo:
            one = todo.pop()
            if one in seen:
                continue
            seen.add(one)
            todo += [dep["pkg"] for dep in nodes[one]["deps"] if any(kind["kind"] is None for kind in dep["dep_kinds"])]
        for one in seen - {told["resolve"]["root"]}:
            package = by_id[one]
            name = f"{package['name']} {package['version']}"
            packages[name] = (name, package.get("license") or "see below", texts(Path(package["manifest_path"]).parent))
    return list(packages.values())


def main() -> None:
    by_text: dict[str, list[str]] = {}
    every = []
    for name, terms, found in sorted(npm() + cargo(), key=lambda item: item[0].lower()):
        every.append(f"{name}: {terms}")
        for text in found:
            by_text.setdefault(text, []).append(name)
    source = json.loads((APP / "src-tauri" / "src" / "update_source.json").read_text(encoding="utf-8"))
    parts = [
        ABOUT.format(page=source["page"]) + "\n\n" + (PROJECT / "LICENSE").read_text(encoding="utf-8").strip(),
        "DarLLM is made with the programs below. Each belongs to the people who wrote it, under these terms.",
        *(f"{path.stem}:\n\n{path.read_text(encoding='utf-8').strip()}" for path in sorted(CORE_LICENSES.glob("*.txt"))),
        "On Android also AndroidX and Kotlin, from Google and JetBrains: Apache-2.0. The text is below.",
        "\n".join(every),
    ]
    parts += [", ".join(names) + "\n\n" + text for text, names in sorted(by_text.items(), key=lambda item: item[1][0].lower())]
    assert any("Apache License" in text and "Version 2.0" in text for text in by_text)
    target = APP / "src" / "licenses.txt"
    target.write_text(("\n\n" + "=" * 78 + "\n\n").join(parts) + "\n", encoding="utf-8", newline="\n")
    print(f"{target}: {len(every)} programs, {target.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
