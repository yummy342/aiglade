"""本机 daemon — 给 Chrome/Edge 扩展调用

只监听 127.0.0.1。扩展通过一次性配对码换取 token，之后用
`Authorization: Bearer <token>` 调接口。网关 key 只存在 daemon 进程里。
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable
from urllib.parse import urlparse

from .. import __version__
from ..auth import load_key

DEFAULT_PORT = 17600
DEFAULT_GATEWAY = "https://alli.website/v1"
DEFAULT_MODEL = "fm-v1-pro"
MAX_BODY = 500_000


def _default_key() -> str:
    return (
        os.environ.get("FREEMODEL_KEY")
        or os.environ.get("OPENAI_API_KEY")
        or load_key()
    )


def _origin_allowed(origin: str) -> bool:
    if not origin:
        return False
    if origin.startswith(("chrome-extension://", "moz-extension://")):
        return True
    try:
        host = urlparse(origin).hostname
    except ValueError:
        return False
    return host in {"127.0.0.1", "localhost", "::1"}


def _chat(gateway: str, key: str, payload: dict, timeout: int = 60) -> dict:
    body = json.dumps(payload, ensure_ascii=False)
    cmd = [
        "curl", "-sS", "--max-time", str(timeout), "-X", "POST",
        "-H", f"Authorization: Bearer {key}",
        "-H", "Content-Type: application/json",
        "--data-binary", "@-",
        f"{gateway.rstrip('/')}/chat/completions",
    ]
    result = subprocess.run(
        cmd, input=body, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout + 10,
    )
    if result.returncode != 0:
        detail = (result.stderr or "").strip()[:300]
        return {"error": {
            "message": f"curl exit {result.returncode}: {detail}",
        }}
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        return {"error": {"message": "gateway returned non-JSON"}}


class DaemonHandler(BaseHTTPRequestHandler):
    server_version = f"AigladeDaemon/{__version__}"

    def log_message(self, *_args):
        pass

    # ── helpers ────────────────────────────────────────────────
    def _cors(self) -> None:
        origin = self.headers.get("Origin", "")
        if _origin_allowed(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header(
                "Access-Control-Allow-Headers",
                "Authorization, Content-Type",
            )
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

    def _json(self, data: dict, code: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("X-Content-Type-Options", "nosniff")
        self._cors()
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict | None:
        raw = getattr(self, "_raw_body", b"")
        if not raw:
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None

    def _authorized(self) -> bool:
        token = getattr(self.server, "token", None)
        if not token:
            return False
        header = self.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            return False
        return hmac.compare_digest(header[7:].strip(), token)

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/health":
            self._json({
                "ok": True,
                "version": __version__,
                "paired": bool(getattr(self.server, "token", None)),
            })
            return
        self._json({"error": "not found"}, 404)

    def do_POST(self):
        # 先读掉 body，避免 401/403 时客户端还在写导致连接重置
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            length = 0
        if length < 0:
            length = 0
        self._raw_body = self.rfile.read(min(length, MAX_BODY + 1))
        if length > MAX_BODY:
            self._json({"error": "body too large"}, 413)
            return

        path = urlparse(self.path).path
        if path == "/api/pair":
            self._pair()
            return
        if path == "/api/llm/chat":
            self._chat_route()
            return
        self._json({"error": "not found"}, 404)

    def _pair(self):
        data = self._body()
        if not data:
            self._json({"error": "invalid JSON"}, 400)
            return
        code = str(data.get("code", "")).strip()
        expected = getattr(self.server, "pair_code", "")
        if not expected or not code or not hmac.compare_digest(code, expected):
            self._json({"error": "invalid pairing code"}, 403)
            return
        token = secrets.token_urlsafe(32)
        self.server.token = token
        self.server.pair_code = ""  # 一次性
        self._json({"ok": True, "token": token})

    def _chat_route(self):
        if not self._authorized():
            self._json({"error": "unauthorized"}, 401)
            return
        data = self._body()
        if not data:
            self._json({"error": "invalid JSON"}, 400)
            return
        messages = data.get("messages")
        if not isinstance(messages, list) or not messages or len(messages) > 100:
            self._json({"error": "messages must be a non-empty list"}, 400)
            return
        total = 0
        clean = []
        for item in messages:
            if not isinstance(item, dict):
                self._json({"error": "invalid message"}, 400)
                return
            role = item.get("role")
            content = item.get("content")
            if role not in ("system", "user", "assistant") or not isinstance(content, str):
                self._json({"error": "invalid message"}, 400)
                return
            total += len(content)
            clean.append({"role": role, "content": content})
        if total > 200_000:
            self._json({"error": "messages too large"}, 400)
            return

        key_getter: Callable[[], str] = getattr(
            self.server, "key_getter", _default_key,
        )
        key = key_getter()
        if not key:
            self._json({"error": "not logged in"}, 401)
            return

        payload = {
            "model": str(data.get("model") or DEFAULT_MODEL),
            "messages": clean,
        }
        if data.get("temperature") is not None:
            try:
                payload["temperature"] = max(
                    0.0, min(float(data["temperature"]), 2.0),
                )
            except (TypeError, ValueError):
                pass
        if data.get("max_tokens") is not None:
            try:
                payload["max_tokens"] = max(
                    1, min(int(data["max_tokens"]), 8192),
                )
            except (TypeError, ValueError):
                pass

        gateway = getattr(self.server, "gateway", DEFAULT_GATEWAY)
        result = _chat(gateway, key, payload)
        if result.get("error"):
            self._json(result, 502)
        else:
            self._json(result)


def create_server(
    host: str = "127.0.0.1",
    port: int = DEFAULT_PORT,
    *,
    gateway: str | None = None,
    key_getter: Callable[[], str] | None = None,
    pair_code: str | None = None,
) -> tuple[ThreadingHTTPServer, str]:
    server = ThreadingHTTPServer((host, port), DaemonHandler)
    server.gateway = gateway or os.environ.get(
        "AIGLADE_GATEWAY", DEFAULT_GATEWAY,
    )
    server.key_getter = key_getter or _default_key
    server.token = ""
    server.pair_code = pair_code or f"{secrets.randbelow(10**6):06d}"
    return server, server.pair_code
