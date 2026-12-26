import json

import pytest

from app.core.agent_plan import AgentPlan, PlanStep
from app.core.agent_service import AgentService
from app.core.conversations import ConversationManager
from app.core.file_search import FileSearchEngine
from app.core.memory import MemoryManager
from app.core.pdf_engine import PDFEngine
from app.skills.builtin.file_ingest import run as ingest_file
from app.core.task_checkpoint import TaskCheckpointStore


def test_conversation_window_has_message_character_and_byte_budget(tmp_path):
    manager = ConversationManager(tmp_path)
    manager.new_conversation()
    for _ in range(40):
        manager.add_message("user", "u" * 2000)
        manager.add_message("assistant", "a" * 3000)
    messages = manager.chat_messages("current")
    assert len(messages) <= manager.MAX_CONTEXT_MESSAGES + 1
    assert sum(len(item["content"]) for item in messages) <= manager.MAX_CONTEXT_CHARS + manager.MAX_MESSAGE_CHARS
    assert sum(len(item["content"].encode("utf-8")) for item in messages) <= manager.MAX_CONTEXT_BYTES + (manager.MAX_MESSAGE_CHARS * 4)


def test_memory_prompt_context_is_bounded(tmp_path):
    memory = MemoryManager(tmp_path)
    # Older versions could store more than can be saved now.
    memory._data["profile"] = dict.fromkeys(memory._data["profile"], "x" * 10_000)
    assert len(memory.prompt_context()) <= memory.MAX_PROMPT_CONTEXT_CHARS


def test_task_checkpoint_round_trip(tmp_path):
    store = TaskCheckpointStore(tmp_path)
    plan = AgentPlan("goal", [PlanStep("a", "tool", target="x")])
    plan.steps[0].status = plan.steps[0].status.SUCCEEDED
    plan.steps[0].attempts = 2
    plan.steps[0].result = {"ok": True}
    task_id = store.save(plan.as_dict())
    restored = AgentPlan.from_dict(store.load(task_id) or {})
    assert restored.goal == "goal"
    assert restored.metadata["task_id"] == task_id
    assert restored.steps[0].status.value == "succeeded"
    assert restored.steps[0].attempts == 2
    assert restored.steps[0].result == {"ok": True}


def test_agent_service_persists_execution_checkpoint(tmp_path):
    service = AgentService(max_steps=2)
    service.configure_checkpoints(tmp_path)
    plan = service.prepare_plan({"steps": [{"id": "a", "action": "tool", "target": "x"}]})
    service.execute(plan, {"tool": lambda target, **_: "ok"})
    task_id = plan.metadata.get("task_id")
    assert task_id
    assert service.resume(task_id) is not None


def test_direct_engines_enforce_workspace_policy(tmp_path):
    workspace = tmp_path / "data" / "workspace"
    workspace.mkdir(parents=True)
    outside = tmp_path / "outside.pdf"
    outside.write_bytes(b"%PDF-1.4")
    with pytest.raises(PermissionError):
        PDFEngine(tmp_path).inspect(outside)
    with pytest.raises(PermissionError):
        FileSearchEngine(base_dir=tmp_path).search("outside", tmp_path)


def test_file_ingest_rejects_paths_outside_managed_workspace(tmp_path):
    workspace = tmp_path / "data" / "workspace"
    workspace.mkdir(parents=True)
    outside = tmp_path / "private.txt"
    outside.write_text("secret", encoding="utf-8")
    traversal = workspace / ".." / ".." / "private.txt"

    with pytest.raises(PermissionError, match="managed workspace"):
        ingest_file({"data_dir": tmp_path}, {"path": str(traversal)})

    link = workspace / "linked.txt"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        return
    with pytest.raises(PermissionError, match="managed workspace"):
        ingest_file({"data_dir": tmp_path}, {"path": str(link)})


def test_corrupt_task_checkpoint_is_preserved_and_reported(tmp_path):
    store = TaskCheckpointStore(tmp_path)
    store.path.write_text("{invalid", encoding="utf-8")

    with pytest.raises(RuntimeError, match="existing data was preserved"):
        store.save({"goal": "new task", "steps": [], "metadata": {}})

    assert store.path.read_text(encoding="utf-8") == "{invalid"


def test_corrupt_conversation_store_is_backed_up_before_recovery(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    store_path = data_dir / "conversations.json"
    store_path.write_text("{invalid", encoding="utf-8")

    ConversationManager(tmp_path)

    backups = list(data_dir.glob("conversations.corrupt-*.json"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{invalid"
    assert json.loads(store_path.read_text(encoding="utf-8"))["conversations"] == []


def test_conversation_messages_can_target_an_id_without_changing_global_current(tmp_path):
    manager = ConversationManager(tmp_path)
    first = manager.new_conversation()
    second = manager.new_conversation()
    manager.add_message("assistant", "first marker", first)
    manager.add_message("user", "first reply", first)

    assert manager.current_id() == second
    assert manager.history(first) == [
        {"role": "assistant", "content": "first marker"},
        {"role": "user", "content": "first reply"},
    ]
    assert manager.history(second) == []
    context = manager.chat_messages("next", first)
    assert context[0]["content"] == "first marker"
    assert context[-1] == {"role": "user", "content": "next"}
