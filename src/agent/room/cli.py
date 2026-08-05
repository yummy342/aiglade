"""aiglade room CLI 子命令

调用方式：
    from src.agent.room.cli import cmd_room_open, cmd_room_list, ...
    asyncio.run(cmd_room_open(args))

aiglade.py 解析 sys.argv 后转发到这里。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from uuid import UUID

import asyncpg

from . import db
from .message_bus import RoomNotFound, list_messages


# ─── room open ────────────────────────────────────────────────────


async def cmd_room_open(args: argparse.Namespace) -> int:
    """创建 Room + 注册 human/CLI/skill role。"""
    pool = await db.init_pool()
    try:
        room = await db.create_room(
            pool,
            name=args.name,
            goal=args.goal or "",
            tags=args.tag or [],
        )
        print(f"✓ Room created: {room.id}")
        print(f"  name:   {room.name}")
        print(f"  goal:   {room.goal}")
        print(f"  budget: {room.budget_tokens} tokens")

        # 注册 human role（单租户阶段 default user）
        human_role_id = await _add_role(
            pool, room.id, role_type="human", display_name="yummy",
        )
        print(f"✓ Human role: {human_role_id}")

        # 注册 CLI agent instances
        for cli_name in (args.cli or []):
            cli_role_id = await _add_role(
                pool, room.id, role_type="cli",
                display_name=cli_name, agent_id=cli_name,
                instance_id=cli_name,
            )
            print(f"✓ CLI role:   {cli_role_id} ({cli_name})")
            # TODO W1 Day 6+: 实际启动 hermes 进程

        # 注册 Skill agents
        for skill_name in (args.skill or []):
            skill_role_id = await _add_role(
                pool, room.id, role_type="skill",
                display_name=skill_name, agent_id=skill_name,
            )
            print(f"✓ Skill role: {skill_role_id} ({skill_name})")

        print(f"\nROOM_ID={room.id}")
        return 0
    finally:
        await db.close_pool(pool)


async def _add_role(
    pool: asyncpg.Pool, room_id: UUID, *,
    role_type: str, display_name: str,
    agent_id: str | None = None, instance_id: str | None = None,
) -> UUID:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO room_roles
              (room_id, agent_id, role_type, display_name, instance_id)
            VALUES ($1, $2, $3, $4, $5)
            RETURNING id
            """,
            room_id, agent_id, role_type, display_name, instance_id,
        )
        return row["id"]


# ─── room list ────────────────────────────────────────────────────


async def cmd_room_list(args: argparse.Namespace) -> int:
    pool = await db.init_pool()
    try:
        rooms = await db.list_rooms(pool, status=args.status)
        if not rooms:
            print("(no rooms)")
            return 0
        for r in rooms:
            print(f"{r.id}  [{r.status:7}]  {r.name}  ({r.budget_tokens} tok)")
        return 0
    finally:
        await db.close_pool(pool)


# ─── room watch ───────────────────────────────────────────────────


async def cmd_room_watch(args: argparse.Namespace) -> int:
    """tail -f 风格：轮询新 message 并打印。"""
    try:
        room_id = UUID(args.room)
    except ValueError:
        print(f"invalid room id: {args.room}", file=sys.stderr)
        return 2

    pool = await db.init_pool()
    try:
        last_seq = 0
        while True:
            msgs = await list_messages(pool, room_id, since_seq=last_seq, limit=100)
            # list_messages 返回 DESC，升序输出
            for m in reversed(msgs):
                last_seq = max(last_seq, m.seq)
                ts = m.created_at.strftime("%H:%M:%S")
                print(f"[{ts}] seq={m.seq:4} {m.kind.value:14}  {m.content[:120]}")
            await asyncio.sleep(args.interval)
    except KeyboardInterrupt:
        return 0
    finally:
        await db.close_pool(pool)


# ─── room close ───────────────────────────────────────────────────


async def cmd_room_close(args: argparse.Namespace) -> int:
    try:
        room_id = UUID(args.room)
    except ValueError:
        print(f"invalid room id: {args.room}", file=sys.stderr)
        return 2
    pool = await db.init_pool()
    try:
        await db.close_room(pool, room_id)
        print(f"✓ Room {room_id} closed")
        return 0
    finally:
        await db.close_pool(pool)


# ─── task assign ──────────────────────────────────────────────────


async def cmd_task_assign(args: argparse.Namespace) -> int:
    """创建 Task 并分配给指定 role。"""
    try:
        room_id = UUID(args.room)
        role_id = UUID(args.role)
    except ValueError as e:
        print(f"invalid UUID: {e}", file=sys.stderr)
        return 2

    pool = await db.init_pool()
    try:
        async with pool.acquire() as conn:
            task_row = await conn.fetchrow(
                """
                INSERT INTO tasks (room_id, title, description, assigned_role_id, status)
                VALUES ($1, $2, $3, $4, 'assigned')
                RETURNING id, status, created_at
                """,
                room_id, args.title, args.description, role_id,
            )
        print(f"✓ Task {task_row['id']} assigned to {role_id}")
        print(f"  status: {task_row['status']}")
        return 0
    finally:
        await db.close_pool(pool)


# ─── argparse builder ─────────────────────────────────────────────


def build_room_parser() -> argparse.ArgumentParser:
    """aiglade room 子命令 parser（被 aiglade.py 调用）。"""
    p = argparse.ArgumentParser(prog="aiglade room", description="Room 管理")
    sub = p.add_subparsers(dest="subcommand", required=True)

    p_open = sub.add_parser("open", help="创建 Room")
    p_open.add_argument("--name", required=True)
    p_open.add_argument("--goal", default="")
    p_open.add_argument("--tag", action="append")
    p_open.add_argument("--cli", action="append",
                        help="CLI agent 名称，可重复（多实例）")
    p_open.add_argument("--skill", action="append",
                        help="Skill agent 名称，可重复")
    p_open.set_defaults(func=lambda a: asyncio.run(cmd_room_open(a)))

    p_list = sub.add_parser("list", help="列出 Room")
    p_list.add_argument("--status", choices=["active", "paused", "closed"])
    p_list.set_defaults(func=lambda a: asyncio.run(cmd_room_list(a)))

    p_watch = sub.add_parser("watch", help="实时观察 Room log")
    p_watch.add_argument("room", help="Room UUID")
    p_watch.add_argument("--interval", type=float, default=1.0)
    p_watch.set_defaults(func=lambda a: asyncio.run(cmd_room_watch(a)))

    p_close = sub.add_parser("close", help="关闭 Room")
    p_close.add_argument("room", help="Room UUID")
    p_close.set_defaults(func=lambda a: asyncio.run(cmd_room_close(a)))

    return p


def build_task_parser() -> argparse.ArgumentParser:
    """aiglade task 子命令 parser。"""
    p = argparse.ArgumentParser(prog="aiglade task", description="Task 管理")
    sub = p.add_subparsers(dest="task_subcommand", required=True)

    p_assign = sub.add_parser("assign", help="分配 Task")
    p_assign.add_argument("--room", required=True)
    p_assign.add_argument("--role", required=True)
    p_assign.add_argument("--title", required=True)
    p_assign.add_argument("--description", default="")
    p_assign.set_defaults(func=lambda a: asyncio.run(cmd_task_assign(a)))

    return p