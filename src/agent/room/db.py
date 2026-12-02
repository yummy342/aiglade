"""asyncpg 连接池 + Room CRUD

DSN 来源优先级（design §四）：
    1. 环境变量 AIGLADE_PG_DSN（生产/CI）
    2. ~/.aiglade/config.toml [room] dsn（开发）
    3. 启动报错
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from uuid import UUID

import asyncpg

from . import broker
from .models import (
    Agent, AgentType, RoleType, Room, RoomRole, Task, TaskStatus,
)

SCHEMA_FILE = Path(__file__).parent / "schema.sql"


def resolve_dsn() -> str:
    """DSN 解析：env > config.toml > 报错。"""
    env_dsn = os.environ.get("AIGLADE_PG_DSN")
    if env_dsn:
        return env_dsn

    project_config = Path(__file__).resolve().parents[3] / "config.toml"
    for config_path in (Path.home() / ".aiglade" / "config.toml", project_config):
        if not config_path.exists():
            continue
        try:
            import tomllib  # Python 3.11+
        except ImportError:
            import tomli as tomllib  # type: ignore
        with open(config_path, "rb") as f:
            cfg = tomllib.load(f)
        dsn = cfg.get("room", {}).get("dsn")
        if dsn:
            return dsn

    raise RuntimeError(
        "PG DSN not found. Set AIGLADE_PG_DSN env or "
        "add [room] dsn to ~/.aiglade/config.toml"
    )


async def init_pool(
    dsn: str | None = None,
    min_size: int = 2,
    max_size: int = 10,
) -> asyncpg.Pool:
    """初始化连接池 + 自动执行 schema.sql（幂等）。"""
    pool = await asyncpg.create_pool(
        dsn=dsn or resolve_dsn(),
        min_size=min_size,
        max_size=max_size,
    )
    sql = SCHEMA_FILE.read_text(encoding="utf-8")
    async with pool.acquire() as conn:
        await conn.execute(sql)
    return pool


async def close_pool(pool: asyncpg.Pool) -> None:
    await pool.close()


# ─── Room CRUD ────────────────────────────────────────────────────


async def create_room(
    pool: asyncpg.Pool,
    name: str,
    goal: str,
    owner: str = "default",
    budget_tokens: int = 100_000,
    tags: list[str] | None = None,
) -> Room:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO rooms (name, goal, owner, budget_tokens, tags)
            VALUES ($1, $2, $3, $4, $5)
            RETURNING id, name, goal, status, created_at, closed_at,
                      owner, tags, budget_tokens
            """,
            name, goal, owner, budget_tokens, tags or [],
        )
        return _row_to_room(row)


async def get_room(pool: asyncpg.Pool, room_id: UUID) -> Room | None:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT id, name, goal, status, created_at, closed_at, "
            "owner, tags, budget_tokens FROM rooms WHERE id = $1",
            room_id,
        )
        return _row_to_room(row) if row else None


async def list_rooms(
    pool: asyncpg.Pool,
    status: str | None = None,
    limit: int = 100,
) -> list[Room]:
    async with pool.acquire() as conn:
        if status:
            rows = await conn.fetch(
                "SELECT id, name, goal, status, created_at, closed_at, "
                "owner, tags, budget_tokens FROM rooms "
                "WHERE status = $1 ORDER BY created_at DESC LIMIT $2",
                status, limit,
            )
        else:
            rows = await conn.fetch(
                "SELECT id, name, goal, status, created_at, closed_at, "
                "owner, tags, budget_tokens FROM rooms "
                "ORDER BY created_at DESC LIMIT $1",
                limit,
            )
        return [_row_to_room(r) for r in rows]


async def close_room(pool: asyncpg.Pool, room_id: UUID) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE rooms SET status='closed', closed_at=NOW() "
            "WHERE id = $1 AND status != 'closed'",
            room_id,
        )


# ─── RoomRole ─────────────────────────────────────────────────────


_ROLE_COLS = (
    "id, room_id, agent_id, role_type, display_name, description, "
    "can_direct_message_human, can_be_directly_addressed_by_human, "
    "can_call_skill, instance_id, joined_at, left_at, last_seen_seq"
)


