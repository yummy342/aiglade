# Room W2 — CLI/Skill 调度 + 事件 broker + 本机测试记录（2026-12-01 ~ 12-02）

**日期**：2026-12-01
**范围**：W1 遗留的两项 —— `room open` 真正拉起进程、agents 自动注册到 PG。

---

## 一、改了什么

```
src/agent/room/launcher.py   新增：workspace 隔离 / 进程启动 / pid 管理 / 回收
src/agent/room/runner.py     新增：消费 Room 消息 / Task，经 backend 回写
src/agent/room/skill_worker.py 新增：消费 CLI_TO_SKILL，执行 skill 回 SKILL_RESULT
src/agent/room/skill_tool.py 新增：call_skill 工具（CLI→Skill 往返）
src/agent/room/cli_tool.py   新增：message_cli 工具（CLI→CLI）
src/agent/room/backends.py   新增：Runtime / SubCli 两种执行器 + 工厂
src/agent/room/broker.py     新增：PG LISTEN/NOTIFY 事件 broker
agents/skills/ocr_card/      新增：腾讯云 OCR 名片/文字识别 skill
agents/skills/web_fetch/     新增：网页抓取 + 正文提取 skill
aiglade.py                   Windows 控制台 stdout/stderr 统一 UTF-8
src/agent/room/db.py         agents CRUD + Task 领取/收尾
src/agent/room/cli.py        room open 拉起进程；room close 先停进程
src/agent/room/message_bus.py 修复预算熔断回滚（close 随异常一起回滚）
src/client/server.py         Room tasks API + Room 常驻 event loop（池复用修复）
src/client/room.html         composer 消息/任务切换 + 任务状态栏
src/client/aiglade.html      独立 UI 改动（主题 / Agent 安装面板 / 更新检查），不含 Room 逻辑
pytest.ini                   asyncio_mode=auto（集成测试可直接跑）
tests/                       55 个纯单测 + 3 个 PG 集成测试
```

---

## 二、运行链路

```
aiglade room open --name=demo --cli=hermes1 --cli=hermes2 --skill=echo
  │
  ├─ 校验实例名 / 数量（max_instances 默认 3）
  ├─ create_room
  ├─ register_agent("hermes") / register_agent("echo")   ← agents 表
  ├─ room_roles: human / hermes1 / hermes2 / echo
  └─ launch_room_cli() × 2
        └─ Popen(runner.py, cwd=~/.aiglade/rooms/{room_id}/{instance},
                 detached, stdin=DEVNULL, stdout=.../{instance}.log)

runner 循环
  ├─ A. 消息：按 seq 游标拉 room_messages
  │     ├─ 过滤：不是自己的 / 非 user→cli / 未点名 → 跳过
  │     ├─ emit CLI_THINKING
  │     ├─ backend.respond(content)（线程里跑，避免阻塞事件循环）
  │     └─ emit CLI_TO_USER（回给 human role）
  └─ B. 任务：claim_next_task()（依赖就绪 + SKIP LOCKED）
        ├─ 领取成功 → status=running
        ├─ emit CLI_THINKING → backend.respond(title+desc)
        └─ emit CLI_TO_USER → complete_task / fail_task

aiglade room close <room_id>
  ├─ 按 *.pid.json 终止进程（Windows taskkill /T /F；POSIX SIGTERM→SIGKILL）
  └─ rooms.status = closed
```

工作区：每个实例一个目录，默认 `~/.aiglade/rooms/{room_id}/{instance}`，
可在 `~/.aiglade/config.toml` 覆盖：

```toml
[room.cli]
max_instances = 3
default_workspace_dir = "~/.aiglade/rooms/{room_id}/{instance}"
```

---

## 三、后端可切换

runner 按 `agents.launch.host` 选择执行器：

| host | 行为 |
|------|------|
| `room-runner`（默认） | 进程内 `AgentRuntime` |
| `sub-cli` | 每条消息拉起外部 CLI，stdout 作为回复 |

