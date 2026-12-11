import http.client
import threading

import pytest

from ggm import server


@pytest.fixture
def srv(tmp_path, monkeypatch):
    for name in ("RUNS", "LOCK", "STAGED"):
        monkeypatch.setattr(server, name, tmp_path / name)
    monkeypatch.setattr(server, "start_run", lambda mode, who: True)   # never spawn a real run
    httpd = server.Server(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def call(port, method, path, host):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {"Host": host, "X-GGM-Request": "1", "Content-Type": "application/json"}
    conn.request(method, path, body=b'{"mode": "update"}' if method == "POST" else None, headers=headers)
    status = conn.getresponse().status
    conn.close()
    return status


def test_loopback_bind_refuses_foreign_host(srv):
    assert call(srv, "GET", "/run/status", "evil.example") == 403
    assert call(srv, "GET", "/", f"evil.example:{srv}") == 403
    assert call(srv, "HEAD", "/", "evil.example") == 403
    assert call(srv, "POST", "/run/start", "evil.example") == 403


def test_loopback_bind_accepts_loopback_host(srv):
    assert call(srv, "GET", "/run/status", f"127.0.0.1:{srv}") == 200
    assert call(srv, "POST", "/run/start", f"127.0.0.1:{srv}") == 202
    assert call(srv, "GET", "/run/status", f"localhost:{srv}") == 200


def test_paths_outside_the_served_roots_are_404(srv):
    host = f"127.0.0.1:{srv}"
    for path in ("/../data/run.lock", "/%2e%2e/data/run.lock", "/api/..%5c..%5cdata%5crun.lock", "/api/"):
        assert call(srv, "GET", path, host) == 404
