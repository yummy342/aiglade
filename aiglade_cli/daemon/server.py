"""本机 daemon — 给 Chrome/Edge 扩展调用

只监听 127.0.0.1。扩展通过一次性配对码换取 token，之后用
`Authorization: Bearer <token>` 调接口。网关 key 只存在 daemon 进程里。
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from .. import __version__
from ..auth import load_key
from aiglade_core.providers.http import curl_post_json

DEFAULT_PORT = 17600
DEFAULT_GATEWAY = "https://alli.website/v1"
DEFAULT_MODEL = "fm-v1-pro"
DEFAULT_FREE_RUNS = 3
DEFAULT_TOPUP_URL = "https://alli.website/console/"
DEFAULT_RUN_TTL = 7200
DEFAULT_RUN_CALLS = 40
MAX_BODY = 500_000


def _default_key() -> str:
    return os.environ.get("FREEMODEL_KEY") or load_key()


def _usage_path() -> Path:
    return Path.home() / ".aiglade" / "usage.json"


def _read_usage(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _bump_free_run(path: Path) -> int:
    data = _read_usage(path)
    used = int(data.get("free_runs_used", 0)) + 1
    data["free_runs_used"] = used
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return used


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
    result = curl_post_json(
        f"{gateway.rstrip('/')}/chat/completions",
        {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        },
        payload,
        timeout=timeout,
    )
    if result is None:
        return {"error": {"message": "curl unavailable or timed out"}}
    if result.returncode != 0:
        detail = (result.stderr or "").strip()[:300]
        return {"error": {
            "message": f"curl exit {result.returncode}: {detail}",
        }}
    try:
        data = json.loads(result.stdout or "")
    except json.JSONDecodeError:
        return {"error": {"message": "gateway returned non-JSON"}}
    if not isinstance(data, dict):
        return {"error": {"message": "gateway returned non-object"}}
    return data


class DaemonHandler(BaseHTTPRequestHandler):
    server_version = f"AigladeDaemon/{__version__}"
    timeout = 15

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
                "Authorization, Content-Type, X-Aiglade-Run",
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
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None
        return data if isinstance(data, dict) else None

    def _authorized(self) -> bool:
        token = getattr(self.server, "token", None)
        if not token:
            return False
        header = self.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            return False
        return hmac.compare_digest(
            header[7:].strip().encode("utf-8"), token.encode("utf-8"),
        )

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
        ctype = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if ctype != "application/json":
            self._json(
                {"error": "content-type must be application/json"}, 415,
            )
            return

        path = urlparse(self.path).path
        if path == "/api/pair":
            self._pair()
            return
        if path == "/api/persona/begin":
            self._persona_begin()
            return
        if path == "/api/llm/chat":
            self._chat_route()
            return
        self._json({"error": "not found"}, 404)

    def _pair(self):
        server = self.server
        now = time.time()
        if now < getattr(server, "pair_locked_until", 0):
            self._json({"error": "too many attempts, retry later"}, 429)
            return
        data = self._body()
        if not data:
            self._json({"error": "invalid JSON"}, 400)
            return
        code = str(data.get("code", "")).strip()
        expected = getattr(server, "pair_code", "")
        matches = bool(expected) and bool(code) and hmac.compare_digest(
            code.encode("utf-8"), expected.encode("utf-8"),
        )
        if not matches:
            attempts = int(getattr(server, "pair_attempts", 0)) + 1
            server.pair_attempts = attempts
            if attempts >= int(getattr(server, "pair_max_attempts", 10)):
                server.pair_attempts = 0
                server.pair_locked_until = now + float(
                    getattr(server, "pair_lock_seconds", 60),
                )
            time.sleep(0.25)
            self._json({"error": "invalid pairing code"}, 403)
            return
        token = secrets.token_urlsafe(32)
        server.token = token
        server.pair_code = ""  # 一次性
        server.pair_attempts = 0
        server.pair_locked_until = 0.0
        self._json({"ok": True, "token": token})

    def _persona_begin(self):
        if not self._authorized():
            self._json({"error": "unauthorized"}, 401)
            return
        server = self.server
        user_key = getattr(server, "key_getter", _default_key)()
        if user_key:
            self._json({"ok": True, "mode": "user"})
            return
        trial_key = getattr(server, "trial_key", "")
        free_runs = int(getattr(server, "free_runs", DEFAULT_FREE_RUNS))
        usage_path = getattr(server, "usage_path", _usage_path())
        lock = getattr(server, "usage_lock", None) or threading.Lock()
        with lock:
            used = int(_read_usage(usage_path).get("free_runs_used", 0))
            if not (trial_key and used < free_runs):
                self._json({
                    "ok": False,
                    "error": "free quota exhausted",
                    "action": "topup",
                    "url": getattr(
                        server, "topup_url", DEFAULT_TOPUP_URL,
                    ),
                }, 402)
                return
            used = _bump_free_run(usage_path)
            now = time.time()
            runs = getattr(server, "runs", {})
            for key, entry in list(runs.items()):
                started = entry.get("started") if isinstance(entry, dict) else entry
                if not started or now - started > DEFAULT_RUN_TTL:
                    runs.pop(key, None)
            run_id = secrets.token_urlsafe(16)
            runs[run_id] = {
                "started": now,
                "remaining": DEFAULT_RUN_CALLS,
            }
        self._json({
            "ok": True,
            "mode": "trial",
            "run_id": run_id,
            "free_remaining": max(0, free_runs - used),
        })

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
            run_id = self.headers.get("X-Aiglade-Run", "")
            runs = getattr(self.server, "runs", {})
            entry = runs.get(run_id) if run_id else None
            now = time.time()
            if not isinstance(entry, dict):
                entry = None
            elif now - entry.get("started", 0) > DEFAULT_RUN_TTL:
                entry = None
            elif entry.get("remaining", 0) <= 0:
                entry = None
            else:
                entry["remaining"] -= 1
            if entry is None:
                self._json({
                    "error": "free quota exhausted or not logged in",
                    "action": "topup",
                    "url": getattr(
                        self.server, "topup_url", DEFAULT_TOPUP_URL,
                    ),
                }, 402)
                return
            key = getattr(self.server, "trial_key", "")
        if not key:
            self._json({
                "error": "free quota exhausted or not logged in",
                "action": "topup",
                "url": getattr(self.server, "topup_url", DEFAULT_TOPUP_URL),
            }, 402)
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
            text = json.dumps(result["error"], ensure_ascii=False).lower()
            if "invalid_api_key" in text:
                self._json({
                    "error": result["error"],
                    "action": "login",
                }, 401)
                return
            if any(word in text for word in (
                "insufficient", "quota", "balance", "credit", "payment", "402",
            )):
                self._json({
                    "error": result["error"],
                    "action": "topup",
                    "url": getattr(
                        self.server, "topup_url", DEFAULT_TOPUP_URL,
                    ),
                }, 402)
                return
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
    trial_key: str | None = None,
    free_runs: int = DEFAULT_FREE_RUNS,
    usage_path: Path | None = None,
    topup_url: str | None = None,
    pair_max_attempts: int = 10,
    pair_lock_seconds: float = 60.0,
) -> tuple[ThreadingHTTPServer, str]:
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("daemon must bind to loopback (127.0.0.1)")
    server = ThreadingHTTPServer((host, port), DaemonHandler)
    server.gateway = gateway or os.environ.get(
        "AIGLADE_GATEWAY", DEFAULT_GATEWAY,
    )
    server.key_getter = key_getter or _default_key
    server.trial_key = trial_key or os.environ.get("AIGLADE_TRIAL_KEY", "")
    server.free_runs = free_runs
    server.usage_path = usage_path or _usage_path()
    server.topup_url = topup_url or os.environ.get(
        "AIGLADE_TOPUP_URL", DEFAULT_TOPUP_URL,
    )
    server.runs = {}
    server.usage_lock = threading.Lock()
    server.token = ""
    server.pair_code = pair_code or f"{secrets.randbelow(10**6):06d}"
    server.pair_attempts = 0
    server.pair_locked_until = 0.0
    server.pair_max_attempts = pair_max_attempts
    server.pair_lock_seconds = pair_lock_seconds
    return server, server.pair_code
