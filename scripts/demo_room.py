#!/usr/bin/env python3
"""Room MVP 端到端 demo

演示完整链路：
    1. 启动 PG（docker compose up -d）
    2. 创建 Room（含 1 个 human + 2 个 CLI + 1 个 echo skill）
    3. 模拟 5 条 RoomMessage 落入 log
    4. 打印 Room log + 关闭 Room

运行：
    docker compose up -d
    python scripts/demo_room.py

对应 W1 Day 9 验收。
"""

from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timezone

sys.path.insert(0, ".")

from src.agent.room import db
from src.agent.room.message_bus import emit, list_messages
from src.agent.room.models import MessageKind, RoleType, RoomRole


async def _add_role(pool, room_id, role_type, display_name,
                    agent_id=None, instance_id=None):
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO room_roles
              (room_id, agent_id, role_type, display_name, instance_id)
            VALUES ($1, $2, $3, $4, $5)
            RETURNING id, role_type
            """,
            room_id, agent_id, role_type, display_name, instance_id,
        )
    return RoomRole(
        id=row["id"], room_id=room_id,
        agent_id=agent_id,
        role_type=RoleType(row["role_type"]),
        display_name=display_name,
        instance_id=instance_id,
        joined_at=datetime.now(timezone.utc),
    )


async def main() -> int:
    print("=== aiglade Room MVP Demo ===\n")

    pool = await db.init_pool()
    try:
        room = await db.create_room(
            pool, name="demo-room", goal="echo 测试",
            tags=["demo", "mvp"],
        )
        print(f"✓ Room created: {room.id}  name={room.name}")

        human = await _add_role(pool, room.id, "human", "yummy")
        cli1 = await _add_role(pool, room.id, "cli", "hermes1",
                               agent_id="hermes", instance_id="hermes1")
        cli2 = await _add_role(pool, room.id, "cli", "hermes2",
                               agent_id="hermes", instance_id="hermes2")
        skill = await _add_role(pool, room.id, "skill", "echo",
                                agent_id="echo")
        print(f"✓ Roles: human={human.display_name}  "
              f"cli={cli1.display_name},{cli2.display_name}  "
              f"skill={skill.display_name}")

        print("\n=== Message Log ===")

        m1 = await emit(pool, room.id, human, MessageKind.USER_TO_CLI,
                        "echo 测试一下", to_role_ids=[cli1.id])
        print(f"[seq={m1.seq}] user→cli: {m1.content}")

        m2 = await emit(pool, room.id, cli1, MessageKind.CLI_THINKING,
                        "需要调 echo skill")
        print(f"[seq={m2.seq}] cli:thinking: {m2.content}")

        m3 = await emit(pool, room.id, cli1, MessageKind.CLI_TO_SKILL,
                        "echo 你好", to_role_ids=[skill.id],
                        instruct={"tool": "echo", "args": {"input": "你好"}},
                        parent_message_id=m2.id,
                        trace_id="trace-demo-001")
        print(f"[seq={m3.seq}] cli→skill: {m3.content} (trace={m3.trace_id})")

        m4 = await emit(pool, room.id, skill, MessageKind.SKILL_RESULT,
                        "echo: 你好", to_role_ids=[cli1.id],
                        instruct={"output": "echo: 你好"},
                        parent_message_id=m3.id)
        print(f"[seq={m4.seq}] skill→cli: {m4.content}")

        m5 = await emit(pool, room.id, cli1, MessageKind.CLI_TO_USER,
                        f"echo 已执行（seq={m4.seq}）",
                        to_role_ids=[human.id],
                        parent_message_id=m4.id,
                        token_used=42)
        print(f"[seq={m5.seq}] cli→user: {m5.content}  (tokens={m5.token_used})")

        print("\n=== Full Room Log (DESC) ===")
        msgs = await list_messages(pool, room.id, limit=10)
        for m in reversed(msgs):
            ts = m.created_at.strftime("%H:%M:%S")
            print(f"[{ts}] seq={m.seq:3} kind={m.kind.value:14} "
                  f"from={m.from_role_id} content={m.content[:60]}")

        await db.close_room(pool, room.id)
        print(f"\n✓ Room {room.id} closed")

        assert len(msgs) == 5, f"expected 5 messages, got {len(msgs)}"
        assert m5.token_used == 42

        print("\n=== Demo OK ===")
        print(f"ROOM_ID={room.id}")
        return 0

    finally:
        await db.close_pool(pool)


if __name__ == "__main__":
    exit_code = asyncio.run(main())
    sys.exit(exit_code)