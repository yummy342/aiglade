"""sh_core 平台 daemon 的 HTTP 客户端。

只做三件事：读 ~/.sh/config.json、发 HTTP、按 id/name 解析项目。
平台 daemon 地址来自 SH_HOST/SH_PORT，业务逻辑全在 daemon；CLI 不复制。
注意：这与 aiglade_cli/daemon/server.py（扩展用本机 daemon）不是同一个服务。
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


class DaemonError(Exception):
    def __init__(self, message: str, status: int | None = None, payload=None):
        super().__init__(message)
        self.status = status
        self.payload = payload or {}


def _config_path() -> Path:
    home = Path(os.environ.get("SH_USER_HOME") or Path.home())
    return home / ".sh" / "config.json"


def load_config() -> dict:
    try:
        return json.loads(_config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def base_url() -> str:
    cfg = load_config()
    host = os.environ.get("SH_HOST") or cfg.get("sh_host") or "127.0.0.1"
    if host in ("0.0.0.0", ""):
        host = "127.0.0.1"
    port = os.environ.get("SH_PORT") or cfg.get("sh_port") or 8765
    return f"http://{host}:{int(port)}"


def token() -> str:
    cfg = load_config()
    return os.environ.get("SH_TOKEN") or str(cfg.get("sh_token") or "")


def request(method: str, path: str, params: dict | None = None,
            body: dict | None = None, timeout: int = 20):
    url = base_url() + path
    if params:
        clean = {k: v for k, v in params.items() if v is not None}
        if clean:
            url += "?" + urllib.parse.urlencode(clean)
    data = None
    headers = {"Authorization": f"Bearer {token()}"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = {"error": raw[:500]}
        if not isinstance(payload, dict):
            payload = {"error": raw[:500]}
        msg = payload.get("error") or f"HTTP {exc.code}"
        blockers = payload.get("blockers")
        if blockers:
            msg += "；" + "；".join(
                str(b.get("label", b)) if isinstance(b, dict) else str(b)
                for b in blockers)
        raise DaemonError(msg, exc.code, payload) from exc
    except urllib.error.URLError as exc:
        raise DaemonError(
            f"连不上平台 daemon {base_url()}：{exc.reason}。先启动 aiglade 平台。"
        ) from exc
    if not raw:
        return {}
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise DaemonError(f"daemon 返回了非 JSON 响应：{raw[:200]}") from exc
    if not isinstance(payload, dict):
        raise DaemonError(f"daemon 返回了非对象 JSON：{raw[:200]}")
    return payload


def list_projects() -> list[dict]:
    return request("GET", "/projects").get("projects", [])


def resolve_project(ref: str | None = None) -> dict:
    if ref:
        r = str(ref).strip().lower()
        for p in list_projects():
            if str(p.get("id", "")).lower() == r:
                return p
            if str(p.get("name", "")).lower() == r:
                return p
            if str(p.get("slug", "")).lower() == r:
                return p
        raise DaemonError(f"项目不存在：{ref}")
    cur = request("GET", "/project/current").get("project")
    if not cur:
        raise DaemonError("没有当前项目；用 --project <id|name> 指定，或先设置当前项目")
    return cur


def project_id(ref: str | None = None) -> str:
    return str(resolve_project(ref)["id"])


def print_json(data) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))
