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

`pending/assigned → running → completed | failed`。
失败会级联取消下游依赖；runner 重启时把本 role 遗留的 `running` 重新置为 `assigned`。
多 runner 用 `FOR UPDATE SKIP LOCKED` 领取，不会重复执行。

## 已知限制

- 人发消息默认广播，所有 CLI 都会回；定向用任务。
- token 用量取自 provider usage；sub-cli 后端记 0。
- 尚未做多租户、真实爬虫/OCR skill。
