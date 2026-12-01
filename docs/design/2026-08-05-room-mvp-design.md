# aiglade Room MVP — 设计文档

**目的**：把 research 4 份文档的结论落地为可实施的具体设计。动手前必读。

---

## 一、模块拆分

```
src/agent/room/
├── __init__.py        公开 API: Room / Task / RoomRole / RoomMessage / Agent
├── models.py          Pydantic 模型（7 实体），与 PG schema 一一对应
├── schema.sql         PostgreSQL DDL（5 张表 + 索引）
├── db.py              asyncpg 连接池 + CRUD 函数（async）
├── repo.py            高级操作（事务、跨表查询、对账）
├── message_bus.py     所有 CLI/Skill/Human 消息统一入口（落 RoomMessage）
└── cli.py             aiglade.py 调用：room/task 子命令实现
```

依赖关系：
```
models.py ← db.py ← repo.py ← message_bus.py / cli.py
schema.sql ← db.py 启动时执行（CREATE TABLE IF NOT EXISTS）
```

外部依赖：
- `asyncpg` ≥ 0.29（连接池）—— **当前 aiglade requirements.txt 未含，需 Day 1 加**
- `pydantic` ≥ 2.0（确认 src/agent/message.py 用的是 v2 语法）
- `pytest-asyncio` ≥ 0.23（测试用）
- 复用 `src/agent/message.py` 的 `PipelineMessage` 双通道结构
- 复用 `src/agent/guard.py` 的 `PipelineGuard` 熔断

**Day 1 必做**：`pip install asyncpg pytest-asyncio` + 更新 `requirements.txt`。

---

## 二、接口契约（核心函数签名）

### 2.1 db.py — 连接池 + CRUD

```python
# db.py 公开 API
async def init_pool(dsn: str, min_size: int = 2, max_size: int = 10) -> Pool
async def close_pool(pool: Pool) -> None

# Room
async def create_room(pool: Pool, name: str, goal: str, owner: str = "default") -> Room
async def get_room(pool: Pool, room_id: UUID) -> Room | None
async def list_rooms(pool: Pool, status: str | None = None) -> list[Room]
async def close_room(pool: Pool, room_id: UUID) -> None

# Task
async def create_task(pool: Pool, room_id: UUID, title: str, ...) -> Task
async def assign_task(pool: Pool, task_id: UUID, role_id: UUID) -> Task
async def update_task_status(pool: Pool, task_id: UUID, status: TaskStatus) -> Task

# RoomRole
async def add_role(pool: Pool, room_id: UUID, agent_id: str, role_type: RoleType, ...) -> RoomRole
async def list_roles(pool: Pool, room_id: UUID) -> list[RoomRole]

# RoomMessage
async def append_message(pool: Pool, msg: RoomMessage) -> None
async def list_messages(pool: Pool, room_id: UUID, since_seq: int | None = None, limit: int = 100) -> list[RoomMessage]
#                ^^^^^^^^^^^^^^^^
# cursor 用 seq (BIGSERIAL) 而非 (created_at + id)，
# 避免相同 created_at 漏/重，PG 索引 (room_id, seq) 直接 range scan

# Agent
async def register_agent(pool: Pool, agent: Agent) -> None
async def get_agent(pool: Pool, agent_id: str) -> Agent | None
async def list_agents(pool: Pool, agent_type: AgentType | None = None) -> list[Agent]
```

### 2.2 message_bus.py — 消息统一入口

```python
async def emit(
    pool: Pool,
    room_id: UUID,
    from_role: RoomRole,
    kind: MessageKind,
    content: str,
    instruct: dict | None = None,
    to_role_ids: list[UUID] | None = None,
    parent_message_id: UUID | None = None,
    artifacts: dict | None = None,
    token_used: int = 0,
) -> RoomMessage
```

**单一入口**：所有 CLI / Skill / Human 消息都走 `emit()`，统一权限校验 + 日志 + 审计。

### 2.3 cli.py — aiglade.py 子命令

```python
# aiglade room 子命令
async def cmd_room_open(args) -> int       # 解析 --name --goal --cli --skill
async def cmd_room_list(args) -> int       # 列出 Room
async def cmd_room_watch(args) -> int      # tail -f RoomMessage
async def cmd_room_close(args) -> int      # 关闭 Room
async def cmd_task_assign(args) -> int     # 分配 Task 给 Role
```

