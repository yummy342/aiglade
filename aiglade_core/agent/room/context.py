"""Room 启动上下文：DB 最近消息 + 可选 mcshared 召回

mcshared 端点是可选的：设置 AIGLADE_MCSHARED_RECALL_URL（可加 MCSHARED_TOKEN）
才会调用；失败/超时静默回退到 DB 上下文，不影响 runner 启动。
"""

from __future__ import annotations

import asyncio
import json
import os
from uuid import UUID

import asyncpg

from aiglade_core.providers.http import curl_post_json
from aiglade_core.security import redact

from .message_bus import list_messages

RECALL_LIMIT = 5
RECALL_TIMEOUT = 5


def recall_mcshared(
    query: str,
    url: str | None = None,
    token: str | None = None,
    limit: int = RECALL_LIMIT,
    timeout: int = RECALL_TIMEOUT,
) -> list[str]:
    """向 mcshared 召回，返回文本片段；未配置或失败返回 []。"""
    url = (url if url is not None else os.environ.get(
        "AIGLADE_MCSHARED_RECALL_URL", "",
    )).strip()
    token = token if token is not None else os.environ.get(
        "MCSHARED_TOKEN", "",
    )
    if not url or not query:
        return []

    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    result = curl_post_json(
        url, headers, {"query": query, "limit": limit}, timeout=timeout,
    )
    if result is None or result.returncode != 0:
        return []
    try:
        data = json.loads(result.stdout or "")
    except json.JSONDecodeError:
        return []

    items = data.get("items") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return []

    out: list[str] = []
    for item in items[:limit]:
        if isinstance(item, str):
            text = item
        elif isinstance(item, dict):
            text = (
                item.get("content") or item.get("text") or item.get("title")
                or ""
            )
        else:
            continue
        text = redact(str(text)).strip()
        if text:
            out.append(text[:300])
    return out


async def build_context(
    pool: asyncpg.Pool,
    room_id: UUID,
    db_limit: int = 20,
) -> str:
    """DB 最近消息 + 可选 mcshared 召回，拼成只读上下文。"""
    history = await list_messages(pool, room_id, limit=db_limit)
    lines = []
    for msg in reversed(history):
        text = redact(msg.content or "")[:200].replace("\n", " ")
        lines.append(f"[{msg.seq}] {msg.kind.value}: {text}")
    db_context = "\n".join(lines)[-4000:]

    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT name, goal FROM rooms WHERE id = $1", room_id,
        )
    query = " ".join(filter(None, [
        row["name"] if row else "",
        row["goal"] if row else "",
    ])).strip()

    recalled: list[str] = []
    if query and os.environ.get("AIGLADE_MCSHARED_RECALL_URL"):
        recalled = await asyncio.to_thread(recall_mcshared, query)

    parts = []
    if db_context:
        parts.append("最近 Room 记录：\n" + db_context)
    if recalled:
        parts.append(
            "mcshared 召回：\n" + "\n".join(f"- {item}" for item in recalled)
        )
    return "\n\n".join(parts)
