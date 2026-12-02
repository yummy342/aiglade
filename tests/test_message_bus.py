"""message_bus 单测 — 事务 + 权限校验 + budget 熔断

用 mock asyncpg.Pool，避免引入 testcontainers。
运行：pytest tests/test_message_bus.py -v
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from aiglade_core.agent.room.message_bus import (
    InvalidVisibility,
    RoomNotFound,
    TokenBudgetExceeded,
    emit,
)
from aiglade_core.agent.room.models import MessageKind, RoleType, RoomRole


NOW = datetime.now(timezone.utc)


class _FakeTransaction:
    async def __aenter__(self):
        return None

    async def __aexit__(self, *args):
        return None


def _make_pool(*, room_exists=True, used=0, budget=1000):
    """构造 mock asyncpg.Pool，模拟 emit() 内部调用。"""
    conn = MagicMock()
    conn.transaction = lambda: _FakeTransaction()

    state = {"insert_seq": 0}

    async def fetchrow(sql, *args):
        if "FROM rooms" in sql:
            if not room_exists:
                return None
            return {"budget_tokens": budget, "status": "active"}
        if "INSERT INTO room_messages" in sql and "RETURNING" in sql:
            state["insert_seq"] += 1
            return {
                "id": args[0] if args else uuid4(),
                "seq": state["insert_seq"],
                "created_at": NOW,
            }
        return None

    async def fetchval(sql, *args):
        if "SUM(token_used)" in sql:
            return used
        return None

    async def execute(sql, *args):
        return None

    conn.fetchrow = fetchrow
    conn.fetchval = fetchval
    conn.execute = execute

    pool = MagicMock()
    pool.acquire = lambda: _FakeAcquire(conn)
    return pool


class _FakeAcquire:
    def __init__(self, conn):
        self.conn = conn

    async def __aenter__(self):
        return self.conn

    async def __aexit__(self, *args):
        return None


def _make_skill_role() -> RoomRole:
    return RoomRole(
        id=uuid4(), room_id=uuid4(), role_type=RoleType.SKILL,
        display_name="crawler", joined_at=NOW,
    )


def _make_human_role() -> RoomRole:
    return RoomRole(
        id=uuid4(), room_id=uuid4(), role_type=RoleType.HUMAN,
        display_name="yummy", joined_at=NOW,
    )


# ─── 权限校验 ────────────────────────────────────────────────────


def test_broker_payload_shape():
    import json

    from aiglade_core.agent.room.broker import build_payload

    data = json.loads(build_payload("room-1", 42, "task"))
    assert data == {"room_id": "room-1", "seq": 42, "kind": "task"}


def test_redact_instruct_recursive():
    from aiglade_core.agent.room.message_bus import redact_instruct

    obj = {
        "api_key": "x",
        "nested": {"token": "y", "ok": 1},
        "arr": [{"password": "z"}],
    }
    out = redact_instruct(obj, ["api_key", "token", "password"])
    assert out == {
        "api_key": "***",
        "nested": {"token": "***", "ok": 1},
        "arr": [{"password": "***"}],
    }


class TestEmitVisibility:
    @pytest.mark.asyncio
    async def test_skill_broadcast_rejected(self):
        pool = _make_pool()
        skill = _make_skill_role()
        with pytest.raises(InvalidVisibility):
            await emit(pool, skill.room_id, skill,
                       MessageKind.SKILL_RESULT, "x")

    @pytest.mark.asyncio
    async def test_skill_directed_ok(self):
        pool = _make_pool()
        skill = _make_skill_role()
        msg = await emit(
            pool, skill.room_id, skill,
            MessageKind.SKILL_RESULT, "x",
            to_role_ids=[uuid4()],
        )
        assert msg.kind == MessageKind.SKILL_RESULT

    @pytest.mark.asyncio
    async def test_human_broadcast_allowed(self):
        pool = _make_pool()
        human = _make_human_role()
        msg = await emit(
            pool, human.room_id, human,
            MessageKind.USER_TO_CLI, "go",
        )
        assert msg.content == "go"


# ─── Room 不存在 ────────────────────────────────────────────────


class TestEmitRoomNotFound:
    @pytest.mark.asyncio
    async def test_missing_room_raises(self):
        pool = _make_pool(room_exists=False)
        human = _make_human_role()
        with pytest.raises(RoomNotFound):
            await emit(pool, human.room_id, human,
                       MessageKind.USER_TO_CLI, "x")


# ─── Token budget 熔断 ──────────────────────────────────────────


class TestEmitBudget:
    @pytest.mark.asyncio
    async def test_under_budget_ok(self):
        pool = _make_pool(used=100, budget=1000)
        human = _make_human_role()
        msg = await emit(
            pool, human.room_id, human,
            MessageKind.USER_TO_CLI, "x", token_used=50,
        )
        assert msg.token_used == 50

    @pytest.mark.asyncio
    async def test_over_budget_raises(self):
        pool = _make_pool(used=950, budget=1000)
        human = _make_human_role()
        with pytest.raises(TokenBudgetExceeded):
            await emit(
                pool, human.room_id, human,
                MessageKind.USER_TO_CLI, "x", token_used=100,
            )