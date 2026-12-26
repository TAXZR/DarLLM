"""What the review before the first public release found: files after a power cut, and what a deletion leaves."""
from __future__ import annotations

import json
import os

import pytest

from app.core import store_recovery
from app.core.conversations import ConversationManager
from app.core.file_reader import FileReader
from app.core.model_system.registry import ModelRegistry
from app.core.models import ModelInfo
from app.core.ocr import Ocr
from app.core.pdf_engine import PDFEngine
from app.core.task_checkpoint import TaskCheckpointStore
from app.core.turn import Turn


def test_a_store_is_on_the_disk_before_it_gets_its_name(tmp_path, monkeypatch):
    path, seen = tmp_path / "a.json", []
    path.write_text("old", encoding="utf-8")
    real = os.fsync
    monkeypatch.setattr(store_recovery.os, "fsync", lambda number: seen.append(path.read_text(encoding="utf-8")) or real(number))
    store_recovery.atomic_write_text(path, "new")
    assert seen == ["old"] and path.read_text(encoding="utf-8") == "new"
    assert os.listdir(tmp_path) == ["a.json"]


@pytest.mark.parametrize("damage", ["", "\0" * 40, "{", None])
def test_conversations_come_back_after_a_power_cut(tmp_path, damage):
    book = ConversationManager(tmp_path)
    chat = book.new_conversation()
    book.add_message("user", "مهم", chat)
    if damage is None:
        book.store_path.unlink()
    else:
        book.store_path.write_text(damage, encoding="utf-8")
    assert ConversationManager(tmp_path).history(chat) == [{"role": "user", "content": "مهم"}]
    assert ConversationManager(tmp_path).history(chat)  # It was put back, not only read.
    assert len(list(book.data_dir.glob("conversations.corrupt-*.json"))) == (damage is not None)


def test_a_deleted_conversation_is_not_in_the_second_copy(tmp_path):
    book = ConversationManager(tmp_path)
    chat = book.new_conversation()
    book.add_message("user", "سري", chat)
    copy = store_recovery.second_copy(book.store_path)
    before = copy.read_bytes()
    book.delete(chat)
    assert "سري" not in copy.read_text(encoding="utf-8")
    # The power went between the two writes.
    copy.write_bytes(before)
    ConversationManager(tmp_path)
    assert "سري" not in copy.read_text(encoding="utf-8")


def test_a_copy_that_cannot_be_written_does_not_stay_old(tmp_path, monkeypatch):
    path = tmp_path / "a.json"
    store_recovery.write_with_copy(path, "1")
    real = store_recovery.atomic_write_text

    def write(target, text):
        if target != path:
            raise OSError("full")
        real(target, text)

    monkeypatch.setattr(store_recovery, "atomic_write_text", write)
    store_recovery.write_with_copy(path, "2")
    assert path.read_text(encoding="utf-8") == "2" and not store_recovery.second_copy(path).exists()


def test_the_steps_of_a_deleted_conversation_go_with_it(tmp_path):
    store = TaskCheckpointStore(tmp_path)
    ids = [store.save({"goal": name, "metadata": about}) for name, about in
           (("one", {"conversation_id": "1"}), ("two", {"conversation_id": "2"}), ("older", {}))]
    store.remove_conversation("1")
    assert [store.load(item) is not None for item in ids] == [False, True, False]


def test_every_kept_text_of_a_deleted_file_goes(tmp_path):
    folder = tmp_path / "data" / "file_text"
    folder.mkdir(parents=True)
    (folder / f"{'a' * 64}.txt").write_text("من قبل", encoding="utf-8")
    reader = FileReader(tmp_path, PDFEngine(), Ocr(tmp_path))
    assert list(folder.iterdir()) == []
    path, other = tmp_path / "a.txt", tmp_path / "b.txt"
    other.write_text("ثاني", encoding="utf-8")
    for text in ("أول", "أول وزيادة"):
        path.write_text(text, encoding="utf-8")
        reader.read(path, Turn())
    reader.read(other, Turn())
    assert len(list(folder.iterdir())) == 3
    reader.forget(path)
    assert [item.read_text(encoding="utf-8") for item in folder.iterdir()] == ["ثاني"]


def test_what_a_newer_version_wrote_about_a_model_stays(tmp_path):
    registry = ModelRegistry(tmp_path)
    registry.register(ModelInfo("m", "M", "p", "chat"))
    stored = json.loads(registry.path.read_text(encoding="utf-8"))
    stored["m"]["from_later"] = [1]
    registry.path.write_text(json.dumps(stored), encoding="utf-8")
    again = ModelRegistry(tmp_path)
    assert again.get("m").name == "M"
    again.register(ModelInfo("n", "N", "p", "chat"))
    assert json.loads(registry.path.read_text(encoding="utf-8"))["m"]["from_later"] == [1]


def test_times_name_their_zone(tmp_path):
    book = ConversationManager(tmp_path)
    chat = book.new_conversation()
    assert book.get_conversation(chat)["updated_at"].endswith("+00:00")
