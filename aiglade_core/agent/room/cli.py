"""aiglade room CLI 子命令

调用方式：
    from aiglade_core.agent.room.cli import cmd_room_open, cmd_room_list, ...
    asyncio.run(cmd_room_open(args))

aiglade.py 解析 sys.argv 后转发到这里。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from uuid import UUID

import asyncpg

from . import db, launcher
from .message_bus import RoomNotFound, list_messages
from .models import Agent


# ─── room open ────────────────────────────────────────────────────


async def cmd_room_open(args: argparse.Namespace) -> int:
    """创建 Room + 注册 human/CLI/skill role + 拉起 CLI 进程。"""
    cli_names = list(args.cli or [])

    # 先校验，避免写了 DB 才发现实例超限 / 非法名 / agent 类型不匹配
    if cli_names:
        max_instances = launcher.room_cli_settings()["max_instances"]
        try:
            launcher.validate_cli_instances(cli_names, max_instances)
        except ValueError as exc:
            print(f"✗ {exc}", file=sys.stderr)
            return 2

    resolved_cli: list[tuple[str, Agent]] = []
    for cli_name in cli_names:
        base_id = launcher.resolve_base_agent(cli_name)
        try:
            agent = launcher.resolve_agent_definition(base_id, "cli")
        except ValueError as exc:
            print(f"✗ {exc}", file=sys.stderr)
            return 2
        resolved_cli.append((cli_name, agent))

    skill_names = list(args.skill or [])
    if len(set(skill_names)) != len(skill_names):
        print("✗ duplicate skill name", file=sys.stderr)
        return 2

    resolved_skill: list[tuple[str, Agent]] = []
    for skill_name in skill_names:
        try:
            launcher.validate_instance_name(skill_name)
            agent = launcher.resolve_agent_definition(skill_name, "skill")
        except ValueError as exc:
            print(f"✗ {exc}", file=sys.stderr)
            return 2
        resolved_skill.append((skill_name, agent))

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

        # 注册 CLI agent instances + 拉起独立进程
        for cli_name, agent in resolved_cli:
            await db.register_agent(pool, agent)

            cli_role_id = await _add_role(
                pool, room.id, role_type="cli",
                display_name=cli_name, agent_id=agent.id,
                instance_id=cli_name,
            )
            print(f"✓ CLI role:   {cli_role_id} ({cli_name} ← agent {agent.id})")

            if args.no_launch:
                print("  (skipped launch: --no-launch)")
                continue
            try:
                info = launcher.launch_room_cli(
                    room.id, cli_role_id, cli_name, agent.id,
                )
                print(f"  ↗ pid {info['pid']}  cwd {info['workspace']}")
            except (OSError, ValueError) as exc:
                print(f"  ✗ launch failed: {exc}", file=sys.stderr)

        # 注册 Skill agents
        for skill_name, agent in resolved_skill:
            await db.register_agent(pool, agent)
            skill_role_id = await _add_role(
                pool, room.id, role_type="skill",
                display_name=skill_name, agent_id=agent.id,
            )
            print(f"✓ Skill role: {skill_role_id} ({skill_name})")

            if args.no_launch:
                print("  (skipped launch: --no-launch)")
                continue
            try:
                info = launcher.launch_room_skill(
                    room.id, skill_role_id, skill_name, agent.id,
                )
                print(f"  ↗ pid {info['pid']}  cwd {info['workspace']}")
            except (OSError, ValueError) as exc:
                print(f"  ✗ launch failed: {exc}", file=sys.stderr)

        print(f"\nROOM_ID={room.id}")
        return 0
    finally:
        await db.close_pool(pool)


async def _add_role(
    pool: asyncpg.Pool, room_id: UUID, *,
    role_type: str, display_name: str,
    agent_id: str | None = None, instance_id: str | None = None,
) -> UUID:
    role = await db.add_role(
        pool, room_id, role_type, display_name,
        agent_id=agent_id, instance_id=instance_id,
    )
    return role.id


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
    stopped = launcher.stop_room_processes(room_id)
    if stopped:
        print(f"✓ Stopped {len(stopped)} CLI process(es): {stopped}")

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
        depends_on = [UUID(d) for d in (args.depends_on or [])]
    except ValueError as e:
        print(f"invalid UUID: {e}", file=sys.stderr)
        return 2

    pool = await db.init_pool()
    try:
        try:
            task = await db.create_task(
                pool, room_id,
                title=args.title,
                description=args.description or "",
                assigned_role_id=role_id,
                depends_on=depends_on,
                priority=args.priority,
                max_attempts=args.max_attempts,
            )
        except ValueError as exc:
            print(f"✗ {exc}", file=sys.stderr)
            return 2
        print(f"✓ Task {task.id} assigned to {role_id}")
        print(f"  status: {task.status.value}")
        if depends_on:
            print(f"  depends_on: {', '.join(str(d) for d in depends_on)}")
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
    p_open.add_argument("--no-launch", action="store_true",
                        help="只建 Room/角色，不拉起 CLI 进程")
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
    p_assign.add_argument("--depends-on", action="append",
                          help="依赖的前置 Task UUID，可重复")
    p_assign.add_argument("--priority", type=int, default=0,
                          help="优先级，越大越先领取")
    p_assign.add_argument("--max-attempts", type=int, default=3,
                          help="失败重试上限")
    p_assign.set_defaults(func=lambda a: asyncio.run(cmd_task_assign(a)))

    return p