"""rd-cli Web 客户端 — 零依赖 HTTP 服务器

通过 ACP AgentChannel 调用 AgentRuntime，浏览器作为前端。
启动: python -m aiglade_core.client.server [--port 8765]
"""

import json
import sys
import os
import asyncio
import secrets
import threading
from pathlib import Path
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

# 确保 rd-cli 在 path 中
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from aiglade_core.__main__ import create_runtime
from aiglade_core.acp import AgentChannel
from aiglade_core.acp.channel import AgentRequest
from aiglade_core.config.settings import settings
from aiglade_core.agent.loader import AgentLoader
from aiglade_core.memory.store import MemoryStore
from aiglade_core.client.workflows import WORKFLOWS
from aiglade_core.providers.freemodel import chat as fm_chat
from aiglade_core.agent.message import Message, Role


_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}

# Room API 的本地 token：只在 /room 页面里注入，接口要求 X-Room-Token。
_ROOM_TOKEN = secrets.token_urlsafe(24)


def _is_local_origin(origin: str) -> bool:
    """浏览器跨源请求只能来自本机回环页面。空 Origin（curl 等）放行。"""
    if not origin:
        return True
    try:
        host = urlparse(origin).hostname
    except ValueError:
        return False
    return host in _LOOPBACK_HOSTS


def _is_local_host(header: str) -> bool:
    """Host 必须是回环，防止 DNS rebinding。"""
    if not header:
        return True
    host = header.strip()
    if host.startswith("["):
        host = host[1:host.find("]")] if "]" in host else host
    else:
        host = host.split(":", 1)[0]
    return host in _LOOPBACK_HOSTS


# ── 全局状态 ──────────────────────────────────────
runtime = None
channel = None
loader = None
memory = None


def init():
    global runtime, channel, loader, memory
    runtime = create_runtime()
    channel = AgentChannel()
    channel.bind_runtime(runtime)
    loader = AgentLoader()
    memory = MemoryStore(settings.memory, workspace=os.getcwd()) if settings.memory.enabled else None
    return runtime, channel


# ── HTTP Handler ───────────────────────────────────