切换不需要改代码，在 `~/.aiglade/config.toml` 覆盖内置 agent 的 launch：

```toml
[room.cli.agents.hermes]
host = "sub-cli"
cmd = "python"
args = ["{project}/agents/hermes/cli.py", "-q"]
input = "argv"      # argv=消息作为最后一个参数；stdin=写入子进程标准输入
timeout = 120
```

`{project}` 展开为仓库根目录，`{workspace}` 展开为当前实例工作区。子进程 cwd 即工作区。
`room open` 时把覆盖后的 launch 写进 `agents` 表，runner 读取后生效。
`input` 默认 `stdin`；非 0 退出码会转成 `RuntimeError` 写回 Room。

---

## 四、边界（必须知道）

| 项 | 现状 |
|----|------|
| 默认后端 | 拉起的是 `room/runner.py`，内部用 aiglade 的 `AgentRuntime`。hermes 仓库的 cli.py 依赖 `fire`，当前环境未装；如需真 hermes，用上面的 `sub-cli` 配置 |
| 多 CLI 广播 | 人发消息默认广播给所有 CLI，每个 runner 都会回；需要定向就把工作写成 Task（`task assign --role`） |
| 重启 | runner 启动时把游标置为当前最大 seq，不重放历史，避免重复回答 |
| token 计量 | `runtime.process()` 不返回用量，`token_used` 暂记 0 |

---

## 五、任务分派（DAG）

`task assign` 写 Task 后，对应 runner 会领取并执行：

```bash
python aiglade.py task assign --room <ROOM_ID> --role <CLI_ROLE_ID> \
  --title "调研 X" --description "只输出结论"
# 依赖前置任务
python aiglade.py task assign --room <ROOM_ID> --role <CLI_ROLE_ID> \
  --title "写报告" --depends-on <TASK_A_ID>
```

领取规则（`db.claim_next_task`）：

```
assigned_role_id = 本 role
status ∈ (pending, assigned)
depends_on 全部 completed
ORDER BY created_at
FOR UPDATE SKIP LOCKED
```

时序：`assigned → running → completed/failed`。
`running` 由领取时原子写入，多 runner 并发不会抢同一条；
执行失败写回 `failed`，异常文本落 CLI_TO_USER。
这条路径是单角色串行消费；跨角色并行由多个 runner 自然形成。

UI：Room 页 composer 顶部切 `消息 / 任务`，任务模式下选目标 CLI，
`POST /api/rooms/{id}/tasks`；左侧栏每 2s 轮询 `/api/rooms/{id}/tasks` 显示状态。

---

## 六、代码审查修复（2026-12-01）

| 问题 | 修复 |
|------|------|
| runner 用 DESC+LIMIT，积压 >100 丢消息 | 新增 `list_messages(ascending=True)`，runner 按 seq 升序消费 |
| emit 异常杀死 runner，任务卡 running | 消息/任务体异常兜底；`_run_task` 失败必落 `fail_task` |
| echo 的后端与 `echo_skill.py` 接口不符 | 新增 `input="json"` 模式；agent 类型不匹配时 `room open` 直接拒绝 |
| pid 文件盲信，可能误杀复用 PID | 校验 room_id + 命令行含 `runner.py`；删除用真实 glob 路径 |
| API key 进 URL query | 改 `Authorization` 头 / POST JSON（需 helper 支持） |
| Room API 跨源可调 | CORS 只回环来源；POST 校验 Origin |
| `latest.yml` 缺版本号时 TypeError | split 前判空 |
| aiglade.html 死分支 | 删除不可达 isSplit 分支 / `buildInstallPanel` |
| role 插入三处重复 | `db.add_role` 统一 |

新增集成测试：`test_list_messages_ascending`、`test_claim_dependency_gating`。

---

## 七、后续补齐（2026-12-01）

