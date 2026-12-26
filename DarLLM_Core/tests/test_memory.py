from app.core.memory import MemoryManager


def test_memory_save_is_explicit(tmp_path):
    memory = MemoryManager(tmp_path)
    memory.save("Sara", "University", "CS", "Arabic", "Note", enabled=True)
    loaded = MemoryManager(tmp_path)
    assert loaded.get()["profile"]["major"] == "CS"


def test_memory_disabled_returns_empty_prompt_context(tmp_path):
    memory = MemoryManager(tmp_path)
    memory.save("Sara", "University", "CS", "Arabic", "Private", enabled=False)
    assert memory.prompt_context() == ""
