# aiglade Room MVP + 风险 + 路线 — 2026-08-05

**目的**：在 §1~§3 研究基础上，定 MVP 范围、排风险、出实施路线。

---

## 一、MVP 定义（W1：4 周）

### 1.1 必做（不做不能 demo）

| # | 模块 | 内容 | 验收 |
|---|------|------|------|
| M1 | 数据层 | PostgreSQL 建表（rooms / tasks / agents / room_roles / room_messages）+ Pydantic 模型 + asyncpg 连接池 | `\dt` 出 5 张表 + GIN 索引生效 |
| M2 | CLI 入口 | `aiglade room open/list/watch/close/task assign` 5 个命令 | 命令 help 输出完整，能 open 一个 room |
| M3 | Room 创建 + CLI 拉起 | `room open --cli=hermes1,hermes2` 启动 N 个独立进程（独立 --workspace-dir） | 两个 hermes 进程都在跑，ps 可见 |
| M4 | 共享 message log | Room 内所有人 → CLI 的消息、CLI 思考、CLI→Skill 调度、Skill 回执、CLI→人 全部落 RoomMessage | 一个端到端 demo 跑完，5+ 条 message 入库 |
| M5 | 可见调度 UI | aiglade.html 扩展：Room 视图 = message 时间线（按 kind 分色），可见 tool call | 浏览器打开能看到完整时间线 |
| M6 | 一个 demo skill agent | 内置 `echo` skill（sub-CLI，输入字符串，原样返回） | CLI 调 echo，room log 看到 CLI→Skill→CLI→User 全过程 |

### 1.2 不做（W2/W3 推）

- ❌ 真实爬虫 / OCR / ... 技能 agent（M6 之后才接）
- ❌ 多 hermes 之间的协作（CLI_TO_CLI 留 schema 不做交互）
- ❌ DAG 任务依赖（depends_on 字段保留，逻辑 W2）
- ❌ Pub/Sub（沿用串行直传）
- ❌ 多租户权限
- ❌ 团队协作
- ❌ Room 归档 / 搜索 / 跨 Room 引用

### 1.3 Demo 场景（W1 验收）

```
$ aiglade room open --name=demo --cli=hermes1 --skill=echo

> 你（浏览器）："用 echo 测试一下"
[hermes1:thinking] 调用 echo skill
[hermes1→echo] 你好
[echo→hermes1] 你好
[hermes1→你] echo 已执行，输入=你好，输出=你好

✅ Room log 5 条 message 全可见
✅ 浏览器实时刷新
```

---

## 二、风险清单

### 2.1 高风险（H 优先级）

| 风险 | 影响 | 缓解 |
|------|------|------|
| **CLI agent 多进程内存爆炸** | 启动 5 个 hermes 各占 500MB → 服务器 OOM | W1 限制 cli_count ≤ 3，W2 改共享 model config |
| **Room message 写入瓶颈** | 高频 tool call → PG 写慢 → CLI 卡顿 | W1 限频（每 skill call 才落 message，不每 LLM token 都落）+ asyncpg 批量写入；W2 接 Pub/Sub 异步写 |
| **CLI 思考过程泄露到 log 的隐私问题** | 敏感 prompt 落到 RoomMessage DB | W1 加 redact 配置（用户声明敏感字段）；W2 支持 message 加密 |

### 2.2 中风险（M 优先级）

| 风险 | 影响 | 缓解 |
|------|------|------|
| **可见调度 = 用户看到一切 = 信息过载** | 用户看着烦，UX 差 | W1 默认折叠 CLI_THINKING，提供展开按钮；W2 加按 kind 过滤 |
| **Skill agent 注册协议不统一** | 后期每接一种 skill 都写适配器 | W1 只支持 sub-CLI 一种（MCP W2 引入） |
| **Room 跨 session 状态丢失** | hermes 进程重启后不知道之前的 room log | W1 启动时从 DB 加载 room log 进 hermes context；W2 接入 mcshared recall |
| **Token 计量不准** | 实际消耗 vs DB 记录不一致 | W1 从 FreeModel response 拿真实 token；不要本地估算 |

### 2.3 低风险（L 优先级，可推迟）

- 多用户权限（单租户先）
- Room 归档策略（默认无限保留，加个 limit 是 W3 的事）
- 跨 Room skill 引用（默认全局可见）
- Room 模板 / 复用

---

## 三、实施路线（4 周 W1）

