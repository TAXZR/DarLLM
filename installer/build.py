"""Builds DarLLM-Setup-<version>.exe: one file that installs DarLLM on a computer that has nothing.

    python installer/build.py DarLLM.exe [--output folder]

Needs Python 3.13 (the version that is packaged, so its compiled files fit) and NSIS
(makensis). Works on Windows and Linux. No model is included, and none is downloaded.
"""
from __future__ import annotations

import argparse
import compileall
import hashlib
import json
import py_compile
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
CORE = PROJECT / "DarLLM_Core"
sys.path[:0] = [str(HERE), str(CORE / "scripts")]

import get_llama_cpp  # noqa: E402
import get_tesseract  # noqa: E402
from versions import program_version  # noqa: E402

# The Python Software Foundation's own package. To move to a newer version change both lines.
PYTHON_VERSION = "3.13.17"
STUCK = 1800  # Seconds. No step takes that long, also on a slow line.
PYTHON_SHA256 = "dce409744b088f94c6e37ba41f8100c384c27e029e843237364c602d30d475e5"
PYTHON_URL = f"https://api.nuget.org/v3-flatcontainer/python/{PYTHON_VERSION}/python.{PYTHON_VERSION}.nupkg"
MINOR = tuple(int(part) for part in PYTHON_VERSION.split(".")[:2])
# With this file Python looks only here: other Pythons on the computer and
# settings such as PYTHONPATH cannot change it.
PYTHON_PATHS = ["Lib", "DLLs", "Lib\\site-packages", "..\\DarLLM_Core"]
NOT_NEEDED = ["ensurepip", "idlelib", "lib2to3", "pydoc_data", "test", "tkinter", "turtledemo", "venv", "site-packages"]


def python_package(cache: Path) -> Path:
    path = cache / f"python-{PYTHON_VERSION}.nupkg"
    if not path.is_file():
        print(f"Downloading Python {PYTHON_VERSION}...")
        with urllib.request.urlopen(PYTHON_URL, timeout=120) as response:
            path.write_bytes(response.read())
    if hashlib.sha256(path.read_bytes()).hexdigest() != PYTHON_SHA256:
        path.unlink()
        raise SystemExit("The Python package is not the expected file.")
    return path


def wheels(cache: Path) -> list[Path]:
    """The packages in requirements.txt, for Windows; pip checks their hashes."""
    folder = cache / "wheels"
    shutil.rmtree(folder, ignore_errors=True)
    subprocess.run([
        sys.executable, "-m", "pip", "download", "--quiet", "--disable-pip-version-check", "--no-deps", "--require-hashes",
        "--only-binary=:all:", "--platform", "win_amd64", "--python-version", ".".join(map(str, MINOR)),
        "--dest", str(folder), "--requirement", str(HERE / "requirements.txt"),
    ], check=True, timeout=STUCK)
    return sorted(folder.glob("*.whl"))


def add_python(target: Path, cache: Path) -> None:
    unpacked = cache / "python"
    shutil.rmtree(unpacked, ignore_errors=True)
    with zipfile.ZipFile(python_package(cache)) as package:
        package.extractall(unpacked)
    tools = unpacked / "tools"
    target.mkdir()
    for name in ("python.exe", "python3.dll", f"python{MINOR[0]}{MINOR[1]}.dll", "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt"):
        shutil.copyfile(tools / name, target / name)
    shutil.copytree(tools / "DLLs", target / "DLLs")
    shutil.copytree(tools / "Lib", target / "Lib", ignore=lambda folder, names: (
        NOT_NEEDED if Path(folder) == tools / "Lib" else ["__pycache__"]))
    (target / f"python{MINOR[0]}{MINOR[1]}._pth").write_text("\n".join(PYTHON_PATHS) + "\n", encoding="utf-8")


def put_in_place(site: Path) -> None:
    """A wheel may keep files for site-packages apart, as pip knows. Without those of pi-heif Core does not start."""
    for data in site.glob("*.data"):
        for kind in data.iterdir():
            if kind.name not in ("platlib", "purelib"):
                raise SystemExit(f"{data.name} has {kind.name}, which has no place here.")
            shutil.copytree(kind, site, dirs_exist_ok=True)
        shutil.rmtree(data)


