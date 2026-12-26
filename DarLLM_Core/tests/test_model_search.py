"""The online search: what it asks the site, what it leaves out, and how a found model is downloaded."""
import hashlib
import io
import json
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from app.core.model_system import catalog as catalogs
from app.core.model_system import model_search
from app.core.model_system.catalog import GB, load_catalog, parse_catalog
from app.core.model_system.gguf import read_values
from app.core.model_system.model_search import choose_files, choose_projector, needs, to_catalog
from app.core_service.server import CoreAPI, failure
from app.services.device_specs import DeviceSpecs
from tiny_gguf import tiny_model, write_gguf

CORE = Path(__file__).resolve().parents[1]
COMMIT = "a" * 40


class Hub(BaseHTTPRequestHandler):
    """Answers like Hugging Face: a list, one repository, and files that can be read from the middle."""

    def do_GET(self):
        hub, url = self.server, urlsplit(self.path)
        hub.asked.append(self.path)
        if url.path == "/api/models":
            text = parse_qs(url.query).get("search", [""])[0].lower()
            body = json.dumps(hub.broken or [r["listed"] for r in hub.repos.values() if text in r["listed"]["id"].lower()])
            return self.reply(200, body.encode())
        if url.path.startswith("/api/models/"):
            repo = hub.repos.get(url.path.removeprefix("/api/models/"))
            return self.reply(200, json.dumps(repo["detail"]).encode()) if repo else self.reply(404, b"")
        repo, _, name = url.path[1:].partition(f"/resolve/{COMMIT}/")
        content = hub.repos[repo]["files"][name]
        wanted = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
        if not wanted:
            return self.reply(200, content)
        start, end = int(wanted[1]), int(wanted[2] or len(content))
        self.reply(206, content[start:end + 1], {"Content-Range": f"bytes {start}-{end}/{len(content)}"})

    def reply(self, status, body, headers=None):
        self.send_response(status)
        for key, value in {**(headers or {}), "Content-Length": str(len(body))}.items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def hub(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Hub)
    server.repos, server.asked, server.broken = {}, [], None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(model_search, "SITE", f"http://127.0.0.1:{server.server_port}")
    yield server
    server.shutdown()
    server.server_close()


def put(hub, repo_id, files, *, base=None, arch="llama", **changes):
    hub.repos[repo_id] = {
        "files": files,
        "listed": {
            "id": repo_id, "gated": False, "pipeline_tag": "text-generation", "downloads": 5,
            "cardData": {"license": "mit", "base_model": base},
            "gguf": {"architecture": arch, "chat_template": "x", "total": 1000},
            "siblings": [{"rfilename": name} for name in files], **changes,
        },
        "detail": {"sha": COMMIT, "siblings": [
            {"rfilename": name, "size": len(content), "lfs": {"sha256": hashlib.sha256(content).hexdigest()}}
            for name, content in files.items()
        ]},
    }


@pytest.fixture
def api(tmp_path, monkeypatch, hub):
    monkeypatch.setenv("DARLLM_MODELS_DIR", str(tmp_path / "models"))
    monkeypatch.setenv("DARLLM_LOCAL_RUNTIME_URL", "http://127.0.0.1:1")
    engine = tmp_path / "engines" / "llama.cpp" / ("llama-server.exe" if sys.platform == "win32" else "llama-server")
    engine.parent.mkdir(parents=True)
    engine.write_text("")
    (engine.parent / "llama.dll").write_bytes(b"\0llama\0gemma4\0")
    monkeypatch.setenv("DARLLM_ENGINES_DIR", str(tmp_path / "engines"))
    monkeypatch.setattr("app.core.model_offers.read_specs", lambda _: DeviceSpecs(16 * GB, "Card", 8 * GB))
    # The test site has no https, which a real address must have.
    monkeypatch.setattr(catalogs, "_file", lambda raw: catalogs.CatalogFile(**raw))

    def start():
        core = CoreAPI(CORE, data_dir=tmp_path / "data")
        core.start()
        started.append(core)
        return core

    started = []
    api = start()
    api.again = start
    call(api, "allow_device_specs", allowed=True)
    yield api
    for core in started:
        core.shutdown()


def call(api, method, **params):
    return api.dispatch({"method": method, "params": params})


def names(reply):
    return [model["about"] for model in reply["models"]]


@pytest.fixture
def model(tmp_path):
    return tiny_model(tmp_path / "source" / "m.gguf").read_bytes()