| 项 | 实现 |
|----|------|
| Skill 调度 | `skill_worker.py` 进程 + `call_skill` 工具，CLI→Skill→CLI 往返 |
| CLI 互发 | `message_cli` 工具；runner 同时处理 `CLI_TO_CLI` |
| 任务崩溃恢复 | runner 启动时把本 role 的 `running` 重置为 `assigned` |
| 启动窗口 | 游标从 0 起，按 `role.joined_at` 过滤加入前历史 |
| 依赖失败级联 | `fail_task` 递归取消下游任务 |
| token 计量 | `AgentRuntime` 累计 provider usage，runner/skill worker 写入消息 |
| 隐私 redact | `instruct` 按 `[room.message] redact_keys` 递归替换 |
| 文档/测试 | `docs/room/README.md`、`tests/conftest.py`、runtime usage 单测 |
| 事件 broker | PG `LISTEN/NOTIFY`：写入事务内 `pg_notify`，worker 独立连接订阅，轮询兜底 |
| 名片 OCR skill | `ocr_card`：腾讯云 TC3 签名 + curl，凭据走 vault/env |
| 网页抓取 skill | `web_fetch`：curl 抓取 + 去标签正文，支持中文编码回退 |
| 批量抓取 | 同站 BFS，`max_pages` ≤20、`max_depth` ≤2、可调请求间隔 |
| Room API 鉴权 | `/room` 注入 token，`/api/rooms*` 要求 `X-Room-Token`，叠加回环 Origin |
| 搜索/归档 | `/messages?q=` 内容搜索；`/api/rooms?status=all` 含已关闭 |
| 重启上下文 | `room_roles.last_seen_seq` 持久化游标；启动加载最近 20 条作为上下文 |
| Server API 测试 | 子进程起真实服务，覆盖 token 403/200、搜索、任务创建 |
| 网关迁移 | `model.leyijian.com` 已 NXDOMAIN；provider 改 OpenAI 兼容 `alli.website/v1` |
| helper 契约 | 当前桌面版走 Electron IPC，17600 HTTP helper 已移除 |

未做：分布式/队列化爬虫调度（当前是进程内 BFS）。

---

## 八、实测记录（2026-12-01）

环境：本机 conda-forge PostgreSQL 16.16（`~/.aiglade/pgenv`，库 `aiglade`，trust 认证）。

```bash
export AIGLADE_PG_DSN=postgresql://aiglade@127.0.0.1:5432/aiglade
pytest tests -q
# 103 passed（含 14 个 PG 集成）
pytest tests/integration/test_room_e2e.py -v
# 14 passed
python scripts/demo_room.py
# Demo OK，5 条 message 入库
```

`room open --cli=hermes1 --skill=echo`（hermes 覆盖为 sub-cli 本地回显）：

| 场景 | 结果 |
|------|------|
| 进程拉起 | pid 63524，日志 `runner ready` |
| 广播消息 | `user→cli` → `cli:thinking` → `cli→user` `SUB::hello room` |
| 任务分派 | 创建 → `running` → `completed`，result_message_id 非空 |
| 依赖门控 | 依赖不存在 UUID 的任务保持 `assigned`，同 role 的其他任务照常完成 |
| `room close` | `Stopped 1 CLI process(es)`，进程消失，status=closed |
| API 连续请求 | `/api/rooms/{id}` 多次调用正常 |
| 跨源防护 | `Origin: http://evil.example` POST → 403；回环 Origin → 200 且回显 ACAO；无 Origin → 200 |
| 积压 120 条 | 一次性插入 120 条 `user→cli`，回复 120/120 条且 `burst-0` 到 `burst-119` 全部存在 |
| Skill 进程 | `--skill=echo` 拉起 worker，CLI_TO_SKILL 请求收到 `{"output": "echo: hi"}` |
| broker 唤醒 | 消息→回复 0.214s，skill→结果 0.199s（原轮询 ≥1s） |
| 名片 OCR | vault 注入真实密钥，Room 内调用 0.93s 返回姓名/公司/电话/邮箱 |
| 网页抓取 | Room 内抓 example.com 2.49s，返回标题与正文 |
| 批量抓取 | iana.org 两页 BFS（max_pages=2, depth=1）返回 2 页标题 |
| API token | 无 token 403；有效 token 200；token + 非回环 Origin 403 |
| 搜索/归档 | `q=alpha unique` 命中 1 条；`status=all` 125 个 Room，active 2 个 |
| 重启游标 | 处理完消息后杀 runner，同 role 重启：msg1 回复仍 1 条，新消息正常回复 |
| 真模型链路 | `fm-v1-pro` → `call_skill(web_fetch)` → 返回 “Example Domain” |
| 关闭回收 | `room close` 同时停止 CLI + skill 两个进程 |
| 页面 | `/room` 200（9385B），`/` 200（30968B） |

