"""Room 事件 broker —— PostgreSQL LISTEN/NOTIFY

不引入额外中间件：复用 Room 必需的 PG。

- 发布：写消息/任务的事务内执行 `pg_notify('room_events', payload)`，
  事务提交后才会真正投递，回滚不会误发。
- 订阅：每个 worker 用独立连接 `LISTEN room_events`，收到本 room 事件后
  唤醒消费循环；轮询 interval 仅作兜底。

payload: {"room_id": "...", "seq": N, "kind": "message"|"task"}
"""

from __future__ import annotations

import asyncio
import json
from uuid import UUID

import asyncpg

CHANNEL = "room_events"


def build_payload(room_id: UUID | str, seq: int = 0, kind: str = "message") -> str:
    return json.dumps(
        {"room_id": str(room_id), "seq": int(seq or 0), "kind": kind},
        ensure_ascii=False,
    )


async def publish(
    conn: asyncpg.Connection,
    room_id: UUID | str,
    seq: int = 0,
    kind: str = "message",
) -> None:
    """在当前连接/事务内发布事件（事务回滚则事件不投递）。"""
    await conn.execute(
        "SELECT pg_notify($1, $2)", CHANNEL, build_payload(room_id, seq, kind),
    )


class RoomNotifier:
    """订阅单 Room 事件；wait() 在收到事件或超时后返回。"""

    def __init__(self, pool: asyncpg.Pool, room_id: UUID | str):
        self.pool = pool
        self.room_id = str(room_id)
        self._conn: asyncpg.Connection | None = None
        self._event = asyncio.Event()

    async def start(self) -> None:
        if self._conn is None:
            self._conn = await self.pool.acquire()
            await self._conn.add_listener(CHANNEL, self._on_notify)

    async def stop(self) -> None:
        if self._conn is not None:
            try:
                await self._conn.remove_listener(CHANNEL, self._on_notify)
            finally:
                await self.pool.release(self._conn)
                self._conn = None

    async def __aenter__(self) -> "RoomNotifier":
        await self.start()
        return self

    async def __aexit__(self, *_exc) -> None:
        await self.stop()

    def _on_notify(self, _conn, _pid, _channel, payload: str) -> None:
        try:
            event = json.loads(payload)
        except (TypeError, ValueError):
            return
        if not isinstance(event, dict):
            return
        if event.get("room_id") == self.room_id:
            self._event.set()

    async def wait(self, timeout: float) -> None:
        """等待事件；超时视为兜底轮询。"""
        try:
            await asyncio.wait_for(self._event.wait(), timeout)
        except asyncio.TimeoutError:
            pass
        finally:
            self._event.clear()
