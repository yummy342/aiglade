"""aiglade room 模型单测 — 纯 Pydantic 校验，不需要 PG

运行：pytest tests/test_room_models.py -v
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from aiglade_core.agent.room.models import (
    Agent,
    AgentType,
    MessageKind,
    RoleType,
    Room,
    RoomMessage,
    RoomRole,
    Task,
    TaskStatus,
)


NOW = datetime.now(timezone.utc)


def _mk_room() -> Room:
    return Room(id=uuid4(), name="demo", goal="test", created_at=NOW)


def _mk_skill_role() -> RoomRole:
    return RoomRole(
        id=uuid4(), room_id=uuid4(), agent_id="crawler",
        role_type=RoleType.SKILL, display_name="crawler", joined_at=NOW,
    )


# ─── Room ──────────────────────────────────────────────────────────


class TestRoom:
    def test_default_status_active(self):
        r = _mk_room()
        assert r.status == "active"
        assert r.budget_tokens == 100_000

    def test_invalid_status_rejected(self):
        with pytest.raises(ValidationError):
            Room(id=uuid4(), name="x", goal="y", created_at=NOW, status="bogus")

    def test_owner_default(self):
        assert _mk_room().owner == "default"


# ─── Task ──────────────────────────────────────────────────────────


class TestTask:
    def test_default_status_pending(self):
        t = Task(id=uuid4(), room_id=uuid4(), title="x", created_at=NOW)
        assert t.status == TaskStatus.PENDING

    def test_depends_on_default_empty(self):
        t = Task(id=uuid4(), room_id=uuid4(), title="x", created_at=NOW)
        assert t.depends_on == []


# ─── RoomRole — Skill 默认不能直接对用户（用户核心需求）────────


class TestRoomRole:
    def test_cli_can_message_human(self):
        r = RoomRole(
            id=uuid4(), room_id=uuid4(), role_type=RoleType.CLI,
            display_name="hermes1", joined_at=NOW,
        )
        assert r.can_direct_message_human is True
        assert r.can_be_directly_addressed_by_human is True

    def test_skill_cannot_message_human(self):
        r = _mk_skill_role()
        assert r.can_direct_message_human is False
        assert r.can_be_directly_addressed_by_human is False

    def test_human_can_message_human(self):
        r = RoomRole(
            id=uuid4(), room_id=uuid4(), role_type=RoleType.HUMAN,
            display_name="yummy", joined_at=NOW,
        )
        assert r.can_direct_message_human is True


# ─── RoomMessage — 结构性校验 ────────────────────────────────────


class TestRoomMessage:
    def _mk(self, kind=MessageKind.CLI_THINKING, to_role_ids=None):
        return RoomMessage(
            id=uuid4(), room_id=uuid4(), seq=1,
            from_role_id=uuid4(), to_role_ids=to_role_ids or [],
            kind=kind, content="x", created_at=NOW,
        )

    def test_cli_thinking_can_broadcast(self):
        m = self._mk(kind=MessageKind.CLI_THINKING, to_role_ids=[])
        assert m.to_role_ids == []

    def test_skill_result_must_be_directed(self):
        with pytest.raises(ValidationError) as exc:
            self._mk(kind=MessageKind.SKILL_RESULT, to_role_ids=[])
        assert "SKILL_RESULT must specify to_role_ids" in str(exc.value)

    def test_skill_result_with_target_ok(self):
        m = self._mk(kind=MessageKind.SKILL_RESULT, to_role_ids=[uuid4()])
        assert len(m.to_role_ids) == 1


# ─── Agent ─────────────────────────────────────────────────────────


class TestAgent:
    def test_alias_schema(self):
        """PG 列名是 schema，Pydantic alias 让外部仍叫 schema_。"""
        a = Agent(
            id="crawler", name="Crawler", agent_type=AgentType.SKILL,
            launch={"kind": "subprocess", "cmd": "echo"},
            schema={"input": "str"},
        )
        assert a.schema_ == {"input": "str"}

    def test_populate_by_name(self):
        a = Agent.model_validate({
            "id": "h", "name": "H", "agent_type": "cli",
            "launch": {}, "schema": {"k": "v"},
        })
        assert a.schema_ == {"k": "v"}