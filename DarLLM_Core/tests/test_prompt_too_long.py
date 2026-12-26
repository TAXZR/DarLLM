"""A runtime that counts more tokens than estimated must not end in an error."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from app.core.model_system.package_local_runtime import PackageLocalRuntime
from app.core.models import AIRequest
from app.core.router import AIRouter
from app.core.token_budget import PromptTooLong, estimate_tokens, shorten
from app.providers.local_runtime import LocalRuntimeProvider

LIMIT = 9_000


@pytest.fixture
def runtime():
    prompts = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            prompts.append(body["messages"])
            fits = sum(len(item["content"]) for item in body["messages"]) <= LIMIT
            answer = (
                {"message": {"content": "ok"}, "done": True}
                if fits
                else {"error": "the prompt is longer than the context length currently available to the model"}
            )
            data = json.dumps(answer).encode()
            self.send_response(200 if fits else 400)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    provider = LocalRuntimeProvider(base_url=f"http://127.0.0.1:{server.server_port}")
    provider.ensure_server = lambda: True
    yield provider, prompts
    server.shutdown()
    server.server_close()


def router_for(provider):
    model = SimpleNamespace(status="running")
    return AIRouter(SimpleNamespace(get=lambda _: model, provider_for=lambda _: provider))


def request(system="rules"):
    return AIRequest("السؤال؟", metadata={"system_context": system, "chat_messages": [
        {"role": "user", "content": "old"},
        {"role": "assistant", "content": "answer"},
        {"role": "user", "content": "<file>" + "ك" * 30_000 + "</file>\nالسؤال؟"},
    ]})


@pytest.mark.parametrize("stream", [True, False])
def test_a_refused_prompt_is_shortened_and_sent_again(runtime, stream):
    provider, prompts = runtime
    router = router_for(provider)
    original = request()
    text = "".join(router.run_stream(original, "local:m")) if stream else router.run(original, "local:m").text
    assert text == "ok"
    assert len(prompts) > 1
    last = prompts[-1]
    assert last[0]["content"] == "rules" and last[1]["content"] == "old"
    assert last[-1]["content"].startswith("<file>") and last[-1]["content"].endswith("السؤال؟")
    assert "did not fit" in last[-1]["content"]
    assert len(original.metadata["chat_messages"][-1]["content"]) > 30_000


def test_it_stops_trying_when_nothing_can_be_removed(runtime):
    provider, prompts = runtime
    with pytest.raises(PromptTooLong):
        list(router_for(provider).run_stream(request("r" * 20_000), "local:m"))
    assert len(prompts) == AIRouter.MAX_SHORTER_ATTEMPTS + 1


def test_imported_models_report_it_too(runtime):
    import queue

    output, end = queue.Queue(), object()
    output.put(PromptTooLong("no"))
    with pytest.raises(PromptTooLong):
        list(PackageLocalRuntime._iter_generation_queue(output, end))


def test_shorten_keeps_small_messages():
    kept = shorten([{"role": "user", "content": "a"}, {"role": "user", "content": "7" * 5_000}], 1_000)
    assert kept[0]["content"] == "a"
    assert sum(estimate_tokens(item["content"]) for item in kept) <= 1_000


def test_shortening_ends_when_spaces_come_before_numbers():
    # A space costs more before a digit than after one, so the end of the text
    # was measured too small, and shortening went on for ever without progress.
    text = "\n".join(f"السطر {i}: القيمة {i * 7919 % 100003}" for i in range(3000))
    worker = threading.Thread(target=lambda: results.append(shorten([{"role": "user", "content": text}], 500)), daemon=True)
    results = []
    worker.start()
    worker.join(timeout=20)
    assert results and estimate_tokens(results[0][0]["content"]) <= 500
