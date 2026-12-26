import pytest
from http.server import ThreadingHTTPServer

from app.core_service import server


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.0.2.10", "", "example.invalid"])
def test_nonlocal_bind_rejected_before_socket_creation(monkeypatch, host):
    # Enforce the invariant without ever creating a non-loopback socket.
    def forbidden(*args, **kwargs):
        pytest.fail("An untrusted bind address reached the socket layer")
    monkeypatch.setattr(ThreadingHTTPServer, "__init__", forbidden)
    with pytest.raises(ValueError, match="loopback"):
        server.CoreHTTPServer((host, 0), None, "synthetic")


def test_nonlocal_start_does_not_initialize_services(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "CoreAPI", lambda *a, **kw: pytest.fail("Started services for invalid host"))
    with pytest.raises(ValueError, match="loopback"):
        server.run_server(tmp_path, "0.0.0.0", 0, "synthetic", data_dir=tmp_path)


def test_localhost_uses_fixed_loopback_address():
    with server.CoreHTTPServer(("localhost", 0), None, "synthetic") as local:
        assert local.server_address[0] == "127.0.0.1"
