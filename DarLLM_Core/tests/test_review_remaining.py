"""Regressions for the medium and low findings of both code reviews."""

import json
import zipfile
from datetime import datetime
from types import SimpleNamespace

import pytest

from app.core import store_recovery
from app.core.agent_plan import AgentPlan
from app.core.agent_service import AgentService
from app.core.automation import AutomationManager
from app.core.automation_scheduler import AutomationScheduler
from app.core.file_search import FileSearchEngine
from app.core.memory import MemoryManager, MemoryTooLong
from app.core.model_system.package_manager import ModelPackageManager, UnsupportedModelFormat
from app.core.model_system.package_validator import ModelPackageValidator
from app.core_service.server import failure
from app.skills.builtin.calculator import run as calculate

GGUF = b"GGUF" + (3).to_bytes(4, "little") + (1).to_bytes(8, "little") * 2 + b"\x00" * (1024 * 1024)


def test_a_long_step_result_does_not_stop_the_agent(tmp_path):
    service = AgentService()
    store = service.configure_checkpoints(tmp_path)
    plan = service.prepare_plan({"steps": [{"id": "read", "action": "tool", "target": "pdf"}]})
    book = "ص" * 300_000
    done = service.execute(plan, {"tool:pdf": lambda **_: book, "tool": lambda *a, **k: book})
    assert done.steps[0].result == book
    task_id = done.metadata["task_id"]
    saved = store.load(task_id)
    assert saved["metadata"]["results_shortened"] is True
    assert len(saved["steps"][0]["result"]) < 3_000
    # Going on from half a result would give a wrong answer.
    with pytest.raises(ValueError, match="shortened"):
        service.resume(task_id)


def test_a_small_checkpoint_keeps_its_results(tmp_path):
    service = AgentService()
    service.configure_checkpoints(tmp_path)
    plan = service.prepare_plan({"steps": [{"id": "a", "action": "tool", "target": "x"}]})
    plan.steps[0].result = "short"
    task_id = service.save_checkpoint(plan)
    assert isinstance(service.resume(task_id), AgentPlan)


@pytest.mark.parametrize("fails", [False, True])
def test_an_automation_keeps_its_answer_or_its_error(tmp_path, fails):
    manager = AutomationManager(tmp_path)
    item = manager.create("News", "sum it up", 60)

    def runner(_item):
        if fails:
            raise RuntimeError("no model")
        return SimpleNamespace(text="الملخص")

    AutomationScheduler(manager, runner).tick(datetime.fromisoformat(item["next_run_at"]).timestamp() + 1)
    saved = manager.get(item["id"])
    assert (saved["last_result"], saved["last_error"]) == (("", "no model") if fails else ("الملخص", ""))


@pytest.mark.parametrize("name", ["model.onnx", "model.safetensors", "model.bin", "model.pt"])
def test_a_model_no_engine_can_run_is_refused_before_copying(tmp_path, name):
    source = tmp_path / name
    source.write_bytes(b"\x08" + b"\x00" * 7 + b"{}" + b"\x00" * 2048)
    packed = tmp_path / "packed.zip"
    with zipfile.ZipFile(packed, "w") as archive:
        archive.write(source, name)
    manager = ModelPackageManager(tmp_path / "home")
    for path in (source, packed):
        with pytest.raises(UnsupportedModelFormat) as error:
            manager.add_model_file(path)
        assert failure(error.value)[1]["code"] == "unsupported_model"
    assert not manager.packages
    assert not [p for p in (tmp_path / "home").rglob("*") if p.suffix == ".zip"]