async def add_role(
    pool: asyncpg.Pool,
    room_id: UUID,
    role_type: str,
    display_name: str,
    *,
    agent_id: str | None = None,
    instance_id: str | None = None,
    description: str | None = None,
) -> RoomRole:
    """插入 room_roles。agent_id 非空时必须已存在于 agents 表（FK）。"""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            f"""
            INSERT INTO room_roles
              (room_id, agent_id, role_type, display_name, description, instance_id)
            VALUES ($1, $2, $3, $4, $5, $6)
            RETURNING {_ROLE_COLS}
            """,
            room_id, agent_id, role_type, display_name, description, instance_id,
        )
        return _row_to_role(row)


async def get_role(pool: asyncpg.Pool, role_id: UUID) -> RoomRole | None:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            f"SELECT {_ROLE_COLS} FROM room_roles WHERE id = $1", role_id,
        )
        return _row_to_role(row) if row else None


async def update_role_cursor(
    pool: asyncpg.Pool,
    role_id: UUID,
    seq: int,
) -> None:
    """持久化角色的消费游标，runner 重启后不重复处理。"""
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE room_roles SET last_seen_seq = GREATEST(last_seen_seq, $2) "
            "WHERE id = $1",
            role_id, seq,
        )


async def list_roles(pool: asyncpg.Pool, room_id: UUID) -> list[RoomRole]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"SELECT {_ROLE_COLS} FROM room_roles "
            "WHERE room_id = $1 AND left_at IS NULL ORDER BY joined_at",
            room_id,
        )
        return [_row_to_role(r) for r in rows]


# ─── Task ─────────────────────────────────────────────────────────


_TASK_COLS = (
    "id, room_id, title, description, assigned_role_id, status, depends_on, "
    "priority, attempts, max_attempts, result_message_id, artifacts, "
    "created_at, started_at, completed_at, token_used, tool_calls"
)


async def create_task(
    pool: asyncpg.Pool,
    room_id: UUID,
    title: str,
    description: str = "",
    assigned_role_id: UUID | None = None,
    depends_on: list[UUID] | None = None,
    priority: int = 0,
    max_attempts: int = 3,
) -> Task:
    status = TaskStatus.ASSIGNED if assigned_role_id else TaskStatus.PENDING
    async with pool.acquire() as conn:
        room_status = await conn.fetchval(
            "SELECT status FROM rooms WHERE id = $1", room_id,
        )
        if room_status is None:
            raise ValueError(f"room {room_id} not found")
        if room_status != "active":
            raise ValueError(f"room {room_id} is {room_status}")
        row = await conn.fetchrow(
            f"""
            INSERT INTO tasks
              (room_id, title, description, assigned_role_id, depends_on,
               status, priority, max_attempts)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
            RETURNING {_TASK_COLS}
            """,
            room_id, title, description, assigned_role_id, depends_on or [],
            status.value, priority, max(1, int(max_attempts)),
        )
        await broker.publish(conn, room_id, 0, "task")
        return _row_to_task(row)


async def get_task(pool: asyncpg.Pool, task_id: UUID) -> Task | None:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            f"SELECT {_TASK_COLS} FROM tasks WHERE id = $1", task_id,
        )
        return _row_to_task(row) if row else None


async def list_tasks(
    pool: asyncpg.Pool,
    room_id: UUID,
    status: TaskStatus | None = None,
) -> list[Task]:
    async with pool.acquire() as conn:
        if status:
            rows = await conn.fetch(
                f"SELECT {_TASK_COLS} FROM tasks "
                "WHERE room_id = $1 AND status = $2 ORDER BY created_at",
                room_id, status.value,
            )
        else:
            rows = await conn.fetch(
                f"SELECT {_TASK_COLS} FROM tasks "
                "WHERE room_id = $1 ORDER BY created_at",
                room_id,
            )
        return [_row_to_task(r) for r in rows]


