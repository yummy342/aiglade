"""Room Skill worker — 消费 CLI_TO_SKILL，执行 skill 并回 SKILL_RESULT

由 launcher.launch_room_skill() 拉起，每个 skill 一个进程：

    python aiglade_core/agent/room/skill_worker.py --room <uuid> --role <uuid> \
        --name echo --agent echo

与 runner 相同：按 seq 升序消费，异常不退出，预算熔断时停止。
"""

from __future__ import annotations

import argparse
import asyncio
import signal
import sys
from pathlib import Path
from uuid import UUID

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import asyncpg  # noqa: E402

from aiglade_core.agent.room import db  # noqa: E402
from aiglade_core.agent.room.backends import make_backend  # noqa: E402
from aiglade_core.agent.room.broker import RoomNotifier  # noqa: E402
from aiglade_core.agent.room.message_bus import (  # noqa: E402
    RoomNotFound, TokenBudgetExceeded, emit, list_messages,
)
from aiglade_core.agent.room.models import MessageKind, RoomMessage, RoomRole  # noqa: E402


def _addressed_to(msg: RoomMessage, role_id: UUID) -> bool:
    return role_id in msg.to_role_ids


async def _human_role_ids(pool: asyncpg.Pool, room_id: UUID) -> list[UUID]:
    roles = await db.list_roles(pool, room_id)
    return [r.id for r in roles if r.role_type.value == "human"]


def _input_of(msg: RoomMessage) -> str:
    instruct = msg.instruct if isinstance(msg.instruct, dict) else {}
    text = instruct.get("input") or instruct.get("args") or ""
    return str(text) if text else msg.content


async def process_request(
    pool: asyncpg.Pool,
    room_id: UUID,
    role: RoomRole,
    backend,
    msg: RoomMessage,
) -> None:
    """执行一次 skill 请求并回 SKILL_RESULT。"""
    try:
        output = await asyncio.to_thread(backend.respond, _input_of(msg))
    except Exception as exc:
        output = f"[{role.display_name}] skill failed: {exc}"
    await emit(
        pool, room_id, role, MessageKind.SKILL_RESULT, output,
        to_role_ids=[msg.from_role_id],
        parent_message_id=msg.id,
        instruct={"output": output},
        token_used=int(getattr(backend, "token_used", 0) or 0),
    )


async def run(room_id: UUID, role_id: UUID, name: str, agent_id: str, interval: float) -> int:
    pool = await db.init_pool()
    notifier: RoomNotifier | None = None
    try:
        role = await db.get_role(pool, role_id)
        if role is None:
            print(f"role {role_id} not found in room {room_id}", file=sys.stderr)
            return 2

        agent = await db.get_agent(pool, agent_id)
        if agent is None:
            print(f"agent {agent_id!r} not registered", file=sys.stderr)
            return 2
        backend = make_backend(agent)

        human_ids = await _human_role_ids(pool, room_id)
        await emit(
            pool, room_id, role, MessageKind.SYSTEM, f"{name} joined the room",
            to_role_ids=human_ids,
        )
        print(f"[{name}] skill worker ready: room={room_id}", flush=True)

        stop = False

        def _request_stop(*_args):
            nonlocal stop
            stop = True

        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                signal.signal(sig, _request_stop)
            except (ValueError, OSError):
                pass

        notifier = RoomNotifier(pool, room_id)
        await notifier.start()

        cursor = role.last_seen_seq
        persisted = cursor
        while not stop:
            try:
                messages = await list_messages(
                    pool, room_id, since_seq=cursor, limit=100, ascending=True,
                )
            except (TokenBudgetExceeded, RoomClosed, RoomNotFound) as exc:
                print(f"[{name}] stopping: {exc}", file=sys.stderr)
                return 0
            except Exception as exc:
                print(f"[{name}] poll failed: {exc}", file=sys.stderr)
                await asyncio.sleep(interval)
                continue

            for msg in messages:
                cursor = max(cursor, msg.seq)
                if msg.created_at < role.joined_at:
                    continue
                if msg.from_role_id == role_id:
                    continue
                if msg.kind != MessageKind.CLI_TO_SKILL:
                    continue
                if not _addressed_to(msg, role_id):
                    continue
                try:
                    await process_request(pool, room_id, role, backend, msg)
                except (TokenBudgetExceeded, RoomClosed, RoomNotFound) as exc:
                    print(f"[{name}] stopping: {exc}", file=sys.stderr)
                    return 0
                except Exception as exc:
                    print(f"[{name}] request {msg.seq} failed: {exc}",
                          file=sys.stderr)

            if cursor != persisted:
                try:
                    await db.update_role_cursor(pool, role_id, cursor)
                    persisted = cursor
                except Exception as exc:
                    print(f"[{name}] cursor save failed: {exc}",
                          file=sys.stderr)

            await notifier.wait(interval)

        print(f"[{name}] skill worker stopped", flush=True)
        return 0
    finally:
        if notifier is not None:
            await notifier.stop()
        await db.close_pool(pool)


def main() -> int:
    parser = argparse.ArgumentParser(description="Aiglade Room Skill worker")
    parser.add_argument("--room", required=True)
    parser.add_argument("--role", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--agent", default="")
    parser.add_argument("--interval", type=float, default=1.0)
    args = parser.parse_args()

    try:
        room_id = UUID(args.room)
        role_id = UUID(args.role)
    except ValueError as exc:
        print(f"invalid UUID: {exc}", file=sys.stderr)
        return 2

    return asyncio.run(run(
        room_id, role_id, args.name, args.agent or args.name, args.interval,
    ))


if __name__ == "__main__":
    sys.exit(main())