class ClientHandler(BaseHTTPRequestHandler):
    """HTTP 请求处理 — 静态文件 + JSON API"""

    def log_message(self, format, *args):
        pass  # 安静模式

    def _send_json(self, data, code=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        # 只对回环页面放行 CORS；公网页面不得读取本机 API
        origin = self.headers.get("Origin")
        if origin and _is_local_origin(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, path):
        html_path = Path(__file__).parent / (path or "index.html")
        if not html_path.exists():
            self.send_error(404)
            return
        body = html_path.read_bytes()
        if path == "room.html":
            meta = (
                f'<head><meta name="room-token" content="{_ROOM_TOKEN}">'
            ).encode("utf-8")
            body = body.replace(b"<head>", meta, 1)
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        if path == "room.html":
            self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _check_room_token(self, path: str) -> bool:
        if not path.startswith("/api/rooms"):
            return True
        if self.headers.get("X-Room-Token", "") == _ROOM_TOKEN:
            return True
        self._send_json({"error": "invalid room token"}, 403)
        return False

    def do_GET(self):
        if not _is_local_host(self.headers.get("Host", "")):
            return self._send_json({"error": "host not allowed"}, 403)
        path = urlparse(self.path).path
        if not self._check_room_token(path):
            return
        if path == "/" or path == "/index.html":
            self._send_html("aiglade.html")
        elif path == "/legacy":
            self._send_html("index.html")
        elif path == "/room" or path == "/room.html":
            self._send_html("room.html")
        elif path == "/api/rooms":
            status = parse_qs(urlparse(self.path).query).get("status", ["active"])[0]
            _run_room(self._handle_list_rooms(status))
        elif path.startswith("/api/rooms/") and path.endswith("/messages"):
            parts = path.split("/")
            room_id = parts[3]
            qs = parse_qs(urlparse(self.path).query)
            since_seq = None
            if qs.get("since_seq"):
                try:
                    since_seq = int(qs["since_seq"][0])
                except ValueError:
                    pass
            query = (qs.get("q") or [""])[0].strip() or None
            _run_room(self._handle_list_messages(room_id, since_seq, query))
        elif path.startswith("/api/rooms/") and path.endswith("/tasks"):
            parts = path.split("/")
            _run_room(self._handle_list_tasks(parts[3]))
        elif path.startswith("/api/rooms/"):
            parts = path.split("/")
            room_id = parts[3]
            _run_room(self._handle_get_room(room_id))
        elif path == "/api/status":
            self._send_json({
                "model": settings.model.model or "auto",
                "platform": settings.model.platform or "auto",
                "privacy": settings.workspace.privacy_mode,
                "memory": settings.memory.enabled,
                "rag": settings.rag.enabled,
                "tool_count": len(runtime.registry),
                "session": runtime.session.id,
                "active_agent": loader.active.name if loader and loader.active else None,
                "agent_count": loader.count if loader else 0,
                "scene_mode": getattr(settings, '_scene_mode', 'rd'),
            })
        elif path == "/api/agents":
            cats = loader.list_categories() if loader else []
            agents_list = []
            if loader:
                for a in loader.list_agents():
                    agents_list.append({
                        "name": a.name, "category": a.category,
                        "description": a.description or "",
                        "description_zh": a.description_zh or "",
                        "tools": a.tools, "emoji": a.emoji or "",
                        "color": a.color or "", "project": a.project or "",
                    })
            self._send_json({
                "categories": [{"name": c, "count": sum(1 for a in agents_list if a["category"] == c)} for c in cats],
                "agents": agents_list,
                "active": loader.active.name if loader and loader.active else None,
            })
        elif path == "/api/memory":
            q = self.path.split("?q=")[-1] if "?q=" in self.path else ""
            hits = memory.recall(q, limit=20) if memory and q else []
            project = memory.project if memory else "rd-cli"
            self._send_json({
                "project": project,
                "hits": hits,
            })
        elif path == "/api/workflows":
            wf_list = []
            for wid, wf in WORKFLOWS.items():
                wf_list.append({
                    "id": wid, "name": wf["name"], "name_en": wf.get("name_en", ""),
                    "icon": wf["icon"], "desc": wf["desc"],
                    "steps": len(wf["steps"]),
                    "agents": sum(len(s["agents"]) for s in wf["steps"]),
                })
            self._send_json({"workflows": wf_list})
        elif path.startswith("/api/workflows/"):
            wf_id = path.split("/")[-1]
            wf = WORKFLOWS.get(wf_id)
            if not wf:
                return self._send_json({"error": "workflow not found"}, 404)
            steps_out = []
            for s in wf["steps"]:
                agents_out = []
                for aname in s["agents"]:
                    a = loader.get(aname) if loader else None
                    agents_out.append({
                        "name": aname, "display": a.name if a else aname,
                        "emoji": a.emoji if a else "🤖",
                        "desc": (a.description_zh or a.description or "")[:60] if a else "",
                        "is_default": aname == s["default"],
                    })
                steps_out.append({
                    "id": s["id"], "name": s["name"], "icon": s["icon"],
                    "desc": s["desc"], "agents": agents_out, "default": s["default"],
                })
            self._send_json({
                "id": wf_id, "name": wf["name"], "icon": wf["icon"],
                "desc": wf["desc"], "steps": steps_out,
            })
        elif path == "/api/config":
            # 加载配置
            config_file = Path.home() / ".aiglade" / "config.json"
            if config_file.exists():
                with open(config_file) as f:
                    config = json.load(f)
                self._send_json(config)
            else:
                self._send_json({"freemodel_api_key": "", "freemodel_base_url": "https://alli.website/v1"})
        else:
            self.send_error(404)

    def do_POST(self):
        if not _is_local_host(self.headers.get("Host", "")):
            return self._send_json({"error": "host not allowed"}, 403)
        path = urlparse(self.path).path
        origin = self.headers.get("Origin")
        if origin and not _is_local_origin(origin):
            return self._send_json(
                {"error": "cross-origin request rejected"}, 403,
            )
        if not self._check_room_token(path):
            return
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(body.decode('utf-8', errors='replace'))
        except json.JSONDecodeError:
            return self._send_json({"error": "invalid JSON"}, 400)

        if path.startswith("/api/rooms/") and path.endswith("/tasks"):
            parts = path.split("/")
            _run_room(self._handle_create_task(parts[3], data))

        elif path.startswith("/api/rooms/") and path.endswith("/emit"):
            parts = path.split("/")
            room_id = parts[3]
            _run_room(self._handle_emit(room_id, data))

        elif path == "/api/chat":
            msg = data.get("message", "").strip()
            if not msg:
                return self._send_json({"error": "message required"}, 400)
            try:
                # 走无工具 chat：带工具 schema 的 Context Pack 会让 mimo 等模型调用 >60s，
                # 纯对话用无工具直连（4s 级）。多轮历史由前端拼接 messages。
                resp = fm_chat([Message(role=Role.USER, content=msg)], settings)
                self._send_json({
                    "reply": resp.content,
                    "model": resp.model or settings.model.model or "auto",
                    "error": None,
                })
            except Exception as e:
                self._send_json({"error": str(e)}, 500)

        elif path == "/api/privacy":
            mode = data.get("mode", "")
            if mode in ("local", "redacted", "full"):
                settings.workspace.privacy_mode = mode
                self._send_json({"ok": True, "privacy": mode})
            else:
                self._send_json({"privacy": settings.workspace.privacy_mode})

        elif path == "/api/model":
            if data.get("model"):
                settings.model.platform = data.get("platform", "")
                settings.model.model = data.get("model", "")
                self._send_json({"model": settings.model.model, "platform": settings.model.platform})
            else:
                self._send_json({"model": settings.model.model or "auto", "platform": settings.model.platform or "auto"})

        elif path == "/api/agent/activate":
            name = data.get("name", "")
            if not name:
                return self._send_json({"error": "name required"}, 400)
            prompt = loader.activate(name)
            if not prompt:
                return self._send_json({"error": f"agent '{name}' not found"}, 404)
            runtime.set_system_prompt(prompt)
            agent = loader.active
            if agent.tools:
                runtime.set_agent_tools(loader.normalize_tools(agent.tools))
            else:
                runtime.set_agent_tools(None)
            if agent.privacy and agent.privacy in ("local", "redacted", "full"):
                settings.workspace.privacy_mode = agent.privacy
            if memory and agent.project:
                memory.project = agent.project
            self._send_json({
                "ok": True,
                "agent": {
                    "name": agent.name, "category": agent.category,
                    "description": agent.description, "tools": agent.tools,
                    "emoji": agent.emoji, "project": agent.project,
                }
            })

        elif path == "/api/agent/deactivate":
            loader.deactivate()
            runtime.set_system_prompt(create_runtime()._system_prompt)
            runtime.set_agent_tools(None)
            if memory:
                memory.project = ""
            self._send_json({"ok": True})

        elif path == "/api/config":
            # 保存配置到 ~/.aiglade/config.json
            config_dir = Path.home() / ".aiglade"
            config_dir.mkdir(parents=True, exist_ok=True)
            config_file = config_dir / "config.json"
            with open(config_file, "w") as f:
                json.dump(data, f, indent=2)
            self._send_json({"ok": True})

        elif path.startswith("/api/workflows/") and path.endswith("/execute"):
            # POST /api/workflows/{id}/execute
            wf_id = path.split("/")[-2]
            wf = WORKFLOWS.get(wf_id)
            if not wf:
                return self._send_json({"error": "workflow not found"}, 404)
            step_id = data.get("step", "")
            agent_name = data.get("agent", "")
            task = data.get("task", "").strip()
            if not task:
                return self._send_json({"error": "task required"}, 400)

            # Find the step and agent
            step = next((s for s in wf["steps"] if s["id"] == step_id), None)
            if not step:
                return self._send_json({"error": f"step '{step_id}' not found"}, 400)

            # Activate the specified agent
            prompt = loader.activate(agent_name)
            if not prompt:
                return self._send_json({"error": f"agent '{agent_name}' not found"}, 400)
            runtime.set_system_prompt(prompt)
            if loader.active and loader.active.tools:
                runtime.set_agent_tools(loader.normalize_tools(loader.active.tools))

            # Build context-aware task
            context_task = (
                f"[WORKFLOW] {wf['name']} → {step['name']}\n"
                f"[ROLE] {step['name']}专员\n"
                f"[TASK] {task}\n"
                f"[INSTRUCTION] 你正在执行上述工作流中的{step['name']}步骤。"
                f"专注于本步骤的职责，完成后输出结构化结果。"
            )

            try:
                resp = channel.send(AgentRequest(method="chat", params={"message": context_task}))
                self._send_json({
                    "ok": True,
                    "workflow": wf_id,
                    "step": step_id,
                    "agent": agent_name,
                    "reply": resp.content,
                    "model": settings.model.model or "auto",
                    "error": resp.error or None,
                })
            except Exception as e:
                self._send_json({"error": str(e)}, 500)

        elif path == "/api/mode":
            mode = data.get("mode", "")
            if mode in ("rd", "mkt", "geo"):
                settings._scene_mode = mode
                self._send_json({"ok": True, "mode": mode})
            else:
                self._send_json({"mode": getattr(settings, '_scene_mode', 'rd')})

        elif path == "/api/clear":
            runtime.new_session("main")
            self._send_json({"ok": True})

        else:
            self._send_json({"error": "not found"}, 404)

    def do_OPTIONS(self):
        if not _is_local_host(self.headers.get("Host", "")):
            return self._send_json({"error": "host not allowed"}, 403)
        origin = self.headers.get("Origin")
        self.send_response(200)
        if origin and _is_local_origin(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header(
                "Access-Control-Allow-Headers", "Content-Type, X-Room-Token",
            )
        self.end_headers()


# ── Room 端点（W2-2）────────────────────────────────

_room_pool = None


# ── Room 异步循环 ─────────────────────────────────
# asyncpg 连接池绑定创建它的 event loop。HTTP handler 是同步线程，
# 若每次 asyncio.run() 新建 loop，池会在旧 loop 上被复用而报
# "another operation is in progress"。这里用一个常驻 loop 承载所有 Room DB 操作。
_room_loop = None
_room_loop_thread = None


def _get_room_loop():
    global _room_loop, _room_loop_thread
    if _room_loop is None:
        loop = asyncio.new_event_loop()
        thread = threading.Thread(
            target=loop.run_forever, name="room-event-loop", daemon=True,
        )
        thread.start()
        _room_loop, _room_loop_thread = loop, thread
    return _room_loop


def _run_room(coro, timeout: float = 60.0):
    return asyncio.run_coroutine_threadsafe(coro, _get_room_loop()).result(timeout)


async def _get_room_pool():
    """懒初始化 asyncpg 池；由 _run_room 在常驻 room event loop 上调用。"""
    global _room_pool
    if _room_pool is None:
        from aiglade_core.agent.room import db as room_db
        _room_pool = await room_db.init_pool()
    return _room_pool


async def _resolve_human_role(pool, room_id):
    """找 Room 内 human role（单租户阶段取第一个）。"""
    import asyncpg
    from uuid import UUID as _UUID
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT id, display_name FROM room_roles "
            "WHERE room_id = $1 AND role_type = 'human' AND left_at IS NULL "
            "LIMIT 1",
            _UUID(str(room_id)),
        )
    return (row["id"], row["display_name"]) if row else (None, None)


def _msg_to_dict(m):
    return {
        "id": str(m.id), "seq": m.seq, "kind": m.kind.value,
        "from_role_id": str(m.from_role_id),
        "to_role_ids": [str(x) for x in m.to_role_ids],
        "content": m.content, "instruct": m.instruct,
        "token_used": m.token_used,
        "parent_message_id": str(m.parent_message_id) if m.parent_message_id else None,
        "trace_id": m.trace_id, "created_at": m.created_at.isoformat(),
    }


async def _handle_list_rooms(self, status="active"):
    from aiglade_core.agent.room import db as room_db
    pool = await _get_room_pool()
    if status == "all":
        rooms = await room_db.list_rooms(pool, status=None, limit=200)
    elif status in ("active", "paused", "closed"):
        rooms = await room_db.list_rooms(pool, status=status, limit=200)
    else:
        rooms = await room_db.list_rooms(pool, status="active", limit=200)
    self._send_json({
        "rooms": [
            {"id": str(r.id), "name": r.name, "goal": r.goal,
             "status": r.status, "budget_tokens": r.budget_tokens,
             "created_at": r.created_at.isoformat()}
            for r in rooms
        ]
    })


async def _handle_get_room(self, room_id):
    from uuid import UUID as _UUID
    from aiglade_core.agent.room import db as room_db
    pool = await _get_room_pool()
    try:
        rid = _UUID(str(room_id))
    except ValueError:
        return self._send_json({"error": "invalid room id"}, 400)
    room = await room_db.get_room(pool, rid)
    if not room:
        return self._send_json({"error": "room not found"}, 404)
    # 列出 roles
    async with pool.acquire() as conn:
        role_rows = await conn.fetch(
            "SELECT id, display_name, role_type, instance_id FROM room_roles "
            "WHERE room_id = $1 AND left_at IS NULL",
            rid,
        )
    self._send_json({
        "id": str(room.id), "name": room.name, "goal": room.goal,
        "status": room.status, "budget_tokens": room.budget_tokens,
        "created_at": room.created_at.isoformat(),
        "roles": [
            {"id": str(r["id"]), "display_name": r["display_name"],
             "role_type": r["role_type"], "instance_id": r["instance_id"]}
            for r in role_rows
        ],
    })


async def _handle_list_messages(self, room_id, since_seq, query=None):
    from uuid import UUID as _UUID
    from aiglade_core.agent.room.message_bus import (
        list_messages as _list, search_messages as _search,
    )
    pool = await _get_room_pool()
    try:
        rid = _UUID(str(room_id))
    except ValueError:
        return self._send_json({"error": "invalid room id"}, 400)
    if query:
        msgs = await _search(pool, rid, query, limit=200)
    else:
        msgs = await _list(pool, rid, since_seq=since_seq, limit=200)
    self._send_json({"messages": [_msg_to_dict(m) for m in msgs]})


async def _handle_emit(self, room_id, data):
    from uuid import UUID as _UUID
    from aiglade_core.agent.room.message_bus import emit as _emit
    from aiglade_core.agent.room.models import (
        MessageKind, RoomRole, RoleType,
    )
    from datetime import datetime, timezone
    pool = await _get_room_pool()
    try:
        rid = _UUID(str(room_id))
    except ValueError:
        return self._send_json({"error": "invalid room id"}, 400)
    role_id, display_name = await _resolve_human_role(pool, rid)
    if not role_id:
        return self._send_json({"error": "no human role in room"}, 400)
    content = data.get("content", "").strip()
    if not content:
        return self._send_json({"error": "content required"}, 400)
    human_role = RoomRole(
        id=role_id, room_id=rid, role_type=RoleType.HUMAN,
        display_name=display_name, joined_at=datetime.now(timezone.utc),
    )
    try:
        kind = MessageKind(data.get("kind", "user→cli"))
    except ValueError:
        kind = MessageKind.USER_TO_CLI
    target_ids = data.get("to_role_ids") or []
    if not target_ids:
        async with pool.acquire() as conn:
            target_rows = await conn.fetch(
                "SELECT id FROM room_roles "
                "WHERE room_id = $1 AND role_type IN ('cli', 'skill') "
                "AND left_at IS NULL",
                rid,
            )
        target_ids = [r["id"] for r in target_rows]
    from aiglade_core.agent.room.message_bus import RoomClosed, RoomNotFound
    try:
        msg = await _emit(
            pool, rid, human_role, kind, content,
            to_role_ids=target_ids,
            token_used=data.get("token_used", 0),
        )
    except (RoomClosed, RoomNotFound) as exc:
        return self._send_json({"error": str(exc)}, 400)
    self._send_json({"ok": True, "message": _msg_to_dict(msg)})


def _task_to_dict(t):
    return {
        "id": str(t.id), "room_id": str(t.room_id),
        "title": t.title, "description": t.description,
        "assigned_role_id": str(t.assigned_role_id) if t.assigned_role_id else None,
        "status": t.status.value,
        "depends_on": [str(x) for x in t.depends_on],
        "result_message_id": str(t.result_message_id) if t.result_message_id else None,
        "created_at": t.created_at.isoformat(),
        "started_at": t.started_at.isoformat() if t.started_at else None,
        "completed_at": t.completed_at.isoformat() if t.completed_at else None,
    }


async def _handle_list_tasks(self, room_id):
    from uuid import UUID as _UUID
    from aiglade_core.agent.room import db as room_db
    pool = await _get_room_pool()
    try:
        rid = _UUID(str(room_id))
    except ValueError:
        return self._send_json({"error": "invalid room id"}, 400)
    tasks = await room_db.list_tasks(pool, rid)
    self._send_json({"tasks": [_task_to_dict(t) for t in tasks]})


async def _handle_create_task(self, room_id, data):
    from datetime import datetime, timezone
    from uuid import UUID as _UUID
    from aiglade_core.agent.room import db as room_db
    from aiglade_core.agent.room.message_bus import emit as _emit
    from aiglade_core.agent.room.models import MessageKind, RoomRole, RoleType

    pool = await _get_room_pool()
    try:
        rid = _UUID(str(room_id))
    except ValueError:
        return self._send_json({"error": "invalid room id"}, 400)

    title = (data.get("title") or "").strip()
    if not title:
        return self._send_json({"error": "title required"}, 400)
    try:
        role_id = _UUID(str(data.get("assigned_role_id")))
    except (TypeError, ValueError):
        return self._send_json({"error": "assigned_role_id required"}, 400)

    depends_on = []
    for dep in data.get("depends_on") or []:
        try:
            depends_on.append(_UUID(str(dep)))
        except ValueError:
            return self._send_json({"error": f"invalid depends_on: {dep}"}, 400)

    async with pool.acquire() as conn:
        role_row = await conn.fetchrow(
            "SELECT display_name FROM room_roles "
            "WHERE id = $1 AND room_id = $2 AND role_type = 'cli' "
            "AND left_at IS NULL",
            role_id, rid,
        )
    if not role_row:
        return self._send_json({"error": "role not found in room"}, 400)

    try:
        task = await room_db.create_task(
            pool, rid, title, data.get("description") or "",
            assigned_role_id=role_id, depends_on=depends_on,
        )
    except ValueError as exc:
        return self._send_json({"error": str(exc)}, 400)

    human_id, human_name = await _resolve_human_role(pool, rid)
    if human_id:
        human_role = RoomRole(
            id=human_id, room_id=rid, role_type=RoleType.HUMAN,
            display_name=human_name, joined_at=datetime.now(timezone.utc),
        )
        await _emit(
            pool, rid, human_role, MessageKind.SYSTEM,
            f"任务已创建：{title} → {role_row['display_name']}",
        )

    self._send_json({"ok": True, "task": _task_to_dict(task)})


# 让 _handle_* 能用 self
ClientHandler._handle_list_rooms = _handle_list_rooms
ClientHandler._handle_get_room = _handle_get_room
ClientHandler._handle_list_messages = _handle_list_messages
ClientHandler._handle_emit = _handle_emit
ClientHandler._handle_list_tasks = _handle_list_tasks
ClientHandler._handle_create_task = _handle_create_task


# ── 入口 ───────────────────────────────────────────

def main():
    import argparse
    parser = argparse.ArgumentParser(description="rd-cli Web 客户端")
    parser.add_argument("--port", type=int, default=8765, help="HTTP 端口 (默认 8765)")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址")
    args = parser.parse_args()

    print("rd-cli Web 客户端启动中...")
    init()
    print(f"  模型: {settings.model.model or 'auto'} @ {settings.model.platform or 'auto'}")
    print(f"  隐私: {settings.workspace.privacy_mode}")
    print(f"  工具: {len(runtime.registry)} 个")
    print(f"\n  rd-cli Web > http://{args.host}:{args.port}\n")

    server = HTTPServer((args.host, args.port), ClientHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n再见！")
        server.shutdown()


if __name__ == "__main__":
    main()
