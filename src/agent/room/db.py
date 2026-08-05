"""asyncpg 连接池 + Room CRUD

DSN 来源优先级（design §四）：
    1. 环境变量 AIGLADE_PG_DSN（生产/CI）
    2. ~/.aiglade/config.toml [room] dsn（开发）
    3. 启动报错
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any
from uuid import UUID

import asyncpg

from .models import Room

SCHEMA_FILE = Path(__file__).parent / "schema.sql"


def resolve_dsn() -> str:
    """DSN 解析：env > config.toml > 报错。"""
    env_dsn = os.environ.get("AIGLADE_PG_DSN")
    if env_dsn:
        return env_dsn

    config_path = Path.home() / ".aiglade" / "config.toml"
    if config_path.exists():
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