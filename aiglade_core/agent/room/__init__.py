"""aiglade room module — 会议室工作区

公开 API:
    models: Room / Task / RoomRole / RoomMessage / Agent / SkillBinding
    db:    asyncpg pool + CRUD
    repo:  高级查询
    message_bus: emit() 统一入口
    cli:   aiglade.py 调用入口

文档:
    docs/research/2026-08-05-room-data-model.md
    docs/design/2026-08-05-room-mvp-design.md
"""

from .models import (
    Room,
    Task,
    TaskStatus,
    RoomRole,
    RoleType,
    RoomMessage,
    MessageKind,
    Agent,
    AgentType,
    SkillBinding,
)

__all__ = [
    "Room",
    "Task",
    "TaskStatus",
    "RoomRole",
    "RoleType",
    "RoomMessage",
    "MessageKind",
    "Agent",
    "AgentType",
    "SkillBinding",
]