---

## 三、Pydantic 模型要点

```python
class Room(BaseModel):
    id: UUID
    name: str
    goal: str
    status: Literal["active", "paused", "closed"] = "active"
    created_at: datetime
    closed_at: datetime | None = None
    owner: str = "default"
    tags: list[str] = []
    budget_tokens: int = 100_000

class RoomMessage(BaseModel):
    id: UUID
    room_id: UUID
    seq: int                    # 房间内自增序号（BIGSERIAL），保证时序
    trace_id: str | None = None # 贯穿 FreeModel trace，方便跨层追踪
    from_role_id: UUID
    to_role_ids: list[UUID] = []
    kind: MessageKind
    content: str
    instruct: dict = {}
    visible_to_role_ids: list[UUID] | None = None  # None = 全可见
    created_at: datetime
    token_used: int = 0
    parent_message_id: UUID | None = None
    artifacts: dict[str, str] = {}  # file:// refs

    @model_validator(mode="after")
    def _skill_must_be_directed(self):
        """结构性约束：SKILL_RESULT 必须指定 to_role_ids。
        业务约束（Skill 不能 broadcast 给所有 role）在 emit() 事务里查 from_role.role_type 后判断。"""
        if self.kind == MessageKind.SKILL_RESULT and not self.to_role_ids:
            raise ValueError("SKILL_RESULT must specify to_role_ids")
        return self

# 校验规则（关键）
- kind 在枚举内
- room_id 必须存在（FK 由 PG 保证）
- from_role_id 必须属于 room_id
- Skill agent 消息必须指定 to_role_ids（不能 broadcast）
- seq 由 PG trigger/sequence 自动生成，调用方不传
- trace_id 透传上游（CLI 推理时从 FreeModel response 拿）
```

完整模型见 `docs/research/2026-08-05-room-data-model.md` §二。

---

## 四、配置项

**DSN 来源**（按环境区分，避免明文泄漏）：

| 环境 | 来源 | 示例 |
|------|------|------|
| 开发 | `~/.aiglade/config.toml` 明文 | `dsn = "postgresql://aiglade:aiglade@localhost:5432/aiglade"` |
| 生产 | 环境变量 `AIGLADE_PG_DSN` 覆盖 | `export AIGLADE_PG_DSN="postgresql://..."` |
| CI | `AIGLADE_PG_DSN`（GitHub Actions secret） | workflow env 注入 |

读取优先级：`AIGLADE_PG_DSN` env > config.toml > 启动报错（缺 DSN）。

```toml
# ~/.aiglade/config.toml 新增
[room]
dsn = "postgresql://aiglade:aiglade@localhost:5432/aiglade"  # 开发用，生产用 env
pool_min_size = 2
pool_max_size = 10

[room.cli]
max_instances = 3              # 同一 Room 最多启动 N 个 CLI
default_workspace_dir = "~/.aiglade/rooms/{room_id}"  # Python str.format 展开

[room.message]
redact_keys = ["api_key", "password", "token"]   # 自动 redact（递归 dict/list）
default_visibility = "all"     # "all" / "explicit"
```

读取：`aiglade.py cmd_room_open` 启动时 load config → init asyncpg pool。

---

## 五、PostgreSQL 部署

```bash
# W1 Day 1：开发机初始化
docker run -d --name aiglade-pg \
  -e POSTGRES_USER=aiglade \
  -e POSTGRES_PASSWORD=aiglade \
  -e POSTGRES_DB=aiglade \
  -p 5432:5432 \
  postgres:16

# 初始化 schema
psql "postgresql://aiglade:aiglade@localhost:5432/aiglade" \
  -f src/agent/room/schema.sql

# W3：生产化
- 用云 RDS（避免 docker 漂移）
- 加 connection string secret 管理
- 启用 pgaudit（RoomMessage 审计）
```

---

## 六、测试策略

### 6.1 单元测试（pytest + pytest-asyncio）

```
tests/test_room_models.py     # Pydantic 校验规则
tests/test_room_db.py         # asyncpg CRUD（用 docker PG 测试）
tests/test_message_bus.py     # emit() 权限校验 + 可见性
tests/test_room_cli.py        # subcommand 参数解析
```

