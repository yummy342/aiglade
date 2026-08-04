# aiglade Room 数据模型 — 2026-08-05

**目的**：在 aiglade 已有 Pipeline / FreeModel / CLI agent 之上，定义会议室工作区的完整数据模型。

---

## 一、实体关系图

```
┌─────────────────────────────────────────────────────────────┐
│                          Workspace                          │
│  (单实例：~/)                                              │
└────────────┬────────────────────────────────────────────────┘
             │ 1:N
             ▼
┌─────────────────────────────────────────────────────────────┐
│                            Room                              │
│  id · name · goal · status · created_at · closed_at        │
└──────┬──────────────┬──────────────┬───────────────┬───────┘
       │ 1:N          │ 1:N          │ 1:N           │ 1:N
       ▼              ▼              ▼               ▼
┌──────────┐  ┌──────────────┐  ┌──────────────┐  ┌────────────────┐
│  Task    │  │ RoomRole     │  │ RoomMessage  │  │ SkillBinding   │
│ 状态机   │  │ (人/CLI/技能)│  │ 共享 log     │  │ skill × room   │
└────┬─────┘  └──────┬───────┘  └──────┬───────┘  └────────────────┘
     │               │                  │
     │ N:1           │ N:1              │
     └───────────────┼──────────────────┘
                     ▼
            ┌────────────────┐
            │   Agent        │ (全局：CLI agent + Skill agent 注册表)
            │ type=cli|skill │
            └────────────────┘
```

---

## 二、实体定义

### 2.1 Workspace（单例）

```python
class Workspace(BaseModel):
    """整个 aiglade 实例 = 一个工作区。
    单租户阶段不需要复杂 Workspace 树，DB 单行即可。"""
    id: str = "default"
    name: str = "Aiglade Workspace"
    created_at: datetime
```

### 2.2 Room

```python
class Room(BaseModel):
    """会议室 = 一个项目工作区。
    状态机：active → paused → closed"""
    id: str                    # UUID
    name: str                  # "广东制造业获客"
    goal: str                  # 用户给的原始目标（自然语言）
    status: Literal["active", "paused", "closed"] = "active"
    created_at: datetime
    closed_at: datetime | None = None
    owner: str                 # 用户 ID（单租户阶段 = "default"）

    # 元数据
    tags: list[str] = []       # ["marketing", "广东", "B2B"]
    budget_tokens: int = 100_000   # Room-level token 上限
```

### 2.3 Task

```python
class TaskStatus(str, Enum):
    PENDING     = "pending"
    ASSIGNED    = "assigned"
    RUNNING     = "running"
    NEEDS_REVIEW = "needs_review"  # 外部写操作前的人工审核点
    COMPLETED   = "completed"
    FAILED      = "failed"
    CANCELLED   = "cancelled"

class Task(BaseModel):
    id: str
    room_id: str
    title: str                 # "搜索 50 家广东制造业企业"
    description: str           # 详细描述
    assigned_role_id: str | None   # 哪个 RoomRole 负责
    status: TaskStatus = TaskStatus.PENDING

    # 依赖（可选，P2 阶段才用 DAG）
    depends_on: list[str] = []    # task_id 列表

    # 产出
    result_message_id: str | None    # 完成后指向 RoomMessage
    artifacts: dict[str, str] = {}   # {"leads_csv": "file://..."}

    # 审计
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    token_used: int = 0
    tool_calls: int = 0
```

### 2.4 RoomRole（角色分配）

```python
class RoleType(str, Enum):
    HUMAN = "human"          # 人（owner/观察者）
    CLI   = "cli"            # CLI agent（PM/项目经理）
    SKILL = "skill"          # 技能 agent（重工具）

class RoomRole(BaseModel):
    """Room 内每个成员的可见身份。
    关键字段：visibility（决定谁能看到谁的消息）"""
    id: str
    room_id: str
    agent_id: str | None      # 关联到全局 Agent（human 时为 None）
    role_type: RoleType

    # 人/CLI/技能 三层标识
    display_name: str         # "hermes1" / "crawler" / "yummy"
    description: str          # "负责拆任务 + 调度技能 agent"

    # 权限分层（用户核心需求）
    can_direct_message_human: bool = True   # CLI 默认 True，Skill 默认 False
    can_be_directly_addressed_by_human: bool = True   # 同上
    can_call_skill: bool = True              # CLI/Skill 都能调用技能

    # 实例隔离（同一项目多个 hermes1+hermes2）
    instance_id: str | None = None    # hermes1 / hermes2（CLI 类型才有）

    joined_at: datetime
    left_at: datetime | None = None
```

**关键不变量**：
- Skill agent 在 Room 里 `can_be_directly_addressed_by_human=False`（用户不能 @它）
- Skill agent 在 Room 里 `can_direct_message_human=False`（产出只回给调它的 CLI）

### 2.5 RoomMessage（共享上下文）

