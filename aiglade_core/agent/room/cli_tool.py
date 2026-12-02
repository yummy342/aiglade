"""message_cli — CLI-to-CLI 消息（fire-and-forget）

    message_cli(cli="hermes2", content="帮我看下 X")

只负责把 CLI_TO_CLI 消息投递到目标 CLI role，不等待回复。
"""

from __future__ import annotations

import asyncio
from uuid import UUID

import asyncpg

from ...tools.base import BaseTool, ToolCategory, ToolContext, ToolDefinition
from . import db
from .message_bus import emit
from .models import MessageKind, RoomRole


class MessageCliTool(BaseTool):
    category = ToolCategory.MCP

    def __init__(self, room_id: UUID, caller_role: RoomRole, peers: dict[str, UUID]):
        self.room_id = room_id
        self.caller_role = caller_role
        self.peers = dict(peers)

    def definition(self) -> ToolDefinition:
        names = ", ".join(self.peers) or "(none)"
        return ToolDefinition(
            name="message_cli",
            description=(
                "Send a message to another CLI agent in this Room. "
                f"Available peers: {names}."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "cli": {"type": "string", "description": "Peer CLI name"},
                    "content": {"type": "string", "description": "Message text"},
                },
                "required": ["cli", "content"],
            },
        )

    def execute(self, context: ToolContext, cli: str, content: str, **kwargs) -> str:
        role_id = self.peers.get(cli)
        if role_id is None:
            return (
                f"Error: unknown CLI '{cli}'. "
                f"Available: {', '.join(self.peers) or '(none)'}"
            )
        try:
            asyncio.run(self._send(role_id, content))
        except Exception as exc:
            return f"Error: message_cli failed: {exc}"
        return f"sent to {cli}"

    async def _send(self, peer_id: UUID, content: str) -> None:
        pool = await asyncpg.create_pool(
            dsn=db.resolve_dsn(), min_size=1, max_size=1,
        )
        try:
            await emit(
                pool, self.room_id, self.caller_role,
                MessageKind.CLI_TO_CLI, content, to_role_ids=[peer_id],
            )
        finally:
            await pool.close()