### 6.2 集成测试（demo script）

```
tests/integration/test_echo_skill.py
  1. 启动 aiglade room open --cli=hermes1 --skill=echo
  2. 人发送："echo 你好"
  3. 验证 RoomMessage 时间线 = 5 条
  4. 验证 token_used > 0
  5. 验证 room close 后 room_status = "closed"
```

### 6.3 验收指标

- [ ] 5 张表创建成功（`\dt`）
- [ ] 5 个 subcommand help 输出完整
- [ ] `cmd_room_open` 启动 hermes 进程 ps 可见
- [ ] 一个端到端 demo 跑通（echo skill）
- [ ] 单测覆盖率 ≥ 80%（`pytest --cov`）

---

## 七、错误处理

| 错误 | 处理 |
|------|------|
| PG 连接失败 | aiglade.py 启动时 fail-fast，提示用户检查 PG |
| room_id 不存在 | append_message → raise RoomNotFound → CLI 不创建 |
| Skill agent 尝试广播 | emit() 校验 → raise InvalidVisibility → 落错误 log |
| Token 超 budget | **降级策略**：80% 警告继续 + emit SYSTEM message；100% 强制 stop Room |
| Skill agent 进程崩溃 | watcher 检测 exit → 自动 emit SYSTEM message（kind=system, content="skill X crashed"） |
| CLI 进程崩溃 | subprocess.Popen pid 文件 + 启动时清理孤儿进程 + emit SYSTEM |
| file:// 不存在 | message_bus 校验 artifacts 路径 → 跳过 + 警告 |
| 多 CLI 并发写 | emit() 内部走事务：`async with pool.acquire() as conn: async with conn.transaction():` |

**emit() 事务模板**（关键代码片段）：

```python
async def emit(pool, room_id, from_role, kind, content, ...):
    """所有消息统一入口，事务包裹保证原子性 + seq 自增。"""
    async with pool.acquire() as conn:
        async with conn.transaction():
            # 1. 权限校验（Skill agent 不能 broadcast）
            if from_role.role_type == RoleType.SKILL and not to_role_ids:
                raise InvalidVisibility("Skill agent must specify to_role_ids")

            # 2. token budget 检查（80% 警告 / 100% 熔断）
            room = await conn.fetchrow("SELECT budget_tokens FROM rooms WHERE id=$1", room_id)
            used = await conn.fetchval(
                "SELECT COALESCE(SUM(token_used), 0) FROM room_messages WHERE room_id=$1",
                room_id
            )
            if used + token_used >= room["budget_tokens"]:
                # 不能在事务内 close 后直接 raise：raise 会回滚 close。
                # 这里只抛出内部信号，回滚后另起事务提交关闭动作。
                raise _BudgetBreach(projected, budget)

            # 3. 插入（seq 由 PG BIGSERIAL 自动生成）
            row = await conn.fetchrow(
                """
                INSERT INTO room_messages
                  (room_id, from_role_id, to_role_ids, kind, content, instruct, ...)
                VALUES ($1, $2, $3, $4, $5, $6, ...)
                RETURNING id, seq, created_at
                """,
                room_id, from_role.id, to_role_ids or [], kind.value, content, json.dumps(instruct), ...
            )
            return RoomMessage(id=row["id"], seq=row["seq"], created_at=row["created_at"], ...)
```

> 熔断落库：`_BudgetBreach` 触发主事务回滚后，另起事务执行
> `UPDATE rooms SET status='closed'` + 插入 SYSTEM 消息，再抛 `TokenBudgetExceeded`。

---

## 八、依赖现有 aiglade 代码

| 复用 | 来源 |
|------|------|
| FreeModel provider | `providers/freemodel.py`（已有） |
| PipelineMessage 双通道 | `src/agent/message.py`（已有） |
| PipelineGuard 熔断 | `src/agent/guard.py`（已有） |
| Workspace 沙箱 | `src/workspace/sandbox.py`（已有） |
| aiglade.py CLI 框架 | `aiglade.py`（已有，扩展） |
| 单 HTML 前端 | `src/client/aiglade.html`（已有，扩展） |

**没有冲突**：Room 模块纯新增，不改现有代码（除 aiglade.py 加 subcommand）。

---

## 九、实施步骤（W1 每日任务）

