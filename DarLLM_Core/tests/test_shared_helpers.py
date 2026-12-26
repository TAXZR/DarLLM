"""The parts that several modules share, each tried by itself."""
import logging

from app.core.logging_config import _SafeRotatingFileHandler
from app.core.model_system.runtime_registry import RuntimeRegistry
from app.core.models import AIRequest, ModelInfo


def test_a_log_that_cannot_be_written_says_so_on_a_line_of_its_own(tmp_path, capsys):
    handler = _SafeRotatingFileHandler(tmp_path / "x.log", delay=True)
    handler.handleError(logging.makeLogRecord({}))
    assert capsys.readouterr().err == "DarLLM logging handler failure\n"


def test_the_engines_get_the_context_then_the_conversation():
    history = [{"role": "user", "content": "a"}, {"role": "assistant", "content": ""}, "broken", {"role": "assistant", "content": "b"}]
    request = AIRequest("c", metadata={"chat_messages": history, "system_context": " s "})
    assert request.turns() == [
        {"role": "system", "content": "s"}, {"role": "user", "content": "a"}, {"role": "assistant", "content": "b"},
    ]
    assert AIRequest("c").turns() == [{"role": "user", "content": "c"}]


def test_a_broken_runtime_does_not_hide_one_that_works():
    class Runtime:
        def __init__(self, runtime_id, answer):
            self.runtime_id, self.answer = runtime_id, answer

        def can_handle(self, model):
            if self.answer is None:
                raise OSError("broken")
            return self.answer

    registry = RuntimeRegistry()
    works = Runtime("works", True)
    for runtime in (Runtime("broken", None), Runtime("other", False), works):
        registry.register(runtime)
    assert registry.select(ModelInfo("m", "M", "p", "chat", runtime="broken")) is works
