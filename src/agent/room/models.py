"""Pydantic 模型 — Room / Task / RoomRole / RoomMessage / Agent / SkillBinding

与 PostgreSQL schema.sql 一一对应。
校验规则遵循 docs/design/2026-08-05-room-mvp-design.md §三。
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator


# ─── Enum ──────────────────────────────────────────────────────────


class TaskStatus(str, Enum):
    PENDING = "pending"
    ASSIGNED = "assigned"
    RUNNING = "running"
    NEEDS_REVIEW = "needs_review"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class RoleType(str, Enum):
    HUMAN = "human"
    CLI = "cli"
    SKILL = "skill"


class MessageKind(str, Enum):
    USER_TO_CLI = "user→cli"
    CLI_THINKING = "cli:thinking"
    CLI_TO_SKILL = "cli→skill"
    SKILL_RESULT = "skill→cli"
    CLI_TO_USER = "cli→user"
    CLI_TO_CLI = "cli→cli"
    SYSTEM = "system"


class AgentType(str, Enum):
    CLI = "cli"
    SKILL = "skill"


# ─── Workspace（单例，MVP 不持久化）──────────────────────────────


class Workspace(BaseModel):
    id: str = "default"
    name: str = "Aiglade Workspace"
    created_at: datetime


# ─── Room ──────────────────────────────────────────────────────────


class Room(BaseModel):
    id: UUID
    name: str
    goal: str
    status: Literal["active", "paused", "closed"] = "active"
    created_at: datetime
    closed_at: datetime | None = None
    owner: str = "default"
    tags: list[str] = Field(default_factory=list)
    budget_tokens: int = 100_000


# ─── Task ──────────────────────────────────────────────────────────


class Task(BaseModel):
    id: UUID
    room_id: UUID
    title: str
    description: str | None = None
    assigned_role_id: UUID | None = None
    status: TaskStatus = TaskStatus.PENDING
    depends_on: list[UUID] = Field(default_factory=list)
    priority: int = 0
    attempts: int = 0
    max_attempts: int = 3
    result_message_id: UUID | None = None
    artifacts: dict[str, str] = Field(default_factory=dict)
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    token_used: int = 0
    tool_calls: int = 0


# ─── RoomRole ──────────────────────────────────────────────────────


class RoomRole(BaseModel):
    id: UUID
    room_id: UUID
    agent_id: str | None = None
    role_type: RoleType
    display_name: str
    description: str | None = None
    can_direct_message_human: bool = True
    can_be_directly_addressed_by_human: bool = True
    can_call_skill: bool = True
    instance_id: str | None = None
    joined_at: datetime
    left_at: datetime | None = None
    last_seen_seq: int = 0

    @model_validator(mode="after")
    def _skill_visibility_default(self):
        """Skill agent 默认不能被人直接指挥（用户核心需求）。"""
        if self.role_type == RoleType.SKILL:
            self.can_direct_message_human = False
            self.can_be_directly_addressed_by_human = False
        return self


# ─── RoomMessage ───────────────────────────────────────────────────


class RoomMessage(BaseModel):
    id: UUID
    room_id: UUID
    seq: int  # BIGSERIAL，PG 自动生成
    trace_id: str | None = None  # FreeModel trace 透传
    from_role_id: UUID
    to_role_ids: list[UUID] = Field(default_factory=list)
    kind: MessageKind
    content: str
    instruct: dict = Field(default_factory=dict)
    visible_to_role_ids: list[UUID] | None = None  # None = 全可见
    created_at: datetime
    token_used: int = 0
    parent_message_id: UUID | None = None
    artifacts: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _skill_result_must_be_directed(self):
        """结构性约束：SKILL_RESULT 必须指定 to_role_ids。
        业务约束（Skill 不能 broadcast）由 emit() 事务层校验。"""
        if self.kind == MessageKind.SKILL_RESULT and not self.to_role_ids:
            raise ValueError("SKILL_RESULT must specify to_role_ids")
        return self


# ─── Agent（全局注册表）───────────────────────────────────────────


class Agent(BaseModel):
    id: str
    name: str
    agent_type: AgentType
    launch: dict  # {"kind": "cli", "cmd": "...", "args": [...]}
    description: str | None = None
    schema_: dict | None = Field(None, alias="schema")  # PG 列名是 schema
    max_concurrent: int = 1
    cooldown_seconds: int = 0

    model_config = {"populate_by_name": True}


# ─── SkillBinding（per-room skill 授权，W2）──────────────────────


class SkillBinding(BaseModel):
    room_id: UUID
    agent_id: str
    granted_at: datetime
    granted_by_role_id: UUID