def test_an_installed_model_is_kept_once_and_the_users_file_stays(tmp_path):
    source = tmp_path / "tiny.gguf"
    source.write_bytes(GGUF)
    manager = ModelPackageManager(tmp_path / "home")
    manager.set_runtime_validator(lambda _id: None)
    record = manager.add_model_file(source)
    with zipfile.ZipFile(record["archive"]) as archive:
        assert archive.infolist()[0].compress_type == zipfile.ZIP_STORED
    manager.install(record["id"])
    copies = [p for p in (tmp_path / "home").rglob("*") if p.is_file() and p.stat().st_size > 1_000_000]
    assert [p.suffix for p in copies] == [".gguf"]
    assert source.read_bytes() == GGUF
    # Nothing that follows needs the archive.
    assert manager.install(record["id"])["installed"]
    assert manager.add_model_file(source)["already_exists"]
    manager.remove(record["id"])
    assert not copies[0].exists()


def test_sizes_are_checked_before_anything_is_unpacked(tmp_path, monkeypatch):
    archive = tmp_path / "bomb.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as target:
        target.writestr("model.gguf", b"\x00" * 100_000)
    monkeypatch.setattr(ModelPackageValidator, "MAX_UNCOMPRESSED_BYTES", 1000)
    monkeypatch.setattr(zipfile.ZipFile, "testzip", lambda _self: pytest.fail("read before the check"))
    with pytest.raises(ValueError, match="safety limit"):
        ModelPackageValidator().validate_archive(archive)


def test_memory_is_saved_whole_or_refused(tmp_path):
    memory = MemoryManager(tmp_path)
    notes = "\n".join(f"ملاحظة رقم {n}" for n in range(60))
    memory.save("Sara", "", "", "", notes)
    assert MemoryManager(tmp_path).get()["profile"]["notes"] == notes
    context = memory.prompt_context()
    assert "Sara" in context and "ملاحظة رقم 0" in context and "ملاحظة رقم 59" in context
    with pytest.raises(MemoryTooLong) as error:
        memory.save("Other", "", "", "", "x" * 4001)
    assert failure(error.value) == (413, {"code": "memory_too_long", "error": str(error.value)})
    assert memory.get()["profile"]["name"] == "Sara"


def test_search_ranks_every_file_before_it_cuts(tmp_path):
    for n in range(30):
        (tmp_path / f"a{n:02}.txt").write_text("the budget is here", encoding="utf-8")
    (tmp_path / "z-budget.txt").write_text("budget", encoding="utf-8")
    (tmp_path / "budget.png").write_bytes(b"not read")
    (tmp_path / "index.json").write_text(json.dumps({"files": ["budget"]}), encoding="utf-8")
    found = [item["name"] for item in FileSearchEngine().search("budget", tmp_path, max_results=5)]
    assert found[0] == "z-budget.txt"
    everything = [item["name"] for item in FileSearchEngine().search("budget", tmp_path, max_results=100)]
    assert "budget.png" in everything and "index.json" not in everything
    assert len(everything) == 32


def test_search_that_runs_out_of_time_still_gives_name_matches(tmp_path, monkeypatch):
    monkeypatch.setattr(FileSearchEngine, "CONTENT_SECONDS", -1.0)
    (tmp_path / "budget.txt").write_text("x", encoding="utf-8")
    (tmp_path / "other.txt").write_text("budget", encoding="utf-8")
    assert [item["name"] for item in FileSearchEngine().search("budget", tmp_path)] == ["budget.txt"]


def test_the_calculator_refuses_a_result_that_is_not_real():
    with pytest.raises(ValueError, match="real number"):
        calculate({}, {"expression": "(-8) ** 0.5"})
    assert calculate({}, {"expression": "2 ** 10"}) == "1024"


def test_a_file_that_is_busy_for_a_moment_is_still_saved(tmp_path, monkeypatch):
    target = tmp_path / "store.json"
    target.write_text("old", encoding="utf-8")
    real, tries = type(target).replace, []

    def replace(self, other):
        tries.append(1)
        if len(tries) < 3:
            raise PermissionError("in use")
        return real(self, other)

    monkeypatch.setattr(type(target), "replace", replace)
    monkeypatch.setattr(store_recovery.time, "sleep", lambda _s: None)
    store_recovery.atomic_write_text(target, "new")
    assert target.read_text(encoding="utf-8") == "new"
    assert [p.name for p in tmp_path.iterdir()] == ["store.json"]