async def claim_next_task(
    pool: asyncpg.Pool,
    room_id: UUID,
    role_id: UUID,
) -> Task | None:
    """原子领取一个可执行任务。

    可执行 = 分给本 role、状态 pending/assigned、依赖全部 completed。
    FOR UPDATE SKIP LOCKED：多 runner 并发时不会抢到同一条。
    """
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            f"""
            WITH candidate AS (
                SELECT t.id
                FROM tasks t
                WHERE t.room_id = $1
                  AND t.assigned_role_id = $2
                  AND t.status IN ('pending', 'assigned')
                  AND NOT EXISTS (
                      SELECT 1
                      FROM unnest(t.depends_on) AS dep(id)
                      LEFT JOIN tasks d ON d.id = dep.id
                      WHERE d.status IS NULL OR d.status <> 'completed'
                  )
                ORDER BY t.priority DESC, t.created_at
                LIMIT 1
                FOR UPDATE SKIP LOCKED
            )
            UPDATE tasks SET
                status = 'running',
                attempts = tasks.attempts + 1,
                started_at = COALESCE(tasks.started_at, NOW())
            FROM candidate
            WHERE tasks.id = candidate.id
            RETURNING tasks.*
            """,
            room_id, role_id,
        )
        return _row_to_task(row) if row else None


async def complete_task(
    pool: asyncpg.Pool,
    task_id: UUID,
    result_message_id: UUID | None = None,
    token_used: int = 0,
) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE tasks SET status='completed', completed_at=NOW(), "
            "result_message_id=$2, token_used=$3 WHERE id=$1",
            task_id, result_message_id, token_used,
        )
        room_id = await conn.fetchval(
            "SELECT room_id FROM tasks WHERE id=$1", task_id,
        )
        if room_id is not None:
            await broker.publish(conn, room_id, 0, "task")


async def _mark_failed(conn: asyncpg.Connection, task_id: UUID) -> None:
    await conn.execute(
        "UPDATE tasks SET status='failed', completed_at=NOW() "
        "WHERE id=$1 AND status != 'completed'",
        task_id,
    )
    await conn.execute(
        """
        WITH RECURSIVE downstream AS (
            SELECT id FROM tasks WHERE depends_on @> ARRAY[$1::uuid]
            UNION
            SELECT t.id FROM tasks t
            JOIN downstream d ON t.depends_on @> ARRAY[d.id]
        )
        UPDATE tasks SET status='cancelled', completed_at=NOW()
        WHERE id IN (SELECT id FROM downstream)
          AND status IN ('pending', 'assigned', 'running')
        """,
        task_id,
    )
    room_id = await conn.fetchval(
        "SELECT room_id FROM tasks WHERE id=$1", task_id,
    )
    if room_id is not None:
        await broker.publish(conn, room_id, 0, "task")


async def fail_task(pool: asyncpg.Pool, task_id: UUID) -> None:
    """标记失败，并级联取消所有下游依赖（避免永久 assigned）。"""
    async with pool.acquire() as conn:
        async with conn.transaction():
            await _mark_failed(conn, task_id)


async def retry_or_fail_task(pool: asyncpg.Pool, task_id: UUID) -> str:
    """失败后重试；达到 max_attempts 才最终失败并级联取消下游。"""
    async with pool.acquire() as conn:
        async with conn.transaction():
            row = await conn.fetchrow(
                "SELECT status, attempts, max_attempts FROM tasks "
                "WHERE id=$1 FOR UPDATE",
                task_id,
            )
            if not row:
                return "missing"
            current = row["status"]
            if current in ("completed", "cancelled", "failed"):
                return current
            if row["attempts"] < row["max_attempts"]:
                await conn.execute(
                    "UPDATE tasks SET status='assigned', started_at=NULL "
                    "WHERE id=$1",
                    task_id,
                )
                room_id = await conn.fetchval(
                    "SELECT room_id FROM tasks WHERE id=$1", task_id,
                )
                if room_id is not None:
                    await broker.publish(conn, room_id, 0, "task")
                return "retried"
            await _mark_failed(conn, task_id)
            return "failed"


async def reset_running_tasks(
    pool: asyncpg.Pool,
    room_id: UUID,
    role_id: UUID,
) -> int:
    """runner 启动时回收本 role 遗留的 running 任务（崩溃恢复）。"""
    async with pool.acquire() as conn:
        result = await conn.execute(
            "UPDATE tasks SET status='assigned', started_at=NULL "
            "WHERE room_id=$1 AND assigned_role_id=$2 AND status='running'",
            room_id, role_id,
        )
    try:
        return int(result.split()[-1])
    except (ValueError, IndexError):
        return 0


# ─── Agent 注册表 ─────────────────────────────────────────────────


