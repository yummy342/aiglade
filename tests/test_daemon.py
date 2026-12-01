"""本机 daemon — 配对、鉴权、LLM 代理、CORS"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from aiglade_cli.daemon.server import create_server

PAIR_CODE = "123456"


class _GatewayHandler(BaseHTTPRequestHandler):
    seen: dict = {}

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        type(self).seen = {
            "auth": self.headers.get("Authorization"),
            "body": body,
        }
        data = json.dumps({
            "choices": [{"message": {"content": "OK"}}],
            "usage": {"total_tokens": 3},
        }).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_args):
        pass


def _http(url, method="GET", headers=None, data=None):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    request = urllib.request.Request(
        url, data=body, headers=headers or {}, method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as resp:
            return resp.status, resp.headers, resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read().decode("utf-8")


@pytest.fixture
def servers():
    gateway = ThreadingHTTPServer(("127.0.0.1", 0), _GatewayHandler)
    gthread = threading.Thread(target=gateway.serve_forever, daemon=True)
    gthread.start()

    daemon, code = create_server(
        port=0,
        gateway=f"http://127.0.0.1:{gateway.server_port}",
        key_getter=lambda: "sk-test",
        pair_code=PAIR_CODE,
    )
    dthread = threading.Thread(target=daemon.serve_forever, daemon=True)
    dthread.start()
    try:
        yield f"http://127.0.0.1:{daemon.server_port}", code
    finally:
        daemon.shutdown()
        daemon.server_close()
        gateway.shutdown()
        gateway.server_close()


def test_health(servers):
    base, _ = servers
    status, _, body = _http(base + "/api/health")
    assert status == 200
    assert json.loads(body)["ok"] is True


def test_chat_requires_token(servers):
    base, _ = servers
    status, _, body = _http(
        base + "/api/llm/chat", "POST", {"Content-Type": "application/json"},
        {"messages": [{"role": "user", "content": "hi"}]},
    )
    assert status == 401


def test_pair_and_chat(servers):
    base, code = servers
    assert code == PAIR_CODE

    status, _, _ = _http(
        base + "/api/pair", "POST", {"Content-Type": "application/json"},
        {"code": "000000"},
    )
    assert status == 403

    status, _, body = _http(
        base + "/api/pair", "POST", {"Content-Type": "application/json"},
        {"code": PAIR_CODE},
    )
    assert status == 200
    token = json.loads(body)["token"]
    assert token

    # 一次性配对码
    status, _, _ = _http(
        base + "/api/pair", "POST", {"Content-Type": "application/json"},
        {"code": PAIR_CODE},
    )
    assert status == 403

    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    status, _, body = _http(
        base + "/api/persona/begin", "POST", headers,
    )
    assert status == 200
    assert json.loads(body)["mode"] == "user"

    status, _, body = _http(
        base + "/api/llm/chat", "POST", headers,
        {"messages": [{"role": "user", "content": "hi"}]},
    )
    assert status == 200
    assert json.loads(body)["choices"][0]["message"]["content"] == "OK"
    assert _GatewayHandler.seen["auth"] == "Bearer sk-test"
    assert _GatewayHandler.seen["body"]["messages"][0]["content"] == "hi"


def test_pair_rate_limit(tmp_path):
    gateway = ThreadingHTTPServer(("127.0.0.1", 0), _GatewayHandler)
    threading.Thread(target=gateway.serve_forever, daemon=True).start()
    daemon, _ = create_server(
        port=0,
        gateway=f"http://127.0.0.1:{gateway.server_port}",
        key_getter=lambda: "sk-test",
        pair_code="777777",
        pair_max_attempts=2,
        pair_lock_seconds=30,
    )
    threading.Thread(target=daemon.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{daemon.server_port}"
    try:
        for _ in range(2):
            status, _, _ = _http(
                base + "/api/pair", "POST",
                {"Content-Type": "application/json"}, {"code": "000000"},
            )
            assert status == 403
        status, _, body = _http(
            base + "/api/pair", "POST",
            {"Content-Type": "application/json"}, {"code": "777777"},
        )
        assert status == 429
        assert "retry" in json.loads(body)["error"]
    finally:
        daemon.shutdown()
        daemon.server_close()
        gateway.shutdown()
        gateway.server_close()


def test_free_quota(tmp_path):
    gateway = ThreadingHTTPServer(("127.0.0.1", 0), _GatewayHandler)
    gthread = threading.Thread(target=gateway.serve_forever, daemon=True)
    gthread.start()

    daemon, code = create_server(
        port=0,
        gateway=f"http://127.0.0.1:{gateway.server_port}",
        key_getter=lambda: "",
        pair_code="999999",
        trial_key="sk-trial",
        free_runs=3,
        usage_path=tmp_path / "usage.json",
        topup_url="https://topup.test",
    )
    dthread = threading.Thread(target=daemon.serve_forever, daemon=True)
    dthread.start()
    base = f"http://127.0.0.1:{daemon.server_port}"
    try:
        status, _, body = _http(
            base + "/api/pair", "POST",
            {"Content-Type": "application/json"}, {"code": "999999"},
        )
        assert status == 200
        token = json.loads(body)["token"]
        headers = {"Authorization": f"Bearer {token}"}

        run_ids = []
        for remaining in (2, 1, 0):
            status, _, body = _http(
                base + "/api/persona/begin", "POST",
                {**headers, "Content-Type": "application/json"}, {},
            )
            assert status == 200
            data = json.loads(body)
            assert data["mode"] == "trial"
            assert data["free_remaining"] == remaining
            run_ids.append(data["run_id"])

        status, _, body = _http(
            base + "/api/persona/begin", "POST",
            {**headers, "Content-Type": "application/json"}, {},
        )
        assert status == 402
        assert json.loads(body)["url"] == "https://topup.test"

        status, _, _ = _http(
            base + "/api/llm/chat", "POST",
            {**headers, "Content-Type": "application/json"},
            {"messages": [{"role": "user", "content": "hi"}]},
        )
        assert status == 402

        status, _, body = _http(
            base + "/api/llm/chat", "POST",
            {**headers, "Content-Type": "application/json",
             "X-Aiglade-Run": run_ids[-1]},
            {"messages": [{"role": "user", "content": "hi"}]},
        )
        assert status == 200
        assert _GatewayHandler.seen["auth"] == "Bearer sk-trial"
    finally:
        daemon.shutdown()
        daemon.server_close()
        gateway.shutdown()
        gateway.server_close()


def test_cors_extension_origin(servers):
    base, _ = servers
    origin = "chrome-extension://abcdefghijklmnop"
    status, headers, _ = _http(
        base + "/api/health", "OPTIONS", {"Origin": origin},
    )
    assert status == 204
    assert headers.get("Access-Control-Allow-Origin") == origin

    status, headers, _ = _http(
        base + "/api/health", "OPTIONS", {"Origin": "https://evil.example"},
    )
    assert status == 204
    assert headers.get("Access-Control-Allow-Origin") is None