```python
class MessageKind(str, Enum):
    USER_TO_CLI    = "user→cli"       # 人指挥 CLI
    CLI_THINKING   = "cli:thinking"   # CLI 推理过程
    CLI_TO_SKILL   = "cli→skill"      # CLI 调用技能
    SKILL_RESULT   = "skill→cli"      # 技能返回给 CLI
    CLI_TO_USER    = "cli→user"       # CLI 汇报给人
    CLI_TO_CLI     = "cli→cli"        # CLI 之间协作
    SYSTEM         = "system"         # 系统事件（任务创建/熔断等）

class RoomMessage(BaseModel):
    id: str
    room_id: str
    from_role_id: str              # 谁发的
    to_role_ids: list[str] = []    # 目标（空 = 广播给所有可见 role）
    kind: MessageKind

    # 双通道（复用已有 PipelineMessage 结构）
    content: str                   # 自然语言（给 LLM 理解 + 人看）
    instruct: dict = {}            # 结构化数据（程序化消费）

    # 可见性
    visible_to_role_ids: list[str] | None = None  # None = 全部可见

    # 审计
    created_at: datetime
    token_used: int = 0            # 本条消息消耗
    parent_message_id: str | None  # 引用关系（CLI→Skill 时指向上一条 CLI 思考）

    artifacts: dict[str, str] = {}  # file:// 引用（同 PipelineMessage）
```

**关键设计**：message 全部进 Room log，人和 CLI 都能看完整时间线。技能 agent 的 tool call 也在 log 里——这就是"可见调度"。

### 2.6 Agent（全局注册表）

```python
class AgentType(str, Enum):
    CLI   = "cli"      # 启动命令行工具（hermes/codex/claude/deepseek）
    SKILL = "skill"    # 调用某个 service / CLI

class Agent(BaseModel):
    """全局 agent 注册表。
    RoomRole 是 Agent 在特定 Room 内的身份绑定。"""
    id: str                    # "hermes" / "crawler"
    name: str
    agent_type: AgentType

    # 启动方式
    # - CLI: command + args
    # - SKILL: http endpoint / mcp name / sub-cli
    launch: dict               # {"kind": "cli", "cmd": "...", "args": [...]}

    # Skill 描述（用于 LLM 理解何时调用）
    description: str           # "爬取网页，提取正文和链接"
    schema: dict | None = None # OpenAI function schema 或 MCP tool schema

    # 限流 / 配额
    max_concurrent: int = 1
    cooldown_seconds: int = 0
```

### 2.7 SkillBinding（skill × room 绑定，可选）

```python
class SkillBinding(BaseModel):
    """Skill agent 绑定到 Room（多对多）。
    P0 阶段可省略（全局可用），P1 阶段做 per-room 权限。"""
    room_id: str
    agent_id: str               # skill agent
    granted_at: datetime
    granted_by_role_id: str     # 谁授予的（CLI 或人）
```

---

## 三、CLI agent 多实例隔离机制

用户核心需求："一项目可以有 hermes1 + hermes2（同一个 CLI 有两个 agent）"

**方案 B：独立进程**

```
Room r1 创建 → 启动 hermes1 (process pid=1001, instance_id=hermes1)
            → 启动 hermes2 (process pid=1002, instance_id=hermes2)
```

- 每个进程独立 memory（mcshared recall 隔离）
- 每个进程独立 tool call trace（visible 各自独立）
- 进程崩溃不影响对方
- 资源占用高（每个 hermes 几百 MB）

**实现**：

```python
# aiglade.py 新增
def cmd_room_open(name: str, goal: str, cli_count: int = 1):
    """打开 Room，启动 N 个独立 CLI agent 进程"""
    room = Room.create(name=name, goal=goal)
    for i in range(cli_count):
        instance_id = f"cli-{i+1}"
        launch_cli_agent(room.id, instance_id=instance_id)

# 进程隔离细节：每个 hermes 用独立 --workspace-dir
# 共享 Room log 通过 mcshared recall（同一 Room id 拉取）
```

---

## 四、消息流示例

```
[1] Room 创建
    RoomMessage(kind=SYSTEM, content="Room r1 created: 广东制造业获客")

[2] 人 → CLI（指挥）
    RoomMessage(
        from=human_role, to=[cli1_role],
        kind=USER_TO_CLI,
        content="找 50 家广东制造业企业，整理联系方式"
    )

[3] CLI 推理
    RoomMessage(
        from=cli1_role, to=[],
        kind=CLI_THINKING,
        content="需要爬虫 → 调 crawler skill"
    )

[4] CLI → Skill（调度）
    RoomMessage(
        from=cli1_role, to=[crawler_role],
        kind=CLI_TO_SKILL,
        instruct={"tool": "crawl", "args": {"query": "广东 制造业", "limit": 50}}
    )

[5] Skill → CLI（回执）
    RoomMessage(
        from=crawler_role, to=[cli1_role],
        kind=SKILL_RESULT,
        instruct={"results": [...50家...], "file": "pipeline/r1/leads.json"}
    )

[6] CLI → 人（汇报）
    RoomMessage(
        from=cli1_role, to=[human_role],
        kind=CLI_TO_USER,
        content="找到 50 家企业，整理见 file://pipeline/r1/leads.json"
    )

[7] Room log 完整保留 [1]~[6]，所有 role 可见
```

