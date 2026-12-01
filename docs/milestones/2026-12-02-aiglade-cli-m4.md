# Aiglade CLI — M4 付费闸门

**日期**：2026-12-02
**范围**：免费试用 3 次、登录用户额度、余额不足跳转。

---

## 一、额度规则

```
用户 key（aiglade login / FREEMODEL_KEY）
  └ 直接放行，网关扣用户额度

没有用户 key，但 daemon 配了 AIGLADE_TRIAL_KEY
  └ 前 3 次测试放行，记在 ~/.aiglade/usage.json
  └ 之后 402，引导去 alli 控制台

都没有
  └ 402，提示登录/购买
```

试用部署启动方式：

```bash
export AIGLADE_TRIAL_KEY=<试用 key>
export AIGLADE_TOPUP_URL=https://alli.website/console/
aiglade serve
```

注意：daemon 不再读取 `OPENAI_API_KEY`，避免把别的工具的 OpenAI key
发到网关。用户 key 用 `aiglade login` 或 `FREEMODEL_KEY`。

---

## 二、接口

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/persona/begin` | 检查额度；试用返回 `run_id` |
| POST | `/api/llm/chat` | 用户 key 直接调；试用需 `X-Aiglade-Run` |

返回：

```json
{"ok": true, "mode": "trial", "run_id": "...", "free_remaining": 2}
{"ok": true, "mode": "user"}
{"ok": false, "error": "free quota exhausted", "action": "topup", "url": "..."}
```

网关错误映射：

- `invalid_api_key` → 401 + `action: login`
- insufficient / quota / balance / credit / payment / 402 → 402 + `action: topup`

---

## 三、扩展

- 开始时调 `/api/persona/begin`，试用模式把 `run_id` 带进每次 chat
- 状态栏显示「免费测试剩余 N 次」或「已登录，使用自己的额度」
- 402 显示「去 alli 购买 / 登录」链接
- 401 提示运行 `aiglade login`

---

## 四、测试

```
pytest tests/test_daemon.py tests/test_cli.py tests/test_extension_persona.py -q
# 17 passed
```

覆盖：3 次试用递减、第 4 次 402、无 run_id 拒绝、有 run_id 放行、
用户 key 模式、网关 quota 错误映射。

---

## 五、E2E（用户 key 模式）

扩展 + daemon（用户 key 经 `aiglade login`/`FREEMODEL_KEY` 注入）+ `fm-v1-pro`，
本地测试页：

```
状态：完成
额度：已登录，使用自己的额度
步骤：#1 type 邮箱 → #2 click 提交 → #3 done
```

试用/额度路径由 daemon 单测覆盖（3 次递减、第 4 次 402、run_id 校验）。