### Day 1-2：M1 数据层

- 建 `src/agent/room/` 包：`models.py` (Pydantic) + `db.py` (asyncpg 连接池) + `schema.sql` (PostgreSQL DDL)
- 写最小单测：CRUD 5 张表

### Day 3-4：M2 CLI 入口 + M3 Room 创建

- `aiglade.py` 加 5 个 subcommand：`room` / `task`
- `cmd_room_open` 实现：写 DB → 启动 N 个 hermes 进程（subprocess.Popen，独立 --workspace-dir）
- 进程管理：pid 文件 + 优雅 shutdown

### Day 5-7：M4 共享 message log

- `src/agent/room/message_bus.py`：所有 CLI/Skill/Human 消息统一落 RoomMessage
- 复用 `PipelineMessage` 双通道结构
- `cmd_room_watch`：tail -f 风格实时打印

### Day 8-9：M5 可见调度 UI

- `src/client/room.html`：消息时间线，按 MessageKind 分色
- 跟现有 `aiglade.html` 共用同一个 server.py
- 加 `RoomSelector` + `MessageTimeline` 两个 component

### Day 10-12：M6 echo skill

- `agents/skills/echo/`：sub-CLI，输入字符串，原样返回
- 验证：CLI→echo→CLI→user 全过程落 RoomMessage

### Day 13-14：W1 验收

- 跑 demo 场景
- 写验收报告：`docs/milestones/2026-08-room-mvp.md`
- git tag v0.2-room-mvp

---

## 四、依赖 / 前置条件

| 依赖 | 来源 | 状态 |
|------|------|------|
| hermes-agent 可独立 --workspace-dir 启动 | `agents/hermes/cli.py` 改造 | 评估中（W1 Day 3 开始） |
| FreeModel provider trace_id 透传 | 已有 | OK |
| PostgreSQL 可用 | 部署 PG 16（docker / 云 RDS）+ aiglade connection string | W1 Day 1 准备 |
| aiglade 单 HTML 前端结构 | `src/client/aiglade.html` | OK（W1 Day 8 复用） |
| mcshared recall 用于 room context 加载 | mcshared API | 评估（W1 暂用 DB，W2 接 mcshared） |

---

## 五、不进 MVP 但需预留接口（W2/W3 衔接）

- `room.task.depends_on` 字段：保留，DAG 调度 W2 实现
- `room_message.parent_message_id`：保留，CLI→Skill 引用链已用
- `agent.max_concurrent` / `cooldown_seconds`：保留字段，限流 W2 实现
- `skill_binding`：P0 不做 schema，但留口子（agent 在 room 内默认全局可见）
- `cli_to_cli_message` 走 MessageKind enum：保留字段，W1 不演示

---

## 六、成功指标（W1 完成时）

- [ ] 5 张表 DB 跑通，`psql` 能查 + GIN 索引生效
- [ ] `aiglade room open --cli=hermes1,hermes2` 启动 2 个独立 hermes 进程
- [ ] 一个 demo 场景：人指挥 → CLI 拆 → CLI 调 echo skill → 回执 → 人看结果
- [ ] 浏览器 aiglade.html 进 Room 视图，能看到完整 5+ 条消息时间线
- [ ] token 计量准（实际消耗 vs DB 记录误差 < 5%）
- [ ] hermes 进程崩溃不影响 Room log 完整性

---

## 七、4 阶段研究总结

```
┌─────────────┬──────────────────────────────┬───────────┐
│ 阶段        │ 产出                         │ commit    │
├─────────────┼──────────────────────────────┼───────────┤
│ 1 调研竞品  │ docs/research/2026-08-05-    │ d7973c8   │
│             │   ai-workforce-benchmarks.md │           │
├─────────────┼──────────────────────────────┼───────────┤
│ 2 现状梳理  │ docs/research/2026-08-05-    │ c523daa   │
│             │   aiglade-current-state.md   │           │
├─────────────┼──────────────────────────────┼───────────┤
│ 3 数据模型  │ docs/research/2026-08-05-    │ 625fec6   │
│             │   room-data-model.md         │           │
├─────────────┼──────────────────────────────┼───────────┤
│ 4 MVP 路线  │ docs/research/2026-08-05-    │ (本文件)  │
│             │   room-mvp-roadmap.md        │           │
└─────────────┴──────────────────────────────┴───────────┘
```

接下来要不要进入 W1 实施？还是先跟团队过一遍这 4 份文档？