| 日 | 任务 | 验收 |
|---|------|------|
| 1 | docker 起 PG + schema.sql 导入 | `\dt` 出 5 表 |
| 2 | models.py 7 实体 Pydantic + 单测 | pytest 通过 |
| 3 | db.py asyncpg pool + CRUD + 单测 | pytest + 真 PG 通过 |
| 4 | repo.py 高级查询（跨表 + 对账） | pytest |
| 5 | message_bus.py emit() + 权限校验 + 单测 | pytest |
| 6 | aiglade.py cmd_room_open/list/close + read_dsn | 命令 help 输出完整 |
| 7 | cmd_room_watch（tail -f 风格） | 实时打印新 message |
| 8 | cmd_task_assign + Task 状态机 | 手动 assign 跑通 |
| 9 | 一键 demo script：open + emit + close | 跑完 5 条 message 入库 |
| 10 | tests/integration/test_echo_skill.py | 端到端测试通过 |
| 11 | bug 修复 + 文档同步 | CI 通过 |
| 12 | W1 验收报告 + git tag v0.2-room-mvp | tag 推送 |

---

## 十、可观测性 + 风险回顾

### 10.1 可观测性（W1 必须落地）

**结构化日志字段**（每条 emit 都打）：
```python
logger.info("room.emit", extra={
    "room_id": str(room_id),
    "seq": seq,
    "kind": kind.value,
    "from_role": from_role.display_name,
    "token_used": token_used,
    "trace_id": trace_id,
    "latency_ms": (now - start).total_seconds() * 1000,
})
```

**Metrics**（暴露 `/metrics` 端点，W2 接 Prometheus）：
- `room_messages_total{kind, room_id}` — Counter
- `room_token_used_total{room_id}` — Counter
- `room_budget_remaining{room_id}` — Gauge
- `room_emit_latency_ms{room_id}` — Histogram
- `room_active_count` — Gauge

**Trace**：trace_id 贯穿 FreeModel → RoomMessage → UI，方便一条线追踪。

### 10.2 风险回顾（取自 roadmap）

- **H**：多进程内存爆炸 → cli_count ≤ 3 + 监控
- **H**：写入瓶颈 → asyncpg 批量 + W2 Pub/Sub
- **H**：隐私泄露 → redact_keys 自动清洗（递归 dict/list，匹配字段名替换 `***`）
- **M**：信息过载 → 默认折叠 CLI_THINKING
- **M**：协议不统一 → W1 只 sub-CLI，MCP W2
- **M**：跨 session 状态 → W1 DB 加载，W2 mcshared recall
- **M**：Token 计量 → 从 FreeModel response 取真实值
- **M**：CI 环境 PG → `.github/workflows/ci.yml` 加 `services: postgres:16`

---

## 十一、不在 MVP 范围（W2/W3 推）

- 多 CLI agent 之间的 CLI→CLI 协作
- DAG 任务依赖（schema 保留）
- 真实爬虫/OCR 技能 agent（M6 仅 echo）
- Pub/Sub 消息总线
- 多租户权限
- Room 跨 session 搜索
- aiglade.html 加 Room 视图（W1 暂不写 UI，只验证 DB）

**向后兼容保证**：
- `tasks.depends_on UUID[]` 字段 V1 写入 `[]`，V2 引入 DAG 时直接读旧数据当成"无依赖"
- `room_messages.seq` V1 用 BIGSERIAL，V2 不变（外部 cursor 协议稳定）
- `agents.launch JSONB` V1 写入 `{"kind":"cli","cmd":"..."}`，V2 新增 `kind` 值时旧数据不破坏
- 新增字段一律 nullable 或带 default，不改既有 column 类型

---

## 十二、文档地图

```
docs/
├── research/
│   ├── 2026-08-05-ai-workforce-benchmarks.md   ← 竞品
│   ├── 2026-08-05-aiglade-current-state.md     ← 现状
│   ├── 2026-08-05-room-data-model.md           ← 数据模型
│   └── 2026-08-05-room-mvp-roadmap.md          ← 路线图
├── design/
│   └── 2026-08-05-room-mvp-design.md           ← 本文档
└── room/                                        (W1 创建)
    └── README.md                                ← 用户文档（Day 11）
```

下一步：按 §九 Day 1-2 顺序开工。