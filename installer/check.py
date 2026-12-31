"""Tries an installed DarLLM the way its window uses it, without the window.

    <installed folder>\\Python\\python.exe check.py <installed folder> <empty folder> [model.gguf]

Everything it writes goes to the empty folder, so the user's chats are not touched.
Prints OK or stops with what failed.
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

program, home = (Path(argument).resolve() for argument in sys.argv[1:3])
model = Path(sys.argv[3]) if len(sys.argv) > 3 else None
sys.stdout.reconfigure(encoding="utf-8")
assert program in Path(sys.executable).resolve().parents, "Run this with the installed Python."
assert all(program in Path(place).resolve().parents for place in sys.path), sys.path

home.mkdir(parents=True, exist_ok=True)
models, data, ready = home / "Models" / "gguf", home / "Data", home / "ready.json"
models.mkdir(parents=True)
if model:
    shutil.copyfile(model, models / "نموذج.gguf")
token = secrets.token_hex(32)
before = {path for path in program.rglob("*")}

# What another Python on the computer would leave behind must not matter.
core = subprocess.Popen(
    [sys.executable, "-m", "app.main", "--host", "127.0.0.1", "--port", "0", "--ready-file", str(ready), "--data-dir", str(data)],
    cwd=program / "DarLLM_Core", stdin=subprocess.PIPE,
    env={**os.environ, "DARLLM_CORE_TOKEN": token, "DARLLM_DATA_DIR": str(data), "DARLLM_MODELS_DIR": str(models),
         "DARLLM_PARENT_PIPE": "1", "PYTHONPATH": "C:\\nowhere", "PYTHONHOME": "C:\\nowhere"})
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def post(method: str, **params):
    body = json.dumps({"method": method, "params": {"session_id": "check", **params}}).encode()
    address = f"http://127.0.0.1:{json.loads(ready.read_text(encoding='utf-8'))['port']}/api"
    request = urllib.request.Request(address, body, {"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    return opener.open(request, timeout=300)


def call(method: str, **params):
    with post(method, **params) as reply:
        return json.load(reply)


# It needs no model to say that it starts: a missing library or processor feature shows here.
engine = subprocess.run([program / "Engines" / "llama.cpp" / "llama-server.exe", "--version"], capture_output=True, text=True, timeout=60)
assert engine.returncode == 0, f"The engine does not start ({engine.returncode}): {engine.stderr[-1000:]}"
print("llama.cpp:", (engine.stdout + engine.stderr).strip().splitlines()[0])

try:
    started = time.time()
    while not ready.is_file():
        assert core.poll() is None, f"Core stopped: {(data / 'logs' / 'darllm.log').read_text(encoding='utf-8')[-2000:]}"
        assert time.time() - started < 60, "Core did not start."
        time.sleep(0.1)
    assert call("health")["healthy"]
    print(f"Core answered after {time.time() - started:.1f} s")
    status = call("engine_status")
    print("Engine:", json.dumps(status, ensure_ascii=False))
    offers = call("model_list")
    print("Models offered:", len(offers.get("models", [])))

    from PIL import Image, ImageDraw, ImageFont
    picture = Image.new("RGB", (900, 200), "white")
    ImageDraw.Draw(picture).text((40, 60), "DarLLM reads this page", fill="black", font=ImageFont.load_default(60))

    # The way of a file that the user attaches: Core has the closed-off program open it.
    work = data / "data" / "workspace"
    work.mkdir(parents=True, exist_ok=True)
    for name in ("صورة.png", "scan.pdf"):
        picture.save(work / name)
        shown = call("attachment_preview", path=str(work / name))
        assert shown["kind"] != "none", f"{name}: {shown}"
        print("Opened inside the wall:", name, shown["kind"])

    # Reading a scan uses Tesseract, PDFium and Pillow together, in there too.
    from app.core.turn import Turn
    from app.reader.client import ask
    languages = program / "Engines" / "tesseract"
    text = ask("text", [work / "scan.pdf"], turn=Turn(), folders=[languages], limit=100_000, languages=str(languages))
    print("Scan:", text)
    assert "reads this page" in text

    if model:
        call("refresh_models")
        found = call("models")["models"]
        print("Installed models:", [item.get("id") or item.get("model_id") for item in found])
        assert found
        chat = call("new_chat")["conversation_id"]
        started = time.time()
        with post("chat_stream", conversation_id=chat, message="Say hello in one short sentence.", attachments=[], confirmation_ids=[]) as reply:
            lines = [json.loads(line) for line in reply if line.strip()]
        answer = "".join(line.get("chunk", "") for line in lines)
        print(f"Answer after {time.time() - started:.1f} s: {answer!r}")
        assert answer.strip(), lines
finally:
    core.stdin.close()
    core.wait(timeout=60)
added = {path for path in program.rglob("*")} - before
assert not added, f"The program wrote into its own folder: {sorted(added)[:5]}"
print("OK" if model else "OK, but no answer was tried: add a small .gguf file to the command.")
