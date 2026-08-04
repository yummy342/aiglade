# aiglade 现状梳理 — 2026-08-05

**目的**：基于 aiglade 当前代码 + 文档，梳理"会议室工作区"模块要插入的位置和缺口。

---

## 一、代码结构（高层）

```
C:/project/aiglade/
├── aiglade.py              CLI 入口（install/start/hermes/web/config）
├── README.md / REQUIREMENTS.md / DESIGN.md / IMPLEMENTATION.md
├── __main__.py             模块入口
├── agents/
│   └── hermes/             hermes-agent 完整代码（CLI agent 实例）
├── providers/              FreeModel provider 系统
├── config/
├── pipeline/
├── docs/
├── tests/
└── src/
    ├── agent/              pipeline / message / router / guard / runtime
    ├── client/             server.py (FastAPI, :8765)
    ├── memory/
    ├── tools/              schema_registry
    ├── acp/                channel (Pub/Sub, W2)
    └── workspace/          沙箱
```

---

## 二、已有能力清单

### 2.1 FreeModel 集成（已有）

- 入口：`aiglade.py` 配置 `freemodel_api_key` + `freemodel_base_url`
- 默认：`https://model.leyijian.com/v1`
- 协议：OpenAI 兼容 + Anthropic 协议（双栈）
- 环境变量注入：`FREEMODEL_API_KEY` / `FREEMODEL_BASE_URL`

### 2.2 CLI agent 实例（已有）

- 已集成：`hermes`（完整代码在 `agents/hermes/`）
- 已注册：`codex / claude / deepseek`
- 启动方式：`aiglade hermes` → 启动 hermes-agent CLI
- 端口：hermes 默认 8080；aiglade web 8765

### 2.3 Pipeline 框架（已有骨架，W1-W2 阶段）

- 数据模型：`PipelineMessage`（content + instruct 双通道）+ `HandoffSummary`
- 调度模式：BY_ORDER（串行，非 DAG）
- 文件引用：`file://` 自动解析 + preview
- 熔断器：`PipelineGuard`（Token 预算 + MaxTurns + StepLimit）
- 沙箱：每个 run 独立 `pipeline/{run_id}/{step_id}/` 目录
- 工具注册：`ToolSchemaRegistry`
- 路由：Layer1 正则 → Layer3 LLM

### 2.4 Web 入口（已有最小版）

- 后端：`src/client/server.py`（FastAPI :8765）
- 前端：`src/client/aiglade.html`（单 HTML + 4 agent 卡 + FreeModel 登录）
- API：本地 `/api/*` 反代到 8765

---

## 三、缺口图（vs 用户需求）

| 用户需求 | aiglade 现状 | 缺口 | 优先级 |
|---------|--------------|------|--------|
| Room（项目空间） | 无 | 数据模型 + UI | P0 |
| Task（拆任务） | 有 PipelineMessage cause_by，弱概念 | 独立 Task 实体 + 状态机 | P0 |
| Role（角色 = agent） | 有 CLI agent 注册，无 role 概念 | Room-level role 分配表 | P0 |
| Message log（共享上下文） | 无 | Room 级 message 表 | P0 |
| 多 CLI agent 同实例（一项目多个 hermes1/2） | 单实例为主 | 多实例隔离机制（process / instance_id） | P1 |
| 技能 agent（重工具） | 无 | SkillAgent 注册协议（MCP / HTTP / sub-CLI） | P1 |
| 可见调度（visible tool calls） | FreeModel 已 trace | 前移到 Room 视图 | P1 |
| 权限分层（人/CLI/技能） | 无 | 三层可见性 + 不可越级 | P2 |
| Pub/Sub 消息总线 | W2 阶段，已有 broker 雏形 | 升级到 Room 级别 | P2 |
| 断点续传 | W2 阶段，已有 state + latest_observed_msg | Room-level checkpoint | P2 |

---

## 四、跟会议室工作区的衔接点

### 4.1 最小插入点（P0 即可起步）

```
src/agent/                       ← Pipeline 已有
  ├── room.py                    ← 新增 Room 数据模型
  ├── task.py                    ← 新增 Task 实体
  ├── role.py                    ← 新增 Room-Role 分配
  └── message.py                 ← 已有 PipelineMessage，扩展 RoomMessage

src/client/server.py             ← 已有 FastAPI
  └── 新增 /api/rooms/*          ← Room CRUD + Task/Role/Message 操作
```

### 4.2 CLI 入口（aiglade.py 扩展）

```
aiglade room open --project=p1     # 创建 Room
aiglade room list                  # 列出 Room
aiglade room watch --room=r1       # 实时看调度日志（visible tool calls）
aiglade task assign --room=r1 --cli=hermes1   # CLI agent 接任务
aiglade skill register --name=crawler --type=http --endpoint=...
```

### 4.3 复用已有

- **FreeModel provider**：完全复用，Skill agent 也可以走 FreeModel
- **PipelineMessage**：可作为 RoomMessage 的内容载体（双通道结构已经成熟）
- **PipelineGuard**：Room-level 任务也用同一套熔断
- **Workspace 沙箱**：Room 内任务的 run 继续走 `pipeline/{run_id}/` 隔离

---

## 五、关键设计选择（影响 P0）

### 5.1 CLI agent 多实例隔离粒度

**A. 同进程多实例**（共享 hermes 进程，按 instance_id 路由）
- ✅ 启动快、共享 model config
- ❌ 隔离性弱、memory 共享难
- 适配：轻量任务，多 hermes 协作

**B. 独立进程**（每个 hermes1/hermes2 独立 hermes-agent 进程）
- ✅ 隔离强、独立 memory、可见 tool calls 各算各的
- ❌ 启动慢、资源占用高
- 适配：每个 hermes1 = 一个项目角色

**倾向 B**（独立进程），符合用户"重工具 + 多 PM 协作"模型。

### 5.2 技能 agent 注册协议

**A. HTTP REST**：通用，但每个技能 agent 自己写服务
**B. MCP**：标准化，跟 aiglade 现有 mcp/ 目录吻合
**C. sub-CLI**：最简，技能 agent 是 Python/Node CLI

**倾向 B（MCP）为主，C（sub-CLI）为辅**：MCP 标准化 + 内部技能用 sub-CLI 轻量起步。

### 5.3 Room 持久化

**A. SQLite**：单文件、零运维
**B. PostgreSQL**：并发写、JSONB、全文搜索、行级锁

**选 B（PostgreSQL）**：Room 高频写 + 多 agent 并发 + JSONB 检索 + 未来全文搜索，SQLite 不够用，直接上 PG 16。

---

## 六、未覆盖项（待阶段 3/4 决策）

1. Room 内 Task 的依赖关系：串行 / DAG / 自由？
2. Skill agent 失败重试策略：跟 CLI 一样 retry 3 次？
3. 跨 Room 引用：skill 注册是全局还是 Room 内？
4. Room 关闭后保留多久？归档策略？
5. 用户权限：单租户 / 多租户？

---

## 七、输出物

阶段 2 完成 = 本文。
阶段 3 = 在本文 §四 §五 基础上起草完整 schema。
阶段 4 = MVP 范围从 §三 缺口表中 P0 选起。