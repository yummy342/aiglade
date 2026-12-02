# Aiglade Room

多 CLI / Skill 协作室：所有消息落 PostgreSQL，浏览器实时看时间线。

## 前置

- PostgreSQL 16（`AIGLADE_PG_DSN` 或 `~/.aiglade/config.toml [room] dsn`）
- Python 依赖：`pip install -r requirements.txt`（asyncpg / pytest-asyncio）

```toml
# ~/.aiglade/config.toml
[room]
dsn = "postgresql://aiglade@127.0.0.1:5432/aiglade"

[room.cli]
max_instances = 3

# 可选：把内置 agent 切到外部 CLI
[room.cli.agents.hermes]
host = "sub-cli"
cmd = "python"
args = ["{project}/agents/hermes/cli.py", "-q"]
input = "argv"
timeout = 120
```

## 命令

```bash
python aiglade.py room open --name=demo --goal=测试 \
  --cli=hermes1 --cli=hermes2 --skill=echo
python aiglade.py room list
python aiglade.py room watch <ROOM_ID>
python aiglade.py task assign --room <ROOM_ID> --role <CLI_ROLE_ID> \
  --title "调研 X" --depends-on <TASK_ID>
python aiglade.py room close <ROOM_ID>
```

`room open` 会为每个 CLI / Skill 拉起独立进程，工作区在
`~/.aiglade/rooms/{room_id}/{instance}`，pid/日志也在同目录。

## 浏览器

```bash
python aiglade.py start        # 默认 8765
# 打开 http://localhost:8765/room
```

- 左侧：成员 + 任务状态（2s 轮询）
- composer：`消息` 广播给所有 CLI；`任务` 定向给某个 CLI
- 时间线按 kind 着色，按 seq 游标增量拉取
- 顶部搜索框：Enter 按内容搜索，Esc 回到实时；`含已关闭` 列出归档 Room

Room API 需要 `X-Room-Token`。token 只在 `/room` 页面注入
（`<meta name="room-token">`），浏览器自动带上；脚本调用先从页面取：

```bash
TOKEN=$(curl -s http://127.0.0.1:8765/room | grep -o 'name="room-token" content="[^"]*"' | sed 's/.*content="//;s/"$//')
curl -H "X-Room-Token: $TOKEN" http://127.0.0.1:8765/api/rooms
```

## 内置 skill

| skill | 输入 | 输出 |
|-------|------|------|
| `echo` | 文本 | 原样回显 |
| `ocr_card` | 图片路径 / URL / base64 | 腾讯云 OCR 文本行 + 名片字段 |
| `web_fetch` | URL（可多个） | 标题 + 正文；支持 `max_pages` / `max_depth` / `same_domain` / `delay` 批量抓取 |

CLI 在 Room 内通过 `call_skill("ocr_card", "<图片路径>")` 调用。

`ocr_card` 凭据从环境注入，不写代码。用 vault 启动 Room：

```bash
node $VAULT_CLI run \
  "腾讯云OCR-SecretId,腾讯云OCR-SecretKey" \
  "python aiglade.py room open --name=card --cli=hermes1 --skill=ocr_card"
```

vault 注入的变量名是 `_OCR_SECRETID` / `_OCR_SECRETKEY`；也可直接设
`TENCENT_SECRET_ID` / `TENCENT_SECRET_KEY`。vault 环境不继承外部变量，
DSN 要写在 `~/.aiglade/config.toml` 的 `[room] dsn`。

## 后端

| host | 行为 |
|------|------|
| `room-runner`（默认） | 进程内 `AgentRuntime`，可调用 `call_skill` / `message_cli` |
| `sub-cli` | 每条消息拉起外部 CLI，stdout 即回复 |

`input`：`stdin`（默认）/ `argv`（消息作为最后一个参数）/ `json`（追加 `{"input": 消息}`）。

## 事件 broker

写消息/任务时在同一事务内 `pg_notify('room_events', payload)`；runner 与
skill worker 用独立连接 `LISTEN room_events`，事件到达立即消费。
`--interval` 的轮询只作通知丢失时的兜底。不引入 Redis/NATS。

## 任务状态

`pending/assigned → running → completed | failed | cancelled`。

- 领取按 `priority DESC, created_at`，多 runner 用 `FOR UPDATE SKIP LOCKED`
- 失败按 `max_attempts` 重试；耗尽后 `failed`，并级联取消下游依赖
- runner 重启时把本 role 遗留的 `running` 重新置为 `assigned`

```bash
python aiglade.py task assign --room <ROOM_ID> --role <CLI_ROLE_ID> \
  --title "写报告" --depends-on <TASK_A_ID> --priority 10 --max-attempts 3
```

角色的消费游标存在 `room_roles.last_seen_seq`：runner 重启从上次位置继续，
不重复回答；启动时会把最近 20 条消息作为只读上下文注入系统提示。

## 已知限制

- 人发消息默认广播，所有 CLI 都会回；定向用任务。
- token 用量取自 provider usage；sub-cli 后端记 0。
- 尚未做多租户、大规模爬虫调度（`web_fetch` 已有单页/同站 BFS）。

## mcshared 上下文

runner 启动时默认加载最近 20 条 Room 消息。配置召回端点后会额外注入
mcshared 片段；未配置或请求失败时静默回退，不影响启动：

```bash
export AIGLADE_MCSHARED_RECALL_URL=https://<mcshared-host>/recall
export MCSHARED_TOKEN=<token>
```

请求：`POST {"query": "<room name + goal>", "limit": 5}`，
响应支持 `{"items": ["文本", {"content": "..."}]}` 或直接数组。
旧域名 `model.leyijian.com` 已失效，需要提供当前 mcshared 端点。
