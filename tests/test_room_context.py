"""Room mcshared recall — 本地假服务，不访问外网"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from aiglade_core.agent.room.context import recall_mcshared


class _Handler(BaseHTTPRequestHandler):
    seen: dict = {}
    payload: dict = {"items": ["mem A", {"content": "mem B"}]}

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        type(self).seen = {
            "auth": self.headers.get("Authorization"),
            "body": body,
        }
        data = json.dumps(type(self).payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_args):
        pass


def _serve(payload: dict | None = None):
    if payload is not None:
        _Handler.payload = payload
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}/recall"


def test_recall_parses_items_and_sends_token():
    server, url = _serve()
    try:
        out = recall_mcshared("注册流程", url=url, token="tok-1", limit=5)
    finally:
        server.shutdown()
        server.server_close()

    assert out == ["mem A", "mem B"]
    assert _Handler.seen["auth"] == "Bearer tok-1"
    assert _Handler.seen["body"]["query"] == "注册流程"


def test_recall_redacts_secrets():
    server, url = _serve({
        "items": [{"text": "key sk-abcdefghijklmnop123456"}],
    })
    try:
        out = recall_mcshared("q", url=url, token="")
    finally:
        server.shutdown()
        server.server_close()
    assert out and "sk-abcdefghijklmnop" not in out[0]


def test_recall_disabled():
    assert recall_mcshared("q", url="", token="") == []


def test_recall_bad_payload():
    server, url = _serve({"items": "not-a-list"})
    try:
        assert recall_mcshared("q", url=url) == []
    finally:
        server.shutdown()
        server.server_close()
