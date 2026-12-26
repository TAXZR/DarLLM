"""Exercise the authenticated wire endpoint without starting model services."""
import http.client
import json
import sys
import threading
from pathlib import Path

import pytest

from app.core_service.server import CoreAPI, CoreHTTPServer


@pytest.fixture(scope="module")
def endpoint():
    # health and envelope validation are independent of application state.
    server = CoreHTTPServer(("127.0.0.1", 0), object.__new__(CoreAPI), "synthetic-token")
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
    thread.start()
    try:
        yield server.server_address
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def post(address, body, token="synthetic-token"):
    connection = http.client.HTTPConnection(*address, timeout=3)
    try:
        connection.request("POST", "/api", body, {"Authorization": f"Bearer {token}"})
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


@pytest.mark.parametrize("body", [
    b'[]', b'null', b'"hello"', b'42', b'true', b'{"method":',
    b'\xff', b'{"method":"health","params":[]}', b'{"method":"chat_stream","params":null}',
])
def test_invalid_envelope_returns_client_error(endpoint, body):
    status, response = post(endpoint, body)
    assert status == 400
    assert json.loads(response)["code"] == "invalid_request"


def test_json_integer_over_decoder_limit_returns_client_error(endpoint):
    limit = sys.get_int_max_str_digits()
    if limit == 0:
        pytest.skip("Interpreter has no configured decimal integer limit")
    status, response = post(endpoint, b'{"method":"health","n":' + b'9' * (limit + 1) + b'}')
    assert status == 400
    assert json.loads(response)["code"] == "invalid_request"


def test_authentication_precedes_decoding(endpoint):
    assert post(endpoint, b'[]', token="wrong")[0] == 401
    status, response = post(endpoint, b'{"method":"health"}')
    assert status == 200
    assert json.loads(response) == {"healthy": True}


def test_non_ascii_credentials_are_rejected(endpoint):
    assert post(endpoint, b'[]', token="é")[0] == 401


def test_unknown_method_with_unpaired_surrogate_returns_json(endpoint):
    status, response = post(endpoint, br'{"method":"\ud800"}')
    assert status == 400
    assert json.loads(response)["code"] == "invalid_request"


def test_stream_confirmations_exist_only_during_iteration(tmp_path, monkeypatch):
    api = CoreAPI(Path(__file__).resolve().parents[1], data_dir=tmp_path)
    monkeypatch.setattr(api.app, "ensure_chat_model", lambda: None)

    def chunks(*args, **kwargs):
        assert api._confirmation_contexts[threading.get_ident()] == ({"a" * 64}, {})
        yield "chunk"

    monkeypatch.setattr(api.app, "chat_stream", chunks)
    params = {"session_id": "test", "message": "hello", "confirmation_ids": ["a" * 64]}
    unopened = api.chat_stream(params)
    unopened.close()
    assert not api._confirmation_contexts
    active = api.chat_stream(params)
    assert next(active) == "chunk"
    active.close()
    assert not api._confirmation_contexts
