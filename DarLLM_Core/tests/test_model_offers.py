"""The list of models: what suits a device, and how a download survives what happens to it."""
import hashlib
import json
import os
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from app.core.errors import DiskFull, ModelBusy, NotAModel
from app.core.model_offers import ModelOffers
from app.core.model_system import catalog as catalogs
from app.core.model_system import downloads
from app.core.model_system.catalog import GB, CatalogFile, CatalogModel, best, fit, parse_catalog
from app.core.model_system.gguf_library import ModelFolder
from app.core_service.server import CoreAPI, failure
from app.services import device_specs
from app.services.device_specs import DeviceSpecs
from tiny_gguf import tiny_model, write_gguf

CORE = Path(__file__).resolve().parents[1]


class Site(BaseHTTPRequestHandler):
    """Serves files the way a download site does, and misbehaves when it is told to."""

    def do_GET(self):
        site = self.server
        content = site.files.get(self.path)
        header = self.headers.get("Range")
        site.ranges.append(header)
        if site.refuse or content is None:
            self.send_error(site.refuse or 404)
            return
        start = int(re.fullmatch(r"bytes=(\d+)-", header)[1]) if header and site.can_resume else 0
        self.send_response(206 if start else 200)
        if start:
            self.send_header("Content-Range", f"bytes {start}-{len(content) - 1}/{len(content)}")
        self.send_header("Content-Length", str(len(content) - start))
        self.end_headers()
        cut = site.cuts.pop(0) if site.cuts else len(content)
        self.wfile.write(content[start:start + cut])
        self.wfile.flush()
        if site.hold:
            site.hold.wait(10)

    def log_message(self, *args):
        pass


@pytest.fixture
def site():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    server.files, server.ranges, server.cuts = {}, [], []
    server.refuse, server.can_resume, server.hold = 0, True, None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    if server.hold:
        server.hold.set()
    server.shutdown()
    server.server_close()


def offer(site, tmp_path, *, projector=False, **changes):
    def file(name, content):
        site.files[f"/{name}"] = content
        url = f"http://127.0.0.1:{site.server_port}/{name}"
        return CatalogFile(url, len(content), hashlib.sha256(content).hexdigest())

    model = tiny_model(tmp_path / "source" / "m.gguf").read_bytes()
    eye = write_gguf(tmp_path / "source" / "eye.gguf", {
        "general.architecture": "clip", "clip.vision.projection_dim": 32,
    }).read_bytes()
    fields = dict(
        id="tiny", name="Tiny 1B", maker="Us", about="صغير", license="MIT", license_url="https://example.com",
        memory=2 * GB, active=GB, model=file("m", model), projector=file("eye", eye) if projector else None,
    )
    return CatalogModel(**{**fields, **changes})


@pytest.fixture
def models(tmp_path):
    added = []
    manager = downloads.ModelDownloads(tmp_path / "models", lambda: added.append(1))
    manager.waits = (0, 0)
    manager.added = added
    yield manager
    manager.pause()


def finish(manager):
    manager._thread.join(20)
    assert not manager.active
    return manager.job


def test_a_model_and_its_eyes_arrive_and_can_be_used(site, tmp_path, models):
    model = offer(site, tmp_path, projector=True)
    models.download(model)
    job = finish(models)
    assert (job.state, job.done, models.added) == ("done", model.size, [1])
    [found] = ModelFolder(models.models_dir).models()
    assert found.id == model.model_id and found.capabilities == ["chat", "vision"]
    assert not list(models.models_dir.rglob("*.part"))


def test_a_cut_connection_goes_on_from_where_it_stopped(site, tmp_path, models):
    model = offer(site, tmp_path)
    site.cuts = [1000, 0, 5000]
    models.download(model)
    assert finish(models).state == "done"
    assert site.ranges == [None, "bytes=1000-", "bytes=1000-", "bytes=6000-"]


def test_a_site_that_cannot_resume_still_works(site, tmp_path, models):
    site.cuts, site.can_resume = [1000], False
    models.download(offer(site, tmp_path))
    assert finish(models).state == "done"


def test_a_download_goes_on_after_darllm_was_closed(site, tmp_path, models):
    model = offer(site, tmp_path)
    site.cuts, site.hold = [70_000], threading.Event()
    models.download(model)
    deadline = time.monotonic() + 10
    while models.job.done < 70_000 and time.monotonic() < deadline:
        time.sleep(0.01)
    with pytest.raises(ModelBusy):
        models.download(model)
    site.hold.set()
    models.pause()
    site.hold = None
    assert models.job.state == "paused"
    assert catalogs.downloaded(models.models_dir, model) == 70_000
    assert ModelFolder(models.models_dir).models() == []
    later = downloads.ModelDownloads(models.models_dir, lambda: None)
    later.download(model)
    assert later.job.total == model.size
    assert finish(later).state == "done" and site.ranges[-1] == "bytes=70000-"


