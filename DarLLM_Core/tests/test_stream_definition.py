import ast
import inspect
from types import SimpleNamespace

from app.core.brain import MainAI
from app.core.models import AIRequest


def test_stream_is_declared_once():
    tree = ast.parse(inspect.getsource(MainAI))
    definitions = [node for node in tree.body[0].body if isinstance(node, ast.FunctionDef) and node.name == "stream"]
    assert len(definitions) == 1


def test_visible_chunks_arrive_before_provider_finishes():
    events = []

    def chunks(request, model_id):
        assert request.metadata["base_prompt_applied"]
        yield "أهلًا"
        events.append("second")
        yield " بك"

    brain = object.__new__(MainAI)
    brain.resolve_main_model = lambda: "synthetic"
    brain.prepare_request = lambda req: req
    brain.model_manager = SimpleNamespace(get=lambda _: SimpleNamespace(capabilities=["chat"]))
    brain.router = SimpleNamespace(run_stream=chunks)
    stream = brain.stream(AIRequest(message="hello"))
    assert next(stream) == "أهلًا"
    assert events == []
    assert list(stream) == [" بك"]
    assert events == ["second"]


def test_ordinary_json_progresses_before_next_chunk():
    events = []
    def chunks(*_):
        yield '{"message":"visible",'
        events.append("continued")
        yield '"type":"notice"}'
    brain = object.__new__(MainAI)
    brain.resolve_main_model = lambda: "synthetic"
    brain.prepare_request = lambda req: req
    brain.model_manager = SimpleNamespace(get=lambda _: SimpleNamespace(capabilities=["chat"], provider="test"))
    brain.router = SimpleNamespace(run_stream=chunks)
    stream = brain.stream(AIRequest(message="json"))
    assert next(stream) == '{"message":"visible",'
    assert not events
    assert "".join(stream) == '"type":"notice"}'
