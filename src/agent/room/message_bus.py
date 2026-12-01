"""RoomMessage 统一入口

所有 CLI / Skill / Human 消息都走 emit()：
    - 事务包裹（PG 原子性）
    - 权限校验（Skill 不能 broadcast）
    - Token budget 检查（80% 警告 / 100% 熔断）
    - 结构化日志（trace_id 贯穿）
    - seq 由 PG BIGSERIAL 自动生成

对应 docs/design/2026-08-05-room-mvp-design.md §七 + §十.1。
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import asyncpg

from . import broker
from .models import MessageKind, RoomMessage, RoomRole

logger = logging.getLogger("aiglade.room.message_bus")

_DEFAULT_REDACT_KEYS = ["api_key", "password", "token"]
_redact_cache: list[str] | None = None


def _redact_keys() -> list[str]:
    """[room.message] redact_keys，读取一次后缓存。"""
    global _redact_cache
    if _redact_cache is not None:
        return _redact_cache
    keys = list(_DEFAULT_REDACT_KEYS)
    project_root = Path(__file__).resolve().parents[3]
    for path in (Path.home() / ".aiglade" / "config.toml",
                 project_root / "config.toml"):
        if not path.exists():
            continue
        try:
            import tomllib
            with open(path, "rb") as f:
                cfg = tomllib.load(f)
            configured = cfg.get("room", {}).get("message", {}).get("redact_keys")
            if isinstance(configured, list):
                keys = [str(k) for k in configured]
            break
        except (OSError, ValueError, ImportError):
            continue
    _redact_cache = keys
    return keys


def redact_instruct(value: Any, keys: list[str] | None = None) -> Any:
    """递归替换 instruct 中敏感字段的值。"""
    key_set = {k.lower() for k in (keys or _redact_keys())}
    if isinstance(value, dict):
        return {
            k: ("***" if str(k).lower() in key_set else redact_instruct(v, keys))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact_instruct(v, keys) for v in value]
    return value


class RoomError(Exception):
    """Room 相关错误的基类。"""


class InvalidVisibility(RoomError):
    """Skill agent 尝试广播给所有 role。"""


class TokenBudgetExceeded(RoomError):
    """Room token 预算耗尽。"""


class RoomNotFound(RoomError):
    """room_id 不存在。"""


class RoomClosed(RoomError):
    """Room 已关闭，不能继续写入。"""


class _BudgetBreach(Exception):
    """内部信号：预算耗尽，需回滚后独立提交关闭动作。"""

    def __init__(self, projected: int, budget: int):
        self.projected = projected
        self.budget = budget


async def emit(
    pool: asyncpg.Pool,
    room_id: UUID,
    from_role: RoomRole,
    kind: MessageKind,
    content: str,
    *,
    to_role_ids: list[UUID] | None = None,
    instruct: dict | None = None,
    parent_message_id: UUID | None = None,
    artifacts: dict[str, str] | None = None,
    token_used: int = 0,
    trace_id: str | None = None,
) -> RoomMessage:
    """统一 emit 入口。

    Raises:
        RoomNotFound: room_id 不存在
        InvalidVisibility: Skill agent 尝试 broadcast
        TokenBudgetExceeded: Room budget 耗尽
    """
    start = time.time()
    instruct = redact_instruct(instruct or {})
    artifacts = artifacts or {}

    # ─── 业务校验（事务外层做） ───
    if from_role.role_type.value == "skill" and not to_role_ids:
        raise InvalidVisibility(
            f"Skill agent {from_role.display_name} must specify to_role_ids"
        )

    async with pool.acquire() as conn:
        try:
            async with conn.transaction():
                # 1. Room 存在 + budget 检查
                room = await conn.fetchrow(
                    "SELECT budget_tokens, status FROM rooms WHERE id = $1 FOR UPDATE",
                    room_id,
                )
                if not room:
                    raise RoomNotFound(f"Room {room_id} not found")
                if room["status"] != "active":
                    raise RoomClosed(f"Room {room_id} is {room['status']}")

                used = await conn.fetchval(
                    "SELECT COALESCE(SUM(token_used), 0) FROM room_messages WHERE room_id = $1",
                    room_id,
                )
                projected = used + token_used
                budget = room["budget_tokens"]

                if projected >= budget:
                    # 100% 熔断：事务回滚后另起事务关闭 Room（否则 close 随回滚丢失）
                    raise _BudgetBreach(projected, budget)

                # 80% 警告：发 SYSTEM 消息（不阻塞）
                if projected >= budget * 0.8 and used < budget * 0.8:
                    warn_seq = await conn.fetchval(
                        """
                        INSERT INTO room_messages
                          (room_id, from_role_id, kind, content)
                        VALUES ($1, $2, 'system', $3)
                        RETURNING seq
                        """,
                        room_id, from_role.id,
                        f"Token usage at {projected}/{budget} (80% threshold)",
                    )
                    await broker.publish(conn, room_id, warn_seq, "message")

                # 2. 插入主消息（seq 由 PG BIGSERIAL 自动生成）
                row = await conn.fetchrow(
                    """
                    INSERT INTO room_messages
                      (id, room_id, trace_id, from_role_id, to_role_ids, kind,
                       content, instruct, parent_message_id, artifacts, token_used)
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb, $9, $10::jsonb, $11)
                    RETURNING id, seq, created_at
                    """,
                    uuid4(), room_id, trace_id, from_role.id,
                    to_role_ids or [], kind.value, content,
                    json.dumps(instruct), parent_message_id,
                    json.dumps(artifacts), token_used,
                )
                await broker.publish(conn, room_id, row["seq"], "message")
        except _BudgetBreach as breach:
            # 熔断落库必须独立提交：关闭 Room + SYSTEM 消息
            async with conn.transaction():
                await conn.execute(
                    "UPDATE rooms SET status='closed', closed_at=NOW() "
                    "WHERE id = $1 AND status != 'closed'",
                    room_id,
                )
                closed_seq = await conn.fetchval(
                    """
                    INSERT INTO room_messages
                      (room_id, from_role_id, kind, content)
                    VALUES ($1, $2, 'system', $3)
                    RETURNING seq
                    """,
                    room_id, from_role.id,
                    f"Token budget exceeded ({breach.projected}/{breach.budget}); "
                    "Room closed",
                )
                await broker.publish(conn, room_id, closed_seq, "message")
            raise TokenBudgetExceeded(
                f"Room {room_id} budget exceeded "
                f"({breach.projected}/{breach.budget})"
            ) from None

    msg = RoomMessage(
        id=row["id"],
        room_id=room_id,
        seq=row["seq"],
        trace_id=trace_id,
        from_role_id=from_role.id,
        to_role_ids=to_role_ids or [],
        kind=kind,
        content=content,
        instruct=instruct,
        artifacts=artifacts,
        created_at=row["created_at"],
        token_used=token_used,
        parent_message_id=parent_message_id,
    )

    # ─── 结构化日志（§十.1） ───
    logger.info("room.emit", extra={
        "room_id": str(room_id),
        "seq": msg.seq,
        "kind": kind.value,
        "from_role": from_role.display_name,
        "token_used": token_used,
        "trace_id": trace_id,
        "latency_ms": (time.time() - start) * 1000,
    })

    return msg


async def list_messages(
    pool: asyncpg.Pool,
    room_id: UUID,
    since_seq: int | None = None,
    limit: int = 100,
    ascending: bool = False,
) -> list[RoomMessage]:
    """按 seq 拉取（cursor-based）。

    ascending=True 供 runner 这类前向消费者使用，保证积压时从最早未读开始，
    不会像 DESC + LIMIT 那样只取最新 N 条而跳过中间消息。
    """
    order = "ASC" if ascending else "DESC"
    async with pool.acquire() as conn:
        if since_seq is None:
            rows = await conn.fetch(
                f"""
                SELECT id, room_id, seq, trace_id, from_role_id, to_role_ids,
                       kind, content, instruct, visible_to_role_ids,
                       created_at, token_used, parent_message_id, artifacts
                FROM room_messages
                WHERE room_id = $1
                ORDER BY seq {order}
                LIMIT $2
                """,
                room_id, limit,
            )
        else:
            rows = await conn.fetch(
                f"""
                SELECT id, room_id, seq, trace_id, from_role_id, to_role_ids,
                       kind, content, instruct, visible_to_role_ids,
                       created_at, token_used, parent_message_id, artifacts
                FROM room_messages
                WHERE room_id = $1 AND seq > $2
                ORDER BY seq {order}
                LIMIT $3
                """,
                room_id, since_seq, limit,
            )
        return [_row_to_msg(r) for r in rows]


async def search_messages(
    pool: asyncpg.Pool,
    room_id: UUID,
    query: str,
    limit: int = 50,
) -> list[RoomMessage]:
    """内容子串搜索，按 seq 倒序。中文用 ILIKE，比 simple FTS 更可靠。"""
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id, room_id, seq, trace_id, from_role_id, to_role_ids,
                   kind, content, instruct, visible_to_role_ids,
                   created_at, token_used, parent_message_id, artifacts
            FROM room_messages
            WHERE room_id = $1
              AND position(lower($2) in lower(content)) > 0
            ORDER BY seq DESC
            LIMIT $3
            """,
            room_id, query, limit,
        )
        return [_row_to_msg(r) for r in rows]


def _row_to_msg(row: Any) -> RoomMessage:
    return RoomMessage(
        id=row["id"],
        room_id=row["room_id"],
        seq=row["seq"],
        trace_id=row["trace_id"],
        from_role_id=row["from_role_id"],
        to_role_ids=list(row["to_role_ids"]),
        kind=MessageKind(row["kind"]),
        content=row["content"],
        instruct=row["instruct"] if isinstance(row["instruct"], dict)
                  else json.loads(row["instruct"]),
        visible_to_role_ids=list(row["visible_to_role_ids"])
                             if row["visible_to_role_ids"] is not None else None,
        created_at=row["created_at"],
        token_used=row["token_used"],
        parent_message_id=row["parent_message_id"],
        artifacts=row["artifacts"] if isinstance(row["artifacts"], dict)
                   else json.loads(row["artifacts"]),
    )