"""Room 端到端集成测试

需要 PG：
    docker compose up -d
    export AIGLADE_PG_DSN=postgresql://aiglade:aiglade@localhost:5432/aiglade
    pytest tests/integration/test_room_e2e.py -v

对应 W1 Day 10 验收。
"""

from __future__ import annotations

import os
from datetime import datetime, timezone

import asyncpg
import pytest

from src.agent.room import db
from src.agent.room.message_bus import emit, list_messages
from src.agent.room.models import MessageKind, RoleType, RoomRole


PG_DSN = os.environ.get(
    "AIGLADE_PG_DSN",
    "postgresql://aiglade:aiglade@localhost:5432/aiglade",
)


@pytest.fixture
async def pool():
    pool = await asyncpg.create_pool(dsn=PG_DSN, min_size=1, max_size=2)
    schema_sql = db.SCHEMA_FILE.read_text(encoding="utf-8")
    async with pool.acquire() as conn:
        await conn.execute(schema_sql)
    yield pool
    await pool.close()


async def _make_role(pool, room_id, role_type, display_name, **kw):
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO room_roles
              (room_id, agent_id, role_type, display_name, instance_id)
            VALUES ($1, $2, $3, $4, $5)
            RETURNING id
            """,
            room_id, kw.get("agent_id"), role_type, display_name,
            kw.get("instance_id"),
        )
    return RoomRole(
        id=row["id"], room_id=room_id,
        role_type=RoleType(role_type), display_name=display_name,
        joined_at=datetime.now(timezone.utc), **kw,
    )


@pytest.mark.asyncio
async def test_e2e_5_messages(pool):
    room = await db.create_room(pool, name="e2e", goal="test")
    try:
        human = await _make_role(pool, room.id, "human", "yummy")
        cli = await _make_role(pool, room.id, "cli", "hermes1",
                               agent_id="hermes", instance_id="hermes1")
        skill = await _make_role(pool, room.id, "skill", "echo",
                                 agent_id="echo")

        m1 = await emit(pool, room.id, human, MessageKind.USER_TO_CLI,
                        "echo 测试", to_role_ids=[cli.id])
        m2 = await emit(pool, room.id, cli, MessageKind.CLI_THINKING,
                        "调 echo skill")
        m3 = await emit(pool, room.id, cli, MessageKind.CLI_TO_SKILL,
                        "echo 你好", to_role_ids=[skill.id],
                        parent_message_id=m2.id)
        m4 = await emit(pool, room.id, skill, MessageKind.SKILL_RESULT,
                        "echo: 你好", to_role_ids=[cli.id],
                        parent_message_id=m3.id)
        m5 = await emit(pool, room.id, cli, MessageKind.CLI_TO_USER,
                        "echo 已执行", to_role_ids=[human.id],
                        parent_message_id=m4.id, token_used=42)

        assert [m.seq for m in (m1, m2, m3, m4, m5)] == [1, 2, 3, 4, 5]

        msgs = await list_messages(pool, room.id, limit=10)
        assert len(msgs) == 5
        assert msgs[0].seq == 5
        assert msgs[-1].seq == 1
        assert m5.token_used == 42
    finally:
        await db.close_room(pool, room.id)


@pytest.mark.asyncio
async def test_skill_broadcast_blocked(pool):
    from src.agent.room.message_bus import InvalidVisibility
    room = await db.create_room(pool, name="block-test", goal="test")
    try:
        skill = await _make_role(pool, room.id, "skill", "echo",
                                 agent_id="echo")
        with pytest.raises(InvalidVisibility):
            await emit(pool, room.id, skill, MessageKind.SKILL_RESULT, "x")
    finally:
        await db.close_room(pool, room.id)


@pytest.mark.asyncio
async def test_budget_close_room(pool):
    from src.agent.room.message_bus import TokenBudgetExceeded
    room = await db.create_room(pool, name="budget-test", goal="test",
                                budget_tokens=100)
    try:
        human = await _make_role(pool, room.id, "human", "yummy")
        await emit(pool, room.id, human, MessageKind.USER_TO_CLI,
                   "warm up", token_used=60)
        with pytest.raises(TokenBudgetExceeded):
            await emit(pool, room.id, human, MessageKind.USER_TO_CLI,
                       "boom", token_used=50)
        room_now = await db.get_room(pool, room.id)
        assert room_now.status == "closed"
    finally:
        await db.close_room(pool, room.id)