async def register_agent(pool: asyncpg.Pool, agent: Agent) -> None:
    """幂等写入全局 agents 表（room_roles.agent_id 的外键目标）。"""
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agents
              (id, name, agent_type, launch, description, schema,
               max_concurrent, cooldown_seconds)
            VALUES ($1, $2, $3, $4::jsonb, $5, $6::jsonb, $7, $8)
            ON CONFLICT (id) DO UPDATE SET
              name = EXCLUDED.name,
              agent_type = EXCLUDED.agent_type,
              launch = EXCLUDED.launch,
              description = EXCLUDED.description,
              schema = EXCLUDED.schema,
              max_concurrent = EXCLUDED.max_concurrent,
              cooldown_seconds = EXCLUDED.cooldown_seconds
            """,
            agent.id, agent.name, agent.agent_type.value,
            json.dumps(agent.launch), agent.description,
            json.dumps(agent.schema_) if agent.schema_ is not None else None,
            agent.max_concurrent, agent.cooldown_seconds,
        )


async def get_agent(pool: asyncpg.Pool, agent_id: str) -> Agent | None:
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT id, name, agent_type, launch, description, schema, "
            "max_concurrent, cooldown_seconds FROM agents WHERE id = $1",
            agent_id,
        )
        return _row_to_agent(row) if row else None


async def list_agents(
    pool: asyncpg.Pool,
    agent_type: AgentType | None = None,
) -> list[Agent]:
    async with pool.acquire() as conn:
        if agent_type:
            rows = await conn.fetch(
                "SELECT id, name, agent_type, launch, description, schema, "
                "max_concurrent, cooldown_seconds FROM agents "
                "WHERE agent_type = $1 ORDER BY id",
                agent_type.value,
            )
        else:
            rows = await conn.fetch(
                "SELECT id, name, agent_type, launch, description, schema, "
                "max_concurrent, cooldown_seconds FROM agents ORDER BY id"
            )
        return [_row_to_agent(r) for r in rows]


# ─── helpers ──────────────────────────────────────────────────────


def _row_to_room(row: Any) -> Room:
    return Room(
        id=row["id"],
        name=row["name"],
        goal=row["goal"],
        status=row["status"],
        created_at=row["created_at"],
        closed_at=row["closed_at"],
        owner=row["owner"],
        tags=list(row["tags"]),
        budget_tokens=row["budget_tokens"],
    )


def _row_to_agent(row: Any) -> Agent:
    launch = row["launch"]
    if isinstance(launch, str):
        launch = json.loads(launch)

    schema_ = row["schema"]
    if isinstance(schema_, str):
        schema_ = json.loads(schema_)

    return Agent(
        id=row["id"],
        name=row["name"],
        agent_type=AgentType(row["agent_type"]),
        launch=launch,
        description=row["description"],
        schema_=schema_,
        max_concurrent=row["max_concurrent"],
        cooldown_seconds=row["cooldown_seconds"],
    )


def _row_to_role(row: Any) -> RoomRole:
    return RoomRole(
        id=row["id"],
        room_id=row["room_id"],
        agent_id=row["agent_id"],
        role_type=RoleType(row["role_type"]),
        display_name=row["display_name"],
        description=row["description"],
        can_direct_message_human=row["can_direct_message_human"],
        can_be_directly_addressed_by_human=row["can_be_directly_addressed_by_human"],
        can_call_skill=row["can_call_skill"],
        instance_id=row["instance_id"],
        joined_at=row["joined_at"],
        left_at=row["left_at"],
        last_seen_seq=int(row["last_seen_seq"] or 0),
    )


def _row_to_task(row: Any) -> Task:
    artifacts = row["artifacts"]
    if isinstance(artifacts, str):
        artifacts = json.loads(artifacts)

    return Task(
        id=row["id"],
        room_id=row["room_id"],
        title=row["title"],
        description=row["description"],
        assigned_role_id=row["assigned_role_id"],
        status=TaskStatus(row["status"]),
        depends_on=list(row["depends_on"]),
        priority=row["priority"],
        attempts=row["attempts"],
        max_attempts=row["max_attempts"],
        result_message_id=row["result_message_id"],
        artifacts=artifacts or {},
        created_at=row["created_at"],
        started_at=row["started_at"],
        completed_at=row["completed_at"],
        token_used=row["token_used"],
        tool_calls=row["tool_calls"],
    )