def test_no_connection_is_reported_and_keeps_the_part(site, tmp_path, models):
    model = offer(site, tmp_path)
    site.cuts = [1000, 0, 0, 0]
    models.download(model)
    job = finish(models)
    assert (job.state, job.error) == ("failed", "offline")
    assert catalogs.downloaded(models.models_dir, model) == 1000


@pytest.mark.parametrize("status, error", [(404, "download_refused"), (503, "download_refused")])
def test_a_site_that_refuses(site, tmp_path, models, status, error):
    site.refuse = status
    models.download(offer(site, tmp_path))
    assert finish(models).error == error
    assert len(site.ranges) == (1 if status == 404 else 3)


def test_a_file_that_is_not_the_listed_one_is_deleted(site, tmp_path, models):
    model = offer(site, tmp_path)
    site.files["/m"] = b"x" * model.model.size
    models.download(model)
    job = finish(models)
    assert (job.error, job.done) == ("download_damaged", 0)
    assert catalogs.downloaded(models.models_dir, model) == 0


def test_a_full_disk_is_noticed_before_and_during(site, tmp_path, models, monkeypatch):
    model = offer(site, tmp_path)
    monkeypatch.setattr(downloads.shutil, "disk_usage", lambda _: type("Usage", (), {"free": GB}))
    with pytest.raises(DiskFull):
        models.download(model)
    monkeypatch.undo()

    def full(*_):
        raise downloads._DiskError(28, "No space left on device")

    monkeypatch.setattr(downloads, "_write", full)
    models.download(model)
    assert finish(models).error == "disk_full"
    assert len(site.ranges) == 1


def test_an_unfinished_download_can_be_discarded(site, tmp_path, models):
    model = offer(site, tmp_path)
    site.cuts = [1000, 0, 0, 0]
    models.download(model)
    finish(models)
    models.discard(model)
    assert models.job is None and list(models.models_dir.iterdir()) == []
    models.download(model)
    finish(models)
    with pytest.raises(ModelBusy):  # A whole model is not thrown away by this button.
        models.discard(model)


def test_a_redirect_must_stay_on_https(tmp_path):
    request = downloads.urllib.request.Request("https://a.example/m")
    with pytest.raises(downloads.urllib.error.HTTPError):
        downloads._HttpsOnly().redirect_request(request, None, 302, "", {}, "http://a.example/m")


# The user's own files


@pytest.mark.parametrize("same_disk", [True, False])
def test_an_own_file_is_added_and_the_original_stays(tmp_path, models, monkeypatch, same_disk):
    if not same_disk:
        monkeypatch.setattr(downloads.os, "link", lambda *_: (_ for _ in ()).throw(OSError("another disk")))
    source = tiny_model(tmp_path / "mine" / "My model.gguf")
    for _ in range(2):
        models.add([source])
        assert finish(models).state == "done"
    assert [m.id for m in ModelFolder(models.models_dir).models()] == [
        "gguf:My model/My model", "gguf:My model 2/My model",
    ]
    assert source.is_file()
    assert os.path.samefile(source, models.models_dir / "My model" / "My model.gguf") == same_disk


def test_files_that_are_not_one_whole_model_are_refused(tmp_path, models):
    a, b = tiny_model(tmp_path / "a.gguf"), tiny_model(tmp_path / "b.gguf")
    part = tiny_model(tmp_path / "c-00001-of-00002.gguf")
    text, broken = tmp_path / "x.txt", tmp_path / "x.gguf"
    text.write_text("x")
    broken.write_text("x")
    inside = tiny_model(models.models_dir / "in.gguf")
    for paths in ([a, b], [part], [text], [broken], [a, broken], [inside]):
        with pytest.raises(NotAModel):
            models.add(paths)
    assert not models.active


# What suits a device


def sized(memory, active=None):
    file = CatalogFile("https://x", 1, "0" * 64)
    return CatalogModel("m", "M", "", "", "", "", int(memory * GB), int((active or memory) * GB), file)


def test_what_suits_a_device():
    assert fit(sized(7), 16 * GB, 12 * GB).read == 0
    assert fit(sized(7), 16 * GB, 12 * GB).fast
    assert not fit(sized(7), 16 * GB, 0).fast
    assert fit(sized(11), 16 * GB, 0) is None  # Dense and on the processor: too slow to use.
    assert fit(sized(11), 16 * GB, 8 * GB)  # A part of it is on the card.
    assert fit(sized(11, active=1.5), 16 * GB, 0).fast  # A mixture of experts reads little.
    assert fit(sized(11, active=1.5), 8 * GB, 0) is None
    small, big = catalogs.Fit(False, 2), catalogs.Fit(False, 6)
    assert best({"big": big, "small": small}) == "small"
    assert best({"big": big, "fast": catalogs.Fit(True, 0)}) == "fast"
    assert best({}) is None


