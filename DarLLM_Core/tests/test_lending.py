"""A phone borrows the model, and gets nothing else of this computer."""
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from app.core.errors import CloudModel, ModelBusy
from app.core.models import ModelInfo
from app.core.turn import Turn, turn_of
from app.core_service.server import CoreAPI, CoreAPIRequestError, CoreHTTPServer

CORE = Path(__file__).resolve().parents[1]
QUESTION = [{"role": "system", "content": "Be kind."}, {"role": "user", "content": "هلا"}]


class Provider:
    def __init__(self):
        self.seen = []

    def health(self):
        return True

    def generate_stream(self, request, model_id):
        self.seen.append(request)
        turn = turn_of(request.metadata)
        yield "يا "
        turn.cut = True
        yield "هلا"


@pytest.fixture
def lent(tmp_path, monkeypatch):
    api = CoreAPI(CORE, data_dir=tmp_path)
    provider = Provider()
    manager = api.app.model_manager
    manager.models["m"] = ModelInfo(
        id="m", name="Qwen • Local", provider="p", kind="local", status="idle", capabilities=["chat"],
        metadata={"maker": "Alibaba", "context_window": 8192},
    )
    monkeypatch.setattr(manager, "provider_for", lambda _: provider)
    monkeypatch.setattr(manager, "status", lambda _: "idle")
    monkeypatch.setattr(api.app, "ensure_chat_model", lambda: "m")
    return api, provider


def ask(api, **params):
    return api.dispatch({"method": "lend_stream", "params": {"messages": QUESTION, **params}})


def test_the_phone_gets_an_answer_and_nothing_is_kept(lent):
    api, provider = lent
    before = {path: path.read_bytes() for path in api.data_dir.rglob("*") if path.is_file()}
    stream = ask(api, sampling={"temperature": 0.7, "max_tokens": 80})
    assert "".join(stream) == "يا هلا" and stream.turn.cut
    request = provider.seen[0]
    assert request.metadata["chat_messages"] == QUESTION[1:]
    # Its own instructions and what the model is, and not those of the computer, its tools or its memory.
    assert request.metadata["system_context"].startswith("Be kind.\n\nThe model behind you is Qwen from Alibaba")
    assert "deleg" not in request.metadata["system_context"].lower()
    assert request.metadata["sampling"] == {"temperature": 0.7, "max_tokens": 80}
    assert request.attachments == []
    assert api.app.conversations.conversations() == []
    assert {path: path.read_bytes() for path in api.data_dir.rglob("*") if path.is_file()} == before


def test_it_says_which_model_and_how_much_it_holds(lent):
    status = lent[0].dispatch({"method": "lend_status"})
    assert status["model"] == "Qwen" and 2000 < status["room"] < 8192


def test_a_cloud_model_is_not_lent(lent):
    api, provider = lent
    api.app.model_manager.models["m"].metadata["cloud"] = True
    for method in ("lend_status", "lend_stream"):
        with pytest.raises(CloudModel):
            api.dispatch({"method": method, "params": {"messages": QUESTION}})
    assert provider.seen == []


@pytest.mark.parametrize("messages", [
    None, [], "x", [1], [{"role": "tool", "content": "x"}], [{"role": "user", "content": ""}],
    [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "file:///c:/x"}}]}],
    [{"role": "system", "content": "x"}], [*QUESTION, {"role": "assistant", "content": "x"}],
    [*QUESTION, {"role": "system", "content": "x"}, {"role": "user", "content": "x"}],
    [{"role": "user", "content": "x" * 1_000_001}],
])
def test_only_words_are_taken(lent, messages):
    with pytest.raises(CoreAPIRequestError):
        ask(lent[0], messages=messages)


@pytest.mark.parametrize("sampling", [
    [], {"grammar": "x"}, {"temperature": "hot"}, {"temperature": float("nan")}, {"max_tokens": 10**9},
    {"max_tokens": 1.5}, {"max_tokens": True}, {"dry_sequence_breakers": ["x" * 41]},
])
def test_only_known_settings_are_taken(lent, sampling):
    with pytest.raises(CoreAPIRequestError):
        ask(lent[0], sampling=sampling)


def test_the_limits_themselves_are_still_allowed(lent):
    exact = [{"role": "assistant" if n % 2 else "user", "content": "x"} for n in range(1999)]
    assert ask(lent[0], messages=exact) and ask(lent[0], messages=[{"role": "user", "content": "x" * 1_000_000}])
    assert ask(lent[0], sampling={"temperature": 2, "max_tokens": 4096, "dry_sequence_breakers": ["x" * 40] * 8})
    with pytest.raises(CoreAPIRequestError):
        ask(lent[0], messages=exact + exact)


def test_the_settings_that_the_phone_uses_are_known(lent):
    rules = json.loads((CORE / "app" / "resources" / "repeats.json").read_text(encoding="utf-8"))
    assert "".join(ask(lent[0], sampling={**rules["no_copying"], "temperature": rules["temperature_new"]}))


def test_it_is_streamed_over_http(lent):
    server = CoreHTTPServer(("127.0.0.1", 0), lent[0], "t")
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def post(params):
        body = json.dumps({"method": "lend_stream", "params": params}).encode()
        address = f"http://127.0.0.1:{server.server_port}/api"
        return urllib.request.urlopen(urllib.request.Request(address, body, {"Authorization": "Bearer t"}), timeout=10)

    try:
        with post({"messages": QUESTION}) as reply:
            lines = [json.loads(line) for line in reply]
        assert lines == [
            {"progress": {"stage": "load", "done": 0, "total": 0}},
            {"chunk": "يا "}, {"chunk": "هلا"}, {"done": True, "cut": True},
        ]
        with pytest.raises(urllib.error.HTTPError) as refused:
            post({"messages": []})
        assert refused.value.code == 400
    finally:
        server.shutdown()
        server.server_close()


def test_a_stop_ends_it(lent):
    stream = ask(lent[0])
    next(stream)
    stream.turn.stop()
    assert list(stream) == []


def test_while_a_picture_is_made_the_phone_is_told_at_once(lent):
    api, _ = lent
    with api.app.router.gate.alone(Turn()), pytest.raises(ModelBusy):
        ask(api)