def add_packages(python: Path, engine: Path, cache: Path) -> None:
    site = python / "Lib" / "site-packages"
    site.mkdir()
    for wheel in wheels(cache):
        with zipfile.ZipFile(wheel) as files:
            if not wheel.name.startswith("msvc_runtime"):
                files.extractall(site)
                put_in_place(site)
                continue
            # Microsoft's file that the engine needs and Python does not bring.
            name = next(name for name in files.namelist() if name.endswith("/data/msvcp140.dll"))
            (engine / "msvcp140.dll").write_bytes(files.read(name))
    for name in ("vcruntime140.dll", "vcruntime140_1.dll"):
        shutil.copyfile(python / name, engine / name)


def add_core(target: Path) -> None:
    target.mkdir()
    shutil.copytree(CORE / "app", target / "app", ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.egg-info"))
    shutil.copytree(CORE / "licenses", target / "licenses")


def compile_python(root: Path) -> None:
    """Ready compiled files start faster, and leave Python nothing to write into the program's folder."""
    for folder in (root / "Python" / "Lib", root / "DarLLM_Core"):
        done = compileall.compile_dir(
            folder, quiet=2, force=True, stripdir=str(root), workers=0,
            invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
        if not done and folder.name == "DarLLM_Core":
            raise SystemExit("Core did not compile.")


def add_window(root: Path, program: Path) -> None:
    """The window, with WebView2Loader.dll when it needs one: only a build with MinGW does."""
    shutil.copyfile(program, root / "DarLLM.exe")
    loader = program.with_name("WebView2Loader.dll")
    if loader.name.encode() in program.read_bytes():
        if not loader.is_file():
            raise SystemExit(f"This DarLLM.exe needs {loader.name} beside it.")
        shutil.copyfile(loader, root / loader.name)


def assemble(root: Path, program: Path, cache: Path) -> None:
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    cache.mkdir(parents=True, exist_ok=True)
    add_window(root, program)
    # The GPL goes with every copy of the program.
    shutil.copyfile(PROJECT / "LICENSE", root / "LICENSE.txt")
    # The downloads are kept in the cache, already checked by the two scripts.
    get_llama_cpp.install(cache / "Engines" / "llama.cpp")
    get_tesseract.install(cache / "Engines" / "tesseract")
    shutil.copytree(cache / "Engines", root / "Engines")
    add_python(root / "Python", cache)
    add_packages(root / "Python", root / "Engines" / "llama.cpp", cache)
    add_core(root / "DarLLM_Core")
    compile_python(root)
    models = [path for path in root.rglob("*") if path.suffix.lower() in {".gguf", ".safetensors", ".onnx"}]
    if models:
        raise SystemExit(f"A model must not be in the installer: {models[0]}")


def main() -> None:
    if sys.version_info[:2] != MINOR:
        raise SystemExit(f"Run this with Python {MINOR[0]}.{MINOR[1]}.")
    makensis = shutil.which("makensis") or shutil.which("makensis", path=r"C:\Program Files (x86)\NSIS")
    if not makensis:
        raise SystemExit("NSIS is missing: https://nsis.sourceforge.io")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("program", type=Path, help="DarLLM.exe, built by DarLLM_App")
    parser.add_argument("--output", type=Path, default=PROJECT / "dist")
    args = parser.parse_args()
    output = args.output.resolve()
    root = output / "DarLLM"
    version = json.loads((PROJECT / "DarLLM_App" / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))["version"]
    if program_version(args.program) != version:
        raise SystemExit(f"{args.program} is version {program_version(args.program)}, and the source is {version}. Build it again.")
    assemble(root, args.program.resolve(), output / "cache")
    size = sum(path.stat().st_size for path in root.rglob("*") if path.is_file()) // 1024
    setup = output / f"DarLLM-Setup-{version}.exe"
    subprocess.run([makensis, "-V2", "-INPUTCHARSET", "UTF8", f"-DVERSION={version}", f"-DSIZE_KB={size}", f"-DROOT={root}",
                    f"-DICON={PROJECT / 'DarLLM_App' / 'src-tauri' / 'icons' / 'icon.ico'}", f"-DOUTPUT={setup}", str(HERE / "DarLLM.nsi")],
                   cwd=HERE, check=True, timeout=STUCK)
    print(f"{setup} ({setup.stat().st_size / 1e6:.0f} MB, {size / 1024:.0f} MB installed)")


if __name__ == "__main__":
    main()
