-- aiglade room schema (PostgreSQL 16+)
-- 对应 docs/design/2026-08-05-room-mvp-design.md §五 + §十
-- Pydantic 模型对应 aiglade_core/agent/room/models.py

CREATE EXTENSION IF NOT EXISTS pgcrypto;  -- gen_random_uuid()

-- ─── rooms ──────────────────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS rooms (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name            TEXT NOT NULL,
    goal            TEXT,
    status          TEXT NOT NULL DEFAULT 'active'
                       CHECK (status IN ('active', 'paused', 'closed')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    closed_at       TIMESTAMPTZ,
    owner           TEXT NOT NULL DEFAULT 'default',
    tags            TEXT[] NOT NULL DEFAULT '{}',
    budget_tokens   INTEGER NOT NULL DEFAULT 100000
);

CREATE INDEX IF NOT EXISTS idx_rooms_status
    ON rooms (status) WHERE status != 'closed';

-- ─── agents（全局注册表）──────────────────────────────────────────

CREATE TABLE IF NOT EXISTS agents (
    id                  TEXT PRIMARY KEY,
    name                TEXT NOT NULL,
    agent_type          TEXT NOT NULL
                            CHECK (agent_type IN ('cli', 'skill')),
    launch              JSONB NOT NULL,
    description         TEXT,
    schema              JSONB,
    max_concurrent      INTEGER NOT NULL DEFAULT 1,
    cooldown_seconds    INTEGER NOT NULL DEFAULT 0,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_agents_type ON agents (agent_type);

-- ─── room_roles（房间内成员身份）────────────────────────────────

CREATE TABLE IF NOT EXISTS room_roles (
    id                                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    room_id                             UUID NOT NULL
                                            REFERENCES rooms(id) ON DELETE CASCADE,
    agent_id                            TEXT
                                            REFERENCES agents(id),
    role_type                           TEXT NOT NULL
                                            CHECK (role_type IN ('human', 'cli', 'skill')),
    display_name                        TEXT NOT NULL,
    description                         TEXT,
    can_direct_message_human            BOOLEAN NOT NULL DEFAULT TRUE,
    can_be_directly_addressed_by_human  BOOLEAN NOT NULL DEFAULT TRUE,
    can_call_skill                      BOOLEAN NOT NULL DEFAULT TRUE,
    instance_id                         TEXT,
    joined_at                           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    left_at                             TIMESTAMPTZ,
    last_seen_seq                       BIGINT NOT NULL DEFAULT 0
);

-- 旧库补列（重启不重复消费消息）
ALTER TABLE room_roles
    ADD COLUMN IF NOT EXISTS last_seen_seq BIGINT NOT NULL DEFAULT 0;

CREATE INDEX IF NOT EXISTS idx_roles_room ON room_roles (room_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_roles_room_instance
    ON room_roles (room_id, instance_id)
    WHERE instance_id IS NOT NULL;

-- ─── tasks ────────────────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS tasks (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    room_id             UUID NOT NULL
                            REFERENCES rooms(id) ON DELETE CASCADE,
    title               TEXT NOT NULL,
    description         TEXT,
    assigned_role_id    UUID,  -- 不外键，软引用
    status              TEXT NOT NULL DEFAULT 'pending'
                            CHECK (status IN (
                                'pending', 'assigned', 'running',
                                'needs_review', 'completed',
                                'failed', 'cancelled'
                            )),
    depends_on          UUID[] NOT NULL DEFAULT '{}',
    priority            INTEGER NOT NULL DEFAULT 0,
    attempts            INTEGER NOT NULL DEFAULT 0,
    max_attempts        INTEGER NOT NULL DEFAULT 3,
    result_message_id   UUID,
    artifacts           JSONB NOT NULL DEFAULT '{}',
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    started_at          TIMESTAMPTZ,
    completed_at        TIMESTAMPTZ,
    token_used          INTEGER NOT NULL DEFAULT 0,
    tool_calls          INTEGER NOT NULL DEFAULT 0
);

-- 旧库补列
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS priority INTEGER NOT NULL DEFAULT 0;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS attempts INTEGER NOT NULL DEFAULT 0;
ALTER TABLE tasks ADD COLUMN IF NOT EXISTS max_attempts INTEGER NOT NULL DEFAULT 3;

CREATE INDEX IF NOT EXISTS idx_tasks_room_status
    ON tasks (room_id, status);
CREATE INDEX IF NOT EXISTS idx_tasks_priority
    ON tasks (room_id, status, priority DESC, created_at);
CREATE INDEX IF NOT EXISTS idx_tasks_artifacts
    ON tasks USING GIN (artifacts);

-- ─── room_messages（写热点）─────────────────────────────────────

CREATE TABLE IF NOT EXISTS room_messages (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    room_id             UUID NOT NULL
                            REFERENCES rooms(id) ON DELETE CASCADE,
    seq                 BIGSERIAL NOT NULL,
    trace_id            TEXT,
    from_role_id        UUID NOT NULL,
    to_role_ids         UUID[] NOT NULL DEFAULT '{}',
    kind                TEXT NOT NULL,
    content             TEXT NOT NULL,
    instruct            JSONB NOT NULL DEFAULT '{}',
    visible_to_role_ids UUID[],
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    token_used          INTEGER NOT NULL DEFAULT 0,
    parent_message_id   UUID,
    artifacts           JSONB NOT NULL DEFAULT '{}',
    UNIQUE (room_id, seq)
);

CREATE INDEX IF NOT EXISTS idx_messages_room_seq
    ON room_messages (room_id, seq DESC);
CREATE INDEX IF NOT EXISTS idx_messages_kind
    ON room_messages (kind);
CREATE INDEX IF NOT EXISTS idx_messages_instruct
    ON room_messages USING GIN (instruct);
CREATE INDEX IF NOT EXISTS idx_messages_content_fts
    ON room_messages USING GIN (to_tsvector('simple', content));

-- ─── skill_bindings（W2 启用）───────────────────────────────────

CREATE TABLE IF NOT EXISTS skill_bindings (
    room_id             UUID NOT NULL
                            REFERENCES rooms(id) ON DELETE CASCADE,
    agent_id            TEXT NOT NULL
                            REFERENCES agents(id),
    granted_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    granted_by_role_id  UUID NOT NULL,
    PRIMARY KEY (room_id, agent_id)
);