# Room — mcshared 上下文 + DAG 增强

**日期**：2026-12-02
**范围**：runner 启动上下文接入 mcshared 召回；任务优先级/重试。

---

## 一、mcshared 上下文

`src/agent/room/context.py`：

- 默认加载最近 20 条 Room 消息（已脱敏）
- 配置 `AIGLADE_MCSHARED_RECALL_URL` 后，额外 `POST {"query", "limit"}`
  召回 mcshared 片段；`MCSHARED_TOKEN` 走 Bearer
- 响应支持 `{"items": ["文本", {"content": "..."}]}` 或直接数组
- 请求失败/超时/未配置时静默回退 DB 上下文，不影响 runner 启动

旧域名 `model.leyijian.com` 已失效，需要提供当前 mcshared 端点。

---

## 二、DAG 增强

### 2.1 schema

`tasks` 新增：

```
priority       INTEGER NOT NULL DEFAULT 0
attempts       INTEGER NOT NULL DEFAULT 0
max_attempts   INTEGER NOT NULL DEFAULT 3
```

旧库通过 `ALTER TABLE IF NOT EXISTS` 自动补列。

### 2.2 领取

`claim_next_task`：

- `ORDER BY priority DESC, created_at`
- 领取时 `attempts = attempts + 1`
- 仍使用 `FOR UPDATE SKIP LOCKED`，依赖全部 completed

### 2.3 失败重试

`retry_or_fail_task`：

- `attempts < max_attempts` → `status='assigned'`，等下一轮领取
- 达到上限 → `failed`，递归取消下游
- runner 的 `_run_task` 失败后走这条路径，并写回「将重试 / 最终失败」

CLI：

```bash
aiglade task assign --room <R> --role <C> --title "写报告" \
  --depends-on <T> --priority 10 --max-attempts 3
```

---

## 三、验证

```
pytest tests -q
# 134 passed
```

- `test_room_context`：假 mcshared 服务，覆盖解析、Bearer、脱敏、非法响应
- `test_task_priority`：高优先级先领取
- `test_task_retry_then_fail`：两次尝试后失败，下游 cancelled

未做：对真实 mcshared 服务的联调（端点不可用）。