def test_the_engine_says_which_card_counts(monkeypatch):
    listed = (
        "Available devices:\r\n"
        "  Vulkan0: AMD Radeon(TM) Graphics (16200 MiB, 15800 MiB free)\r\n"
        "  Vulkan1: NVIDIA GeForce RTX 3060 (12288 MiB, 11500 MiB free)\r\n"
    )
    monkeypatch.setattr(device_specs.subprocess, "run", lambda *a, **k: type("R", (), {"stdout": listed.encode()}))
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(device_specs, "_own_memory", lambda: {
        "AMD Radeon(TM) Graphics": 512 * 1024**2, "NVIDIA GeForce RTX 3060": 12 * 1024**3,
    })
    specs = device_specs.read_specs(Path("engine"))
    assert (specs.gpu, specs.gpu_memory) == ("NVIDIA GeForce RTX 3060", 12 * 1024**3)
    listed = "Available devices:\n  (none)\n"
    assert device_specs.read_specs(Path("engine")).gpu is None


# The list itself


def test_the_built_in_list_is_whole():
    models = catalogs.load_catalog()
    assert 5 <= len(models) <= 12
    for model in models:
        assert model.memory > model.size and model.active <= model.size
        assert model.license in {"Apache 2.0", "MIT"}
        # A fixed version: the file behind the address can never change.
        assert all(re.search(r"/resolve/[0-9a-f]{40}/", file.url) for _, file in model.files)


@pytest.mark.parametrize("change", [
    {"id": "../x"}, {"name": "a/b"}, {"name": "CON\\x"}, {"memory": 0}, {"about": ""}, {"license_url": "http://x"},
    {"model": {"url": "http://x", "size": 1, "sha256": "0" * 64}},
    {"model": {"url": "https://x", "size": 1, "sha256": "0"}},
    {"model": {"url": "https://x", "size": "1", "sha256": "0" * 64}},
    {"model": None},
])
def test_a_bad_list_is_refused(change):
    raw = {
        "id": "a", "name": "A", "maker": "x", "about": "x", "license": "MIT", "license_url": "https://x",
        "memory": 2, "active": 1, "model": {"url": "https://x", "size": 1, "sha256": "0" * 64},
    }
    assert parse_catalog(json.dumps({"version": 1, "models": [raw]}))
    with pytest.raises(catalogs.InvalidCatalog):
        parse_catalog(json.dumps({"version": 1, "models": [{**raw, **change}]}))


@pytest.mark.parametrize("url", ["http://x/list.json", "https://127.0.0.1:1/list.json"])
def test_a_list_that_cannot_be_reached_falls_back(monkeypatch, url):
    monkeypatch.setenv("DARLLM_CATALOG_URL", url)
    assert catalogs.load_catalog()


def test_without_the_specs_the_heavy_ones_come_last(tmp_path):
    offers = ModelOffers(tmp_path / "models", tmp_path / "engine", tmp_path, lambda: None)
    offers.allow(False)
    shown = offers.listing(set())["models"]
    assert not shown[0]["heavy"]
    assert [m["heavy"] for m in shown] == sorted(m["heavy"] for m in shown)
    assert {m["id"] for m in shown if m["heavy"]} == {"qwen3.6-27b", "qwen3.6-35b-a3b", "gemma-4-26b-a4b"}


def test_one_that_is_here_but_too_big_for_this_device_says_so(api, site, tmp_path):
    huge = api.app.model_offers._catalog[0]
    call(api, "allow_device_specs", allowed=True)
    place = tmp_path / "models" / "huge"
    place.mkdir(parents=True)
    tiny_model(place / f"{huge.name}.gguf")
    listing = call(api, "model_list")
    assert [(m["id"], m["heavy"]) for m in listing["models"]] == [("tiny", False), ("huge", True)]


# Through Core


@pytest.fixture
def api(tmp_path, monkeypatch, site):
    monkeypatch.setenv("DARLLM_MODELS_DIR", str(tmp_path / "models"))
    monkeypatch.setenv("DARLLM_LOCAL_RUNTIME_URL", "http://127.0.0.1:1")
    # The library only lists models where the engine is installed.
    engine = tmp_path / "engines" / "llama.cpp" / ("llama-server.exe" if sys.platform == "win32" else "llama-server")
    engine.parent.mkdir(parents=True)
    engine.write_text("")
    monkeypatch.setenv("DARLLM_ENGINES_DIR", str(tmp_path / "engines"))
    api = CoreAPI(CORE, data_dir=tmp_path / "data")
    offers = api.app.model_offers
    offers._catalog = [offer(site, tmp_path, id="huge", memory=900 * GB), offer(site, tmp_path, projector=True)]
    api.reads = []

    def read(_):
        api.reads.append(1)
        return DeviceSpecs(16 * GB, "Card", 8 * GB)

    monkeypatch.setattr("app.core.model_offers.read_specs", read)
    api.start()
    yield api
    api.shutdown()