### 实测发现并修复的两个 bug

1. `message_bus.emit` 预算熔断：原实现先 `UPDATE rooms closed` 再抛异常，
   异常回滚把关闭动作一起撤销，Room 永远关不上。改为回滚后独立事务提交关闭。
2. `server.py` Room API：asyncpg 连接池绑定第一个 `asyncio.run` 的 event loop，
   后续请求新 loop 复用旧池 → `another operation is in progress`。
   改为常驻 room event loop（后台线程 + `run_coroutine_threadsafe`）。

其余修正：集成测试 `seq` 断言改为连续递增（BIGSERIAL 是全局序列）、
demo/集成测试补 `register_agent`（room_roles FK）、测试隔离用户 config。

测试后已停 PG、删临时 `~/.aiglade/config.toml`；`~/.aiglade/pgenv` 与 `pgdata` 保留。

---

## 九、本机复现

环境：无 Docker；conda-forge PostgreSQL 16.16 在 `~/.aiglade/pgenv`，
数据目录 `~/.aiglade/pgdata`，库 `aiglade`，trust 认证。

```bash
# 1) 起库
PGBIN=C:/Users/yummy/.aiglade/pgenv/Library/bin
"$PGBIN/pg_ctl.exe" -D C:/Users/yummy/.aiglade/pgdata \
  -o "-p 5432 -h 127.0.0.1" -l C:/Users/yummy/.aiglade/pgdata/server.log -w start

# 2) 跑测试（pytest.ini 已设 asyncio_mode=auto）
export AIGLADE_PG_DSN=postgresql://aiglade@127.0.0.1:5432/aiglade
pytest tests -q                       # 100 passed

# 3) 进程级 demo
python scripts/demo_room.py

# 4) 浏览器
python -m src.client.server --port 8765
# http://127.0.0.1:8765/room

# 5) OCR skill（密钥从 vault 注入，DSN 写在 ~/.aiglade/config.toml）
node C:/project/srv-vault/srv-vault-bundle/vault-cli.js run \
  "腾讯云OCR-SecretId,腾讯云OCR-SecretKey" \
  "python aiglade.py room open --name=card --cli=hermes1 --skill=ocr_card"

# 6) 收尾
"$PGBIN/pg_ctl.exe" -D C:/Users/yummy/.aiglade/pgdata stop -m fast
rm -f ~/.aiglade/config.toml
```

已知限制：

- `model.leyijian.com` 已 NXDOMAIN；provider 已迁到 `https://alli.website/v1`
  （OpenAI 兼容）。有效 key 用 vault 的 `FreeModel-账号key`（注入为 `OPENAI_API_KEY`）。
- 工具调用依赖模型输出 ```json {"tool": ...}``` 块；`fm-v1-pro` 有时只叙述计划，
  需要提示词明确要求输出 JSON 块。
- 当前桌面 App 的 HTTP helper（17600）已移除，只用 Electron IPC；
  网页版 `/api/connect-free-model` 是历史 fallback。
- Room 的 CLI/Skill 链路用 `sub-cli` 后端验证。
- 单页抓取 `web_fetch` 已可用；批量爬虫调度未做。
