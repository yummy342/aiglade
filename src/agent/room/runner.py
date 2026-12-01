"""Room CLI runner — 独立进程内消费 Room 消息

由 launcher.launch_room_cli() 拉起，每个 CLI 实例一个进程、一个 workspace：

    python src/agent/room/runner.py --room <uuid> --role <uuid> \
        --name hermes1 --agent hermes

循环：
    1) 按 seq 游标增量拉取 room_messages
    2) 只处理发给本 role（或广播）的 user→cli
    3) emit CLI_THINKING → 调 AgentRuntime → emit CLI_TO_USER
    4) SIGTERM / Ctrl+C 时退出

已知边界（W2）：
    - 广播消息会被每个 CLI 同时响应；任务级分派留到 DAG 调度。
    - runtime.process() 不返回 token 用量，消息 token_used 暂记 0。
"""

from __future__ import annotations

import argparse
import asyncio
import signal
import sys
from pathlib import Path
from uuid import UUID

# 以脚本方式启动（cwd = workspace），需手动把项目根加入 path
PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import asyncpg  # noqa: E402

from src.agent.room import db  # noqa: E402
from src.agent.room.backends import make_backend  # noqa: E402
from src.agent.room.broker import RoomNotifier  # noqa: E402
from src.agent.room.message_bus import (  # noqa: E402
    RoomClosed, RoomNotFound, TokenBudgetExceeded, emit, list_messages,
)
from src.agent.room.models import (  # noqa: E402
    MessageKind, RoomMessage, RoomRole, Task,
)
from src.agent.room.cli_tool import MessageCliTool  # noqa: E402
from src.agent.room.skill_tool import CallSkillTool  # noqa: E402
from src.security import redact  # noqa: E402


async def _load_role(pool: asyncpg.Pool, role_id: UUID) -> RoomRole | None:
    return await db.get_role(pool, role_id)


async def _human_role_ids(pool: asyncpg.Pool, room_id: UUID) -> list[UUID]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT id FROM room_roles WHERE room_id = $1 AND role_type = 'human'",
            room_id,
        )
        return [r["id"] for r in rows]


def _addressed_to(msg: RoomMessage, role_id: UUID) -> bool:
    return not msg.to_role_ids or role_id in msg.to_role_ids


async def _recent_context(pool: asyncpg.Pool, room_id: UUID, limit: int = 20) -> str:
    """取最近消息作为启动上下文，避免重启后没有记忆。"""
    history = await list_messages(pool, room_id, limit=limit)
    lines = []
    for msg in reversed(history):
        text = redact(msg.content or "")[:200].replace("\n", " ")
        lines.append(f"[{msg.seq}] {msg.kind.value}: {text}")
    context = "\n".join(lines)
    return context[-4000:] if context else ""


async def _run_task(
    pool: asyncpg.Pool,
    room_id: UUID,
    role: RoomRole,
    name: str,
    backend,
    human_ids: list[UUID],
    task: Task,
) -> None:
    """执行已领取的 Task：thinking → backend → result → 任务收尾。

    任何一步失败都必须把 task 落为 failed，避免永久停在 running。
    """
    prompt = task.title
    if task.description:
        prompt = f"{task.title}\n\n{task.description}"

    msg = None
    try:
        await emit(
            pool, room_id, role, MessageKind.CLI_THINKING,
            f"{name} 开始任务：{task.title}", to_role_ids=human_ids,
        )
        reply = await asyncio.to_thread(backend.respond, prompt)
        used = int(getattr(backend, "token_used", 0) or 0)
        msg = await emit(
            pool, room_id, role, MessageKind.CLI_TO_USER,
            reply, to_role_ids=human_ids, token_used=used,
        )
    except Exception as exc:
        print(f"[{name}] task {task.id} failed: {exc}", file=sys.stderr)
        try:
            await emit(
                pool, room_id, role, MessageKind.CLI_TO_USER,
                f"[{name}] 任务失败：{task.title}\n{exc}", to_role_ids=human_ids,
            )
        except Exception:
            pass  # 预算熔断 / Room 已关时通知也可能失败
        try:
            await db.fail_task(pool, task.id)
        except Exception as db_exc:
            print(f"[{name}] fail_task {task.id}: {db_exc}", file=sys.stderr)
        return

    try:
        used = int(getattr(backend, "token_used", 0) or 0)
        await db.complete_task(pool, task.id, msg.id, token_used=used)
    except Exception as exc:
        print(f"[{name}] complete_task {task.id}: {exc}", file=sys.stderr)