---

## 五、存储（PostgreSQL schema）

选型理由：Room 是高频写入（每个 tool call 一条 message）+ 多 CLI agent 并发 + JSONB 检索 + 未来全文搜索。SQLite 不够用，直接 PostgreSQL。

```sql
CREATE TABLE rooms (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name            TEXT NOT NULL,
    goal            TEXT,
    status          TEXT NOT NULL DEFAULT 'active',  -- active/paused/closed
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    closed_at       TIMESTAMPTZ,
    owner           TEXT NOT NULL DEFAULT 'default',
    tags            TEXT[] NOT NULL DEFAULT '{}',
    budget_tokens   INTEGER NOT NULL DEFAULT 100000
);

CREATE TABLE tasks (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    room_id             UUID NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
    title               TEXT NOT NULL,
    description         TEXT,
    assigned_role_id    UUID,                        -- 不外键，role 可能跨 room
    status              TEXT NOT NULL DEFAULT 'pending',
    depends_on          UUID[] NOT NULL DEFAULT '{}',
    result_message_id   UUID,
    artifacts           JSONB NOT NULL DEFAULT '{}',
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    started_at          TIMESTAMPTZ,
    completed_at        TIMESTAMPTZ,
    token_used          INTEGER NOT NULL DEFAULT 0,
    tool_calls          INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE agents (
    id                  TEXT PRIMARY KEY,
    name                TEXT NOT NULL,
    agent_type          TEXT NOT NULL,           -- 'cli' | 'skill'
    launch              JSONB NOT NULL,
    description         TEXT,
    schema              JSONB,
    max_concurrent      INTEGER NOT NULL DEFAULT 1,
    cooldown_seconds    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE room_roles (
    id                                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    room_id                             UUID NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
    agent_id                            TEXT REFERENCES agents(id),
    role_type                           TEXT NOT NULL,   -- 'human' | 'cli' | 'skill'
    display_name                        TEXT NOT NULL,
    description                         TEXT,
    can_direct_message_human            BOOLEAN NOT NULL DEFAULT TRUE,
    can_be_directly_addressed_by_human  BOOLEAN NOT NULL DEFAULT TRUE,
    can_call_skill                      BOOLEAN NOT NULL DEFAULT TRUE,
    instance_id                         TEXT,
    joined_at                           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    left_at                             TIMESTAMPTZ
);

CREATE TABLE room_messages (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    room_id             UUID NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
    from_role_id        UUID NOT NULL,
    to_role_ids         UUID[] NOT NULL DEFAULT '{}',
    kind                TEXT NOT NULL,
    content             TEXT NOT NULL,
    instruct            JSONB NOT NULL DEFAULT '{}',
    visible_to_role_ids UUID[],                          -- NULL = 全部
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    token_used          INTEGER NOT NULL DEFAULT 0,
    parent_message_id   UUID,
    artifacts           JSONB NOT NULL DEFAULT '{}'
);

-- RoomMessage 是写热点：用 BRIN 索引按时间检索
CREATE INDEX idx_messages_room_created ON room_messages (room_id, created_at DESC);
CREATE INDEX idx_messages_kind ON room_messages (kind);
CREATE INDEX idx_tasks_room_status ON tasks (room_id, status);
CREATE INDEX idx_roles_room ON room_roles (room_id);
CREATE INDEX idx_rooms_status ON rooms (status) WHERE status != 'closed';
CREATE INDEX idx_agents_type ON agents (agent_type);

-- GIN 索引：JSONB 字段检索
CREATE INDEX idx_messages_instruct ON room_messages USING GIN (instruct);
CREATE INDEX idx_tasks_artifacts ON tasks USING GIN (artifacts);

-- 全文搜索（Room log 检索，W2 启用）
CREATE INDEX idx_messages_content_fts ON room_messages USING GIN (to_tsvector('simple', content));
```

**关键选型说明**

| 选择 | 理由 |
|------|------|
| UUID 主键 | Room 跨进程，UUID 避免冲突 |
| JSONB 而非 JSON text | 支持 GIN 索引 + JSON 路径查询 |
| `TIMESTAMPTZ` 而非 `TEXT` | 时区安全，便于跨地区部署 |
| BRIN / GIN 索引 | RoomMessage 高频写，BRIN 比 B-tree 紧凑；JSONB 用 GIN |
| `tasks.assigned_role_id` 不外键 | role 可跨 room，软引用 |
| `ON DELETE CASCADE` 在 room | room 关闭自动清理关联数据 |

---

## 六、阶段 3 交付

本文 = 完整数据模型 + PostgreSQL schema。
阶段 4 = 在此基础上选 MVP 范围 + 排风险 + 路线图。