def call(api, method, **params):
    return api.dispatch({"method": method, "params": params})


def test_the_device_is_read_only_with_permission(api):
    listing = call(api, "model_list")
    assert (listing["allowed"], listing["device"], api.reads) == (None, None, [])
    call(api, "allow_device_specs", allowed=False)
    listing = call(api, "model_list")
    assert listing["allowed"] is False and not api.reads
    assert [(m["id"], m["fast"], m["best"]) for m in listing["models"]] == [("tiny", None, False), ("huge", None, False)]
    assert [(m["memory"], m["heavy"]) for m in listing["models"]] == [(2 * GB, False), (900 * GB, True)]
    call(api, "allow_device_specs", allowed=True)
    listing = call(api, "model_list")
    call(api, "model_list")
    assert listing["device"] == {"ram": 16 * GB, "gpu": "Card", "gpu_memory": 8 * GB} and api.reads == [1]
    assert [(m["id"], m["fast"], m["best"]) for m in listing["models"]] == [("tiny", True, True)]
    assert listing["too_big"] == 1


def test_download_use_and_remove(api, tmp_path):
    call(api, "allow_device_specs", allowed=True)
    call(api, "download_model", model_id="tiny")
    finish(api.app.model_offers.downloads)
    assert call(api, "model_job")["job"]["state"] == "done"
    [item] = call(api, "model_list")["models"]
    assert item["model_id"] == "gguf:tiny/Tiny 1B"
    call(api, "set_main_model", model_id=item["model_id"])
    assert call(api, "engine_status") == {"state": "ready", "model": "Tiny 1B"}
    call(api, "remove_model_file", model_id=item["model_id"])
    assert list((tmp_path / "models").iterdir()) == []
    assert call(api, "model_list")["models"][0]["model_id"] is None
    assert call(api, "engine_status")["state"] == "no_model"


def test_wrong_requests_are_explained(api, tmp_path):
    def refused(method, **params):
        with pytest.raises(Exception) as error:
            call(api, method, **params)
        return failure(error.value)[1]["code"]

    assert refused("download_model", model_id="unknown") == "not_found"
    assert refused("download_model") == "invalid_request"
    assert refused("allow_device_specs", allowed="yes") == "invalid_request"
    assert refused("add_model_files", paths=[]) == "invalid_request"
    assert refused("add_model_files", paths=[str(tmp_path / "none.gguf")]) == "not_found"
    (tmp_path / "x.gguf").write_text("x")
    assert refused("add_model_files", paths=[str(tmp_path / "x.gguf")]) == "not_a_model"
    assert failure(DiskFull("x"))[1]["code"] == "disk_full" and failure(ModelBusy("x"))[0] == 409


def test_two_files_with_one_name_never_touch_the_originals(tmp_path, models, monkeypatch):
    first, second = tiny_model(tmp_path / "x" / "Same.gguf"), tiny_model(tmp_path / "y" / "same.gguf")
    second.write_bytes(second.read_bytes() + b"other")
    before = first.read_bytes(), second.read_bytes()
    with pytest.raises(NotAModel):
        models.add([first, second])
    # Even if they got that far: a copy is never written over a link to the user's file.
    models.job = downloads.Job("Same", "add", 1)
    twin = first.parent.with_name("z") / "Same.gguf"
    twin.parent.mkdir()
    twin.write_bytes(before[1])
    with pytest.raises(FileExistsError):
        models._add([first, twin], models.models_dir / "Same")
    assert (first.read_bytes(), second.read_bytes()) == before


def test_downloads_at_the_same_time_share_the_free_space(site, tmp_path, models, monkeypatch):
    other = downloads.ModelDownloads(tmp_path / "other", lambda: None)
    big = offer(site, tmp_path)
    room = big.size + downloads._SPARE + 10
    monkeypatch.setattr(downloads.shutil, "disk_usage", lambda _: type("Usage", (), {"free": room}))
    site.hold, site.cuts = threading.Event(), [10]
    models.download(big)
    with pytest.raises(DiskFull):
        other.download(big)
    site.hold.set()
    finish(models)
    site.hold = None
    other.download(big)  # The first one is over, so its room is no longer promised.
    assert finish(other).state == "done"
