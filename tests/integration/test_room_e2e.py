"""Room 端到端集成测试

需要 PG：
    docker compose up -d
    export AIGLADE_PG_DSN=postgresql://aiglade:aiglade@localhost:5432/aiglade
    pytest tests/integration/test_room_e2e.py -v

对应 W1 Day 10 验收。
"""

from __future__ import annotations

import os

import asyncpg
import pytest

from aiglade_core.agent.room import db
from aiglade_core.agent.room.message_bus import emit, list_messages
from aiglade_core.agent.room.models import MessageKind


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
    agent_id = kw.get("agent_id")
    if agent_id:
        from aiglade_core.agent.room import launcher
        await db.register_agent(
            pool, launcher.resolve_agent_definition(agent_id, role_type),
        )
    return await db.add_role(
        pool, room_id, role_type, display_name,
        agent_id=agent_id, instance_id=kw.get("instance_id"),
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

        # seq 是全局 BIGSERIAL，同一 Room 内必须连续递增（不假设从 1 开始）
        base = m1.seq
        assert [m.seq for m in (m1, m2, m3, m4, m5)] == list(range(base, base + 5))

        msgs = await list_messages(pool, room.id, limit=10)
        assert len(msgs) == 5
        assert msgs[0].seq == base + 4
        assert msgs[-1].seq == base
        assert m5.token_used == 42
    finally:
        await db.close_room(pool, room.id)


@pytest.mark.asyncio
async def test_skill_broadcast_blocked(pool):
    from aiglade_core.agent.room.message_bus import InvalidVisibility
    room = await db.create_room(pool, name="block-test", goal="test")
    try:
        skill = await _make_role(pool, room.id, "skill", "echo",
                                 agent_id="echo")
        with pytest.raises(InvalidVisibility):
            await emit(pool, room.id, skill, MessageKind.SKILL_RESULT, "x")
    finally:
        await db.close_room(pool, room.id)


@pytest.mark.asyncio
async def test_list_messages_ascending(pool):
    room = await db.create_room(pool, name="asc", goal="test")
    try:
        human = await _make_role(pool, room.id, "human", "yummy")
        seqs = []
        for i in range(3):
            m = await emit(pool, room.id, human, MessageKind.USER_TO_CLI,
                           f"m{i}")
            seqs.append(m.seq)
        msgs = await list_messages(
            pool, room.id, since_seq=0, limit=10, ascending=True,
        )
        assert [m.seq for m in msgs] == seqs
    finally:
        await db.close_room(pool, room.id)


@pytest.mark.asyncio
async def test_claim_dependency_gating(pool):
    room = await db.create_room(pool, name="dag", goal="test")
    try:
        cli = await _make_role(pool, room.id, "cli", "worker",
                               agent_id="hermes", instance_id="worker")
        a = await db.create_task(pool, room.id, "A", assigned_role_id=cli.id)
        b = await db.create_task(pool, room.id, "B", assigned_role_id=cli.id,
                                 depends_on=[a.id])

        t1 = await db.claim_next_task(pool, room.id, cli.id)
        assert t1 is not None and t1.id == a.id
        # B 依赖未完成的 A，不能被领取
        assert await db.claim_next_task(pool, room.id, cli.id) is None

        await db.complete_task(pool, a.id)
        t2 = await db.claim_next_task(pool, room.id, cli.id)
        assert t2 is not None and t2.id == b.id

        await db.fail_task(pool, b.id)
        assert (await db.get_task(pool, b.id)).status.value == "failed"
    finally:
        await db.close_room(pool, room.id)


@pytest.mark.asyncio
async def test_skill_worker_roundtrip(pool):
    import sys

    from aiglade_core.agent.room import launcher
    from aiglade_core.agent.room.backends import SubCliBackend
    from aiglade_core.agent.room.skill_worker import process_request

    room = await db.create_room(pool, name="skill", goal="test")
    try:
        cli = await _make_role(pool, room.id, "cli", "worker",
                               agent_id="hermes", instance_id="worker")
        skill = await _make_role(pool, room.id, "skill", "echo",
                                 agent_id="echo")
        backend = SubCliBackend("echo", {
            "cmd": sys.executable,
            "args": [str(launcher.ECHO_SKILL_PATH)],
            "input": "json",
        })
        req = await emit(pool, room.id, cli, MessageKind.CLI_TO_SKILL,
                         "hi", to_role_ids=[skill.id],
                         instruct={"input": "hi"})
        await process_request(pool, room.id, skill, backend, req)

        msgs = await list_messages(pool, room.id, since_seq=0, limit=50,
                                   ascending=True)
        results = [m for m in msgs if m.kind == MessageKind.SKILL_RESULT]
        assert len(results) == 1
        assert "echo: hi" in results[0].content
        assert results[0].parent_message_id == req.id
        assert results[0].to_role_ids == [cli.id]
    finally:
        await db.close_room(pool, room.id)


@pytest.mark.asyncio
async def test_call_skill_tool_roundtrip(pool):
    import asyncio
    import sys

    from aiglade_core.agent.room import launcher
    from aiglade_core.agent.room.backends import SubCliBackend
    from aiglade_core.agent.room.skill_tool import CallSkillTool
    from aiglade_core.agent.room.skill_worker import process_request
    from aiglade_core.tools.base import ToolContext

    room = await db.create_room(pool, name="tool", goal="test")
    stop = asyncio.Event()
    try:
        cli = await _make_role(pool, room.id, "cli", "worker",
                               agent_id="hermes", instance_id="worker")
        skill = await _make_role(pool, room.id, "skill", "echo",
                                 agent_id="echo")
        backend = SubCliBackend("echo", {
            "cmd": sys.executable,
            "args": [str(launcher.ECHO_SKILL_PATH)],
            "input": "json",
        })

        async def worker_loop():
            cursor = 0
            while not stop.is_set():
                msgs = await list_messages(pool, room.id, since_seq=cursor,
                                           limit=50, ascending=True)
                for m in msgs:
                    cursor = max(cursor, m.seq)
                    if m.created_at < skill.joined_at:
                        continue
                    if (m.kind == MessageKind.CLI_TO_SKILL
                            and skill.id in m.to_role_ids):
                        await process_request(
                            pool, room.id, skill, backend, m,
                        )
                await asyncio.sleep(0.2)

        task = asyncio.create_task(worker_loop())
        await asyncio.sleep(0.3)
        tool = CallSkillTool(room.id, cli, {"echo": skill.id}, timeout=10)
        out = await asyncio.to_thread(
            tool.execute, ToolContext(workspace=".", session_id="t"),
            "echo", "ping",
        )
        stop.set()
        await task
        assert "echo: ping" in out
    finally:
        stop.set()
        await db.close_room(pool, room.id)


@pytest.mark.asyncio
async def test_fail_task_cascades(pool):
    room = await db.create_room(pool, name="fail-cascade", goal="test")
    try:
        cli = await _make_role(pool, room.id, "cli", "worker",
                               agent_id="hermes", instance_id="worker")
        a = await db.create_task(pool, room.id, "A", assigned_role_id=cli.id)
        b = await db.create_task(pool, room.id, "B", assigned_role_id=cli.id,
                                 depends_on=[a.id])
        assert (await db.claim_next_task(pool, room.id, cli.id)).id == a.id
        await db.fail_task(pool, a.id)
        assert (await db.get_task(pool, a.id)).status.value == "failed"
        assert (await db.get_task(pool, b.id)).status.value == "cancelled"
    finally:
        await db.close_room(pool, room.id)


@pytest.mark.asyncio
async def test_reset_running_tasks(pool):
    room = await db.create_room(pool, name="requeue", goal="test")
    try:
        cli = await _make_role(pool, room.id, "cli", "worker",
                               agent_id="hermes", instance_id="worker")
        task = await db.create_task(pool, room.id, "T",
                                    assigned_role_id=cli.id)
        claimed = await db.claim_next_task(pool, room.id, cli.id)
        assert claimed.id == task.id
        assert claimed.status.value == "running"

        assert await db.reset_running_tasks(pool, room.id, cli.id) == 1
        again = await db.claim_next_task(pool, room.id, cli.id)
        assert again is not None and again.id == task.id
    finally:
        await db.close_room(pool, room.id)


@pytest.mark.asyncio
async def test_broker_notifies_message_and_task(pool):
    import asyncio
    import time

    from aiglade_core.agent.room.broker import RoomNotifier

    room = await db.create_room(pool, name="broker", goal="test")
    notifier = RoomNotifier(pool, room.id)
    await notifier.start()
    try:
        human = await _make_role(pool, room.id, "human", "yummy")
        cli = await _make_role(pool, room.id, "cli", "worker",
                               agent_id="hermes", instance_id="worker")

        async def later_message():
            await asyncio.sleep(0.2)
            await emit(pool, room.id, human, MessageKind.USER_TO_CLI, "ping")

        task = asyncio.create_task(later_message())
        started = time.monotonic()
        await notifier.wait(3.0)
        assert time.monotonic() - started < 2.0
        await task

        async def later_task():
            await asyncio.sleep(0.2)
            await db.create_task(pool, room.id, "t", assigned_role_id=cli.id)

        task = asyncio.create_task(later_task())
        started = time.monotonic()
        await notifier.wait(3.0)
        assert time.monotonic() - started < 2.0
        await task
    finally:
        await notifier.stop()
        await db.close_room(pool, room.id)


@pytest.mark.asyncio
async def test_search_messages(pool):
    from aiglade_core.agent.room.message_bus import search_messages

    room = await db.create_room(pool, name="search", goal="test")
    try:
        human = await _make_role(pool, room.id, "human", "yummy")
        await emit(pool, room.id, human, MessageKind.USER_TO_CLI,
                   "alpha unique token")
        await emit(pool, room.id, human, MessageKind.USER_TO_CLI, "beta")

        hits = await search_messages(pool, room.id, "alpha unique")
        assert len(hits) == 1
        assert "alpha unique token" in hits[0].content
        assert await search_messages(pool, room.id, "no-such-text") == []
    finally:
        await db.close_room(pool, room.id)


@pytest.mark.asyncio
async def test_list_rooms_by_status(pool):
    room = await db.create_room(pool, name="archive", goal="test")
    await db.close_room(pool, room.id)
    try:
        closed = await db.list_rooms(pool, status="closed", limit=200)
        assert room.id in {r.id for r in closed}
        all_rooms = await db.list_rooms(pool, status=None, limit=200)
        assert room.id in {r.id for r in all_rooms}
    finally:
        await db.close_room(pool, room.id)


@pytest.mark.asyncio
async def test_role_cursor_resumes(pool):
    room = await db.create_room(pool, name="cursor", goal="test")
    try:
        human = await _make_role(pool, room.id, "human", "yummy")
        cli = await _make_role(pool, room.id, "cli", "worker",
                               agent_id="hermes", instance_id="worker")
        assert cli.last_seen_seq == 0

        first = await emit(pool, room.id, human, MessageKind.USER_TO_CLI,
                           "first", to_role_ids=[cli.id])
        await db.update_role_cursor(pool, cli.id, first.seq)

        role = await db.get_role(pool, cli.id)
        assert role.last_seen_seq == first.seq
        assert await list_messages(
            pool, room.id, since_seq=role.last_seen_seq, ascending=True,
        ) == []

        await emit(pool, room.id, human, MessageKind.USER_TO_CLI,
                   "second", to_role_ids=[cli.id])
        pending = await list_messages(
            pool, room.id, since_seq=role.last_seen_seq, ascending=True,
        )
        assert [m.content for m in pending] == ["second"]
    finally:
        await db.close_room(pool, room.id)


@pytest.mark.asyncio
async def test_task_priority(pool):
    room = await db.create_room(pool, name="priority", goal="test")
    try:
        cli = await _make_role(pool, room.id, "cli", "worker",
                               agent_id="hermes", instance_id="worker")
        low = await db.create_task(pool, room.id, "low",
                                   assigned_role_id=cli.id, priority=0)
        high = await db.create_task(pool, room.id, "high",
                                    assigned_role_id=cli.id, priority=10)

        first = await db.claim_next_task(pool, room.id, cli.id)
        assert first.id == high.id
        await db.complete_task(pool, high.id)
        second = await db.claim_next_task(pool, room.id, cli.id)
        assert second.id == low.id
    finally:
        await db.close_room(pool, room.id)


@pytest.mark.asyncio
async def test_task_retry_then_fail(pool):
    room = await db.create_room(pool, name="retry", goal="test")
    try:
        cli = await _make_role(pool, room.id, "cli", "worker",
                               agent_id="hermes", instance_id="worker")
        task = await db.create_task(pool, room.id, "A",
                                    assigned_role_id=cli.id, max_attempts=2)
        downstream = await db.create_task(
            pool, room.id, "B", assigned_role_id=cli.id,
            depends_on=[task.id],
        )

        first = await db.claim_next_task(pool, room.id, cli.id)
        assert first.id == task.id and first.attempts == 1
        assert await db.retry_or_fail_task(pool, task.id) == "retried"

        second = await db.claim_next_task(pool, room.id, cli.id)
        assert second.id == task.id and second.attempts == 2
        assert await db.retry_or_fail_task(pool, task.id) == "failed"

        assert (await db.get_task(pool, task.id)).status.value == "failed"
        assert (await db.get_task(pool, downstream.id)).status.value == "cancelled"
    finally:
        await db.close_room(pool, room.id)


@pytest.mark.asyncio
async def test_closed_room_rejects_writes(pool):
    from aiglade_core.agent.room.message_bus import RoomClosed

    room = await db.create_room(pool, name="closed-write", goal="test")
    human = await _make_role(pool, room.id, "human", "yummy")
    await db.close_room(pool, room.id)

    with pytest.raises(RoomClosed):
        await emit(pool, room.id, human, MessageKind.USER_TO_CLI, "x")
    with pytest.raises(ValueError):
        await db.create_task(pool, room.id, "t")


@pytest.mark.asyncio
async def test_budget_close_room(pool):
    from aiglade_core.agent.room.message_bus import TokenBudgetExceeded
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