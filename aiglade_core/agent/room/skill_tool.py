"""call_skill — 让 Room 内 CLI 调用 Skill agent

工具同步执行（AgentRuntime 的 registry.execute 是同步的），内部用独立
事件循环 + 独立 asyncpg 连接完成一轮 CLI→Skill→CLI：

    1) emit CLI_TO_SKILL（to_role_ids=[skill_role]）
    2) 轮询 SKILL_RESULT（parent_message_id == 请求消息 id）
    3) 把结果作为工具输出返回给模型
"""

from __future__ import annotations

import asyncio
import time
from uuid import UUID

import asyncpg

from ...tools.base import BaseTool, ToolCategory, ToolContext, ToolDefinition
from . import db
from .message_bus import emit, list_messages
from .models import MessageKind, RoomRole


class CallSkillTool(BaseTool):
    category = ToolCategory.MCP

    def __init__(
        self,
        room_id: UUID,
        caller_role: RoomRole,
        skills: dict[str, UUID],
        timeout: float = 120.0,
    ):
        self.room_id = room_id
        self.caller_role = caller_role
        self.skills = dict(skills)
        self.timeout = timeout

    def definition(self) -> ToolDefinition:
        names = ", ".join(self.skills) or "(none)"
        return ToolDefinition(
            name="call_skill",
            description=(
                "Call a Room skill agent and wait for its result. "
                f"Available skills: {names}."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "skill": {"type": "string", "description": "Skill name"},
                    "input": {"type": "string", "description": "Input text"},
                },
                "required": ["skill", "input"],
            },
        )

    def execute(self, context: ToolContext, skill: str, input: str, **kwargs) -> str:
        role_id = self.skills.get(skill)
        if role_id is None:
            return (
                f"Error: unknown skill '{skill}'. "
                f"Available: {', '.join(self.skills) or '(none)'}"
            )
        try:
            return asyncio.run(self._roundtrip(skill, role_id, input))
        except Exception as exc:
            return f"Error: call_skill failed: {exc}"

    async def _roundtrip(self, skill: str, skill_role_id: UUID, text: str) -> str:
        pool = await asyncpg.create_pool(
            dsn=db.resolve_dsn(), min_size=1, max_size=1,
        )
        try:
            request = await emit(
                pool, self.room_id, self.caller_role,
                MessageKind.CLI_TO_SKILL, text,
                to_role_ids=[skill_role_id],
                instruct={"skill": skill, "input": text},
            )
            cursor = request.seq
            deadline = time.time() + self.timeout
            while time.time() < deadline:
                messages = await list_messages(
                    pool, self.room_id, since_seq=cursor,
                    limit=100, ascending=True,
                )
                for msg in messages:
                    cursor = max(cursor, msg.seq)
                    if (msg.kind == MessageKind.SKILL_RESULT
                            and msg.parent_message_id == request.id):
                        return msg.content
                await asyncio.sleep(0.5)
            return f"Error: skill '{skill}' timed out after {self.timeout}s"
        finally:
            await pool.close()