async def run(room_id: UUID, role_id: UUID, name: str, agent_id: str, interval: float) -> int:
    pool = await db.init_pool()
    notifier: RoomNotifier | None = None
    try:
        role = await _load_role(pool, role_id)
        if role is None:
            print(f"role {role_id} not found in room {room_id}", file=sys.stderr)
            return 2

        human_ids = await _human_role_ids(pool, room_id)

        agent = await db.get_agent(pool, agent_id)
        if agent is None:
            print(f"agent {agent_id!r} not registered", file=sys.stderr)
            return 2

        all_roles = await db.list_roles(pool, room_id)
        skills = {
            r.display_name: r.id for r in all_roles
            if r.role_type.value == "skill"
        }
        peers = {
            r.display_name: r.id for r in all_roles
            if r.role_type.value == "cli" and r.id != role_id
        }
        extra_tools = []
        if skills:
            extra_tools.append(CallSkillTool(room_id, role, skills))
        if peers:
            extra_tools.append(MessageCliTool(room_id, role, peers))

        context = await _recent_context(pool, room_id)
        prompt = (
            f"你是 Aiglade Room 中的 CLI agent「{name}」"
            f"（agent={agent_id}）。"
            f"可用技能：{', '.join(skills) or '(none)'}；"
            f"其他 CLI：{', '.join(peers) or '(none)'}。"
            "调用技能用 call_skill(skill, input)，联系其他 CLI 用 "
            "message_cli(cli, content)，不要假装执行。"
            "回答简洁，只说结论和必要步骤。"
        )
        if context:
            prompt += (
                "\n\n最近 Room 记录（只读上下文，不要重复回答）：\n" + context
            )
        backend = make_backend(
            agent, extra_tools=extra_tools, system_prompt=prompt,
        )

        recovered = await db.reset_running_tasks(pool, room_id, role_id)
        if recovered:
            print(f"[{name}] requeued {recovered} stale running task(s)",
                  file=sys.stderr)

        await emit(
            pool, room_id, role, MessageKind.SYSTEM,
            f"{name} joined the room", to_role_ids=human_ids,
        )
        print(f"[{name}] runner ready: room={room_id} role={role_id}", flush=True)

        stop = False

        def _request_stop(*_args):
            nonlocal stop
            stop = True

        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                signal.signal(sig, _request_stop)
            except (ValueError, OSError):
                pass  # 非主线程 / Windows 不支持时忽略

        notifier = RoomNotifier(pool, room_id)
        await notifier.start()

        # 持久化游标：重启从上次位置继续，不重复回答
        cursor = role.last_seen_seq
        persisted = cursor
        while not stop:
            # ASC 游标：积压时先处理最早未读，避免 DESC+LIMIT 跳过中间消息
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
                if msg.kind not in (MessageKind.USER_TO_CLI, MessageKind.CLI_TO_CLI):
                    continue
                if not _addressed_to(msg, role_id):
                    continue

                try:
                    await emit(
                        pool, room_id, role, MessageKind.CLI_THINKING,
                        f"{name} 收到任务，处理中…", to_role_ids=human_ids,
                        parent_message_id=msg.id,
                    )
                    try:
                        reply = await asyncio.to_thread(
                            backend.respond, msg.content,
                        )
                    except Exception as exc:  # 单条失败不退出 runner
                        reply = f"[{name}] 处理失败: {exc}"
                    used = int(getattr(backend, "token_used", 0) or 0)
                    await emit(
                        pool, room_id, role, MessageKind.CLI_TO_USER,
                        reply, to_role_ids=human_ids,
                        parent_message_id=msg.id, token_used=used,
                    )
                except (TokenBudgetExceeded, RoomClosed, RoomNotFound) as exc:
                    print(f"[{name}] stopping: {exc}", file=sys.stderr)
                    return 0
                except Exception as exc:
                    print(f"[{name}] message {msg.seq} failed: {exc}",
                          file=sys.stderr)

            try:
                task = await db.claim_next_task(pool, room_id, role_id)
            except (TokenBudgetExceeded, RoomClosed, RoomNotFound) as exc:
                print(f"[{name}] stopping: {exc}", file=sys.stderr)
                return 0
            except Exception as exc:
                print(f"[{name}] claim failed: {exc}", file=sys.stderr)
                task = None
            if task is not None:
                await _run_task(
                    pool, room_id, role, name, backend, human_ids, task,
                )

            if cursor != persisted:
                try:
                    await db.update_role_cursor(pool, role_id, cursor)
                    persisted = cursor
                except Exception as exc:
                    print(f"[{name}] cursor save failed: {exc}",
                          file=sys.stderr)

            # 事件到达立即唤醒；interval 仅作通知丢失时的兜底轮询
            await notifier.wait(interval)

        print(f"[{name}] runner stopped", flush=True)
        return 0
    finally:
        if notifier is not None:
            await notifier.stop()
        await db.close_pool(pool)


def main() -> int:
    parser = argparse.ArgumentParser(description="Aiglade Room CLI runner")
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