def test_only_what_can_run_and_suits_is_shown(api, hub, model, monkeypatch):
    good = {"Good-Q4_K_M.gguf": model}
    put(hub, "maker/Good-GGUF", good)
    put(hub, "other/Good-copy-GGUF", good, base="maker/Good")
    put(hub, "maker/Uncensored-GGUF", good)
    put(hub, "maker/Unknown-GGUF", good, arch="newer")
    put(hub, "maker/Gated-GGUF", good, gated="manual")
    put(hub, "maker/Voice-GGUF", good, pipeline_tag="text-to-speech")
    put(hub, "maker/Whole-GGUF", {"Whole-F16.gguf": model})
    put(hub, "maker/Huge-GGUF", good, gguf={"architecture": "llama", "chat_template": "x", "total": 400 * GB})
    put(hub, "unsloth/Qwen3.5-9B-GGUF", good, base=["Qwen/Qwen3.5-9B"])  # Already on the tested list.
    reply = call(api, "search_models")
    assert names(reply) == ["maker/Good-GGUF"]
    [item] = reply["models"]
    assert (item["name"], item["maker"], item["license"], item["fast"]) == ("Good", "maker", "MIT", True)
    assert not item["tested"] and not item["best"] and item["license_url"].endswith("/maker/Good-GGUF")
    # By name, the user finds the copies too.
    assert set(names(call(api, "search_models", text="good"))) == {"maker/Good-GGUF", "other/Good-copy-GGUF"}
    assert names(call(api, "search_models", text="uncensored")) == ["maker/Uncensored-GGUF"]
    # Nothing about the device goes out.
    assert not [path for path in hub.asked if re.search(r"Card[^D]|ram|gpu|\d{10}", path)]
    # The exact size decides in the end.
    monkeypatch.setattr(model_search, "needs", lambda *_: (900 * GB, GB))
    assert names(call(api, "search_models")) == []


def test_without_permission_everything_that_runs_is_shown(api, hub, model):
    call(api, "allow_device_specs", allowed=False)
    put(hub, "maker/Huge-GGUF", {"H-Q4_K_M.gguf": model}, gguf={"architecture": "llama", "chat_template": "x", "total": 400 * GB})
    [item] = call(api, "search_models")["models"]
    assert item["fast"] is None


def test_a_found_model_is_downloaded_and_survives_a_restart(api, hub, model, tmp_path):
    eye = write_gguf(tmp_path / "eye.gguf", {"general.architecture": "clip", "clip.vision.projection_dim": 32}).read_bytes()
    put(hub, "maker/Seer 1.5-GGUF", {"Seer-Q4_K_M.gguf": model, "mmproj-F16.gguf": eye})
    hub.repos["maker/Seer%201.5-GGUF"] = hub.repos["maker/Seer 1.5-GGUF"]
    [item] = call(api, "search_models")["models"]
    assert item["vision"] and item["size"] == len(model) + len(eye)
    # A part is here, as if DarLLM had been closed in the middle.
    place = tmp_path / "models" / item["id"]
    call(api, "download_model", model_id=item["id"])
    api.app.model_offers.downloads._thread.join(20)
    (place / "Seer 1.5.gguf").rename(place / "Seer 1.5.gguf.part")
    with (place / "Seer 1.5.gguf.part").open("r+b") as part:
        part.truncate(1000)

    later = api.again()
    [begun] = [m for m in call(later, "model_list")["models"] if m["id"] == item["id"]]
    assert begun["done"] == len(eye) + 1000 and not begun["tested"] and begun["model_id"] is None
    call(later, "download_model", model_id=item["id"])
    later.app.model_offers.downloads._thread.join(20)
    assert call(later, "model_job")["job"]["state"] == "done"
    assert item["id"] not in [m["id"] for m in call(later, "model_list")["models"]]
    [found] = [m for m in call(later, "models")["models"] if m["source"] == "models-folder"]
    assert found["id"] == f"gguf:{item['id']}/Seer 1.5" and "vision" in found["capabilities"]
    assert call(later, "search_models")["models"][0]["model_id"] == found["id"]


def test_a_begun_download_can_be_thrown_away(api, hub, model, tmp_path):
    put(hub, "maker/Good-GGUF", {"Good-Q4_K_M.gguf": model})
    [item] = call(api, "search_models")["models"]
    call(api, "download_model", model_id=item["id"])
    api.app.model_offers.downloads._thread.join(20)
    place = tmp_path / "models" / item["id"]
    (place / "Good.gguf").rename(place / "Good.gguf.part")
    call(api, "discard_download", model_id=item["id"])
    assert not place.exists()
    assert item["id"] not in [m["id"] for m in call(api, "model_list")["models"]]


def test_a_model_in_several_files(api, hub, tmp_path):
    parts = {f"Q4_K_M/Big-Q4_K_M-0000{n}-of-00002.gguf": tiny_model(tmp_path / f"{n}.gguf").read_bytes() for n in (1, 2)}
    put(hub, "maker/Big-GGUF", parts)
    [item] = call(api, "search_models")["models"]
    assert item["size"] == sum(map(len, parts.values()))
    call(api, "download_model", model_id=item["id"])
    api.app.model_offers.downloads._thread.join(20)
    [found] = [m for m in call(api, "models")["models"] if m["source"] == "models-folder"]
    assert found["id"] == f"gguf:{item['id']}/Big"
    assert call(api, "search_models")["models"][0]["model_id"] == found["id"]


