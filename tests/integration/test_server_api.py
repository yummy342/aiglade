"""server.py Room API 集成测试

启动真实 HTTP 服务子进程，验证 token、搜索、任务创建。
需要 PG：AIGLADE_PG_DSN 指向测试库。
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from aiglade_core.agent.room import db, launcher
from aiglade_core.agent.room.message_bus import emit
from aiglade_core.agent.room.models import MessageKind

PROJECT = Path(__file__).resolve().parents[2]
PG_DSN = os.environ.get(
    "AIGLADE_PG_DSN",
    "postgresql://aiglade@127.0.0.1:5432/aiglade",
)


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def _http(url: str, data: str | None = None, headers: dict | None = None):
    body = data.encode("utf-8") if data is not None else None
    request = urllib.request.Request(
        url, data=body, headers=headers or {},
        method="POST" if body is not None else "GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


@pytest.mark.asyncio
async def test_server_room_api():
    pool = await db.init_pool()
    proc = None
    room = None
    try:
        room = await db.create_room(pool, name="api", goal="test")
        human = await db.add_role(pool, room.id, "human", "yummy")
        await db.register_agent(
            pool, launcher.resolve_agent_definition("hermes", "cli"),
        )
        cli = await db.add_role(
            pool, room.id, "cli", "hermes1",
            agent_id="hermes", instance_id="hermes1",
        )
        await emit(pool, room.id, human, MessageKind.USER_TO_CLI,
                   "server api unique", to_role_ids=[cli.id])

        port = _free_port()
        env = os.environ.copy()
        env["AIGLADE_PG_DSN"] = PG_DSN
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.Popen(
            [sys.executable, "-m", "aiglade_core.client.server", "--port", str(port)],
            cwd=str(PROJECT), env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        base = f"http://127.0.0.1:{port}"

        html = ""
        for _ in range(80):
            try:
                status, html = await asyncio.to_thread(_http, base + "/room")
                if status == 200:
                    break
            except OSError:
                pass
            await asyncio.sleep(0.2)
        match = re.search(r'name="room-token" content="([^"]+)"', html)
        assert match, "room token meta missing"
        token = match.group(1)

        status, _ = await asyncio.to_thread(_http, base + "/api/rooms")
        assert status == 403

        auth = {"X-Room-Token": token}
        status, body = await asyncio.to_thread(
            _http, base + "/api/rooms", None, auth,
        )
        assert status == 200
        assert any(r["id"] == str(room.id) for r in json.loads(body)["rooms"])

        status, body = await asyncio.to_thread(
            _http, base + f"/api/rooms/{room.id}/messages?q=server%20api",
            None, auth,
        )
        assert status == 200
        assert len(json.loads(body)["messages"]) == 1

        headers = {**auth, "Content-Type": "application/json"}
        status, body = await asyncio.to_thread(
            _http, base + f"/api/rooms/{room.id}/tasks",
            json.dumps({
                "title": "api task",
                "assigned_role_id": str(cli.id),
            }),
            headers,
        )
        assert status == 200
        assert json.loads(body)["ok"] is True
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
        if room is not None:
            await db.close_room(pool, room.id)
        await db.close_pool(pool)