def test_no_internet_is_said_clearly(api, hub, model, monkeypatch):
    def refused():
        with pytest.raises(Exception) as error:
            call(api, "search_models")
        return failure(error.value)[1]["code"]

    hub.broken = {"error": "busy"}
    assert refused() == "no_connection"
    hub.broken = None
    put(hub, "maker/Good-GGUF", {"Good-Q4_K_M.gguf": model})
    hub.repos["maker/Good-GGUF"]["detail"] = "nonsense"
    assert names(call(api, "search_models")) == []
    monkeypatch.setattr(api.app.model_offers._search, "_describe", lambda _: False)
    assert refused() == "no_connection"
    monkeypatch.setattr(api.app.model_offers._search, "site", "http://127.0.0.1:1")
    assert refused() == "no_connection"
    # The built-in list needs no internet.
    assert call(api, "model_list")["models"]
    with pytest.raises(Exception) as error:
        call(api, "search_models", text=5)
    assert failure(error.value)[1]["code"] == "invalid_request"


def test_which_files_are_chosen():
    assert choose_files(["a-Q8_0.gguf", "a-Q4_K_M.gguf", "a-F16.gguf"]) == ["a-Q4_K_M.gguf"]
    assert choose_files(["x/a-UD-Q4_K_XL.gguf", "MTP/mtp-a-Q4_K_M.gguf", "mmproj-Q8_0.gguf"]) == ["x/a-UD-Q4_K_XL.gguf"]
    whole = ["a-q4_k_m-00001-of-00002.gguf", "a-q4_k_m-00002-of-00002.gguf"]
    assert choose_files(whole[::-1]) == whole
    assert choose_files([whole[0], "a-Q8_0.gguf"]) == ["a-Q8_0.gguf"]  # A part is missing.
    assert choose_files(["a-Q2_K.gguf", "a-BF16.gguf", "README.md"]) == []
    assert choose_projector(["mmproj-BF16.gguf", "mmproj-F16.gguf", "a.gguf"]) == "mmproj-F16.gguf"
    assert choose_projector(["a.gguf"]) is None


def test_what_a_model_needs():
    dense = {
        "general.architecture": "llama", "llama.block_count": 32, "llama.embedding_length": 4096,
        "llama.attention.head_count": 32, "llama.attention.head_count_kv": 8,
    }
    memory, active = needs(dense, 5 * GB, 5 * GB, 32768)
    assert (memory, active) == (5 * GB + 32 * 8 * 256 * 2 * 32768 + 7 * GB // 10, 5 * GB)
    assert needs({**dense, "llama.context_length": 8192}, 5 * GB, 5 * GB, 32768)[0] < memory
    experts = {**dense, "llama.expert_count": 64, "llama.expert_used_count": 4, "llama.expert_feed_forward_length": 1024}
    assert needs(experts, 5 * GB, 5 * GB, 32768)[1] < GB
    assert needs({"general.architecture": "llama"}, GB, GB, 32768) is None


def test_the_header_is_read_from_the_start_of_a_file(tmp_path):
    content = write_gguf(tmp_path / "a.gguf", {"general.architecture": "llama", "llama.block_count": 3}).read_bytes()
    assert dict(read_values(io.BytesIO(content), len(content)))["llama.block_count"] == 3


def test_a_chosen_model_can_be_written_and_read():
    models = load_catalog()
    assert parse_catalog(to_catalog(models)) == models


def test_a_changed_repository_does_not_change_a_begun_download(api, hub, model, tmp_path):
    put(hub, "maker/Good-GGUF", {"Good-Q4_K_M.gguf": model})
    [item] = call(api, "search_models")["models"]
    call(api, "download_model", model_id=item["id"])
    api.app.model_offers.downloads._thread.join(20)
    place = tmp_path / "models" / item["id"]
    (place / "Good.gguf").rename(place / "Good.gguf.part")
    begun = api.app.model_offers._model(item["id"])
    put(hub, "maker/Good-GGUF", {"Good-Q4_K_M.gguf": model + b"new version"})
    call(api, "search_models")
    assert api.app.model_offers._found[item["id"]].model.sha256 != begun.model.sha256
    assert api.app.model_offers._model(item["id"]) == begun
    (place / "Good.gguf.part").unlink()
    assert api.app.model_offers._model(item["id"]) != begun  # Nothing is here, so the newest is right.
    with pytest.raises(KeyError):
        api.app.model_offers._model("unknown")


def test_the_phone_and_the_computer_agree_on_what_a_model_needs():
    """The phone's core reads the same file: DarLLM_App/src-tauri/src/phone/gguf.rs."""
    cases = json.loads((Path(__file__).parent / "data" / "model_needs.json").read_text(encoding="utf-8"))
    for case in cases:
        info = {**case["header"], "parameters": case["parameters"]}
        assert needs(info, case["size"], case["size"], case["context"]) == (case["memory"], case["active"]), case["name"]
