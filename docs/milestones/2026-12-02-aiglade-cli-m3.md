# Aiglade CLI — M3 扩展与拟人测试

**日期**：2026-12-02
**范围**：Chrome/Edge MV3 扩展、侧边栏、自动探索拟人测试、报告。

---

## 一、交付

```
extension/
  manifest.json       MV3，Chrome + Edge 共用
  background.js       侧边栏优先，不支持时弹窗
  sidepanel.html/css  配对、设置、步骤、截图、报告
  sidepanel.js        页面快照、动作执行、模型循环
  persona_core.js     提示词、JSON 解析、报告汇总（Node 可测）
  test_persona_core.js
```

CLI：

```bash
aiglade serve          # 127.0.0.1:17600，一次性配对码
```

---

## 二、测试流程（模式 A：自动探索）

```
选目标标签页 → 授权站点
  └ 读取页面：标题/正文/可操作元素（最多 80 个）
  └ 模型（fm-v1-pro）输出动作 JSON
  └ 执行 click / type / scroll
  └ 截图 + 等待加载
  └ 循环直到 done 或 maxSteps
  └ JSON 解析失败时强制重试一次
```

动作协议：

```json
{"action":"click","index":3,"reason":"...","issue":"..."}
{"action":"type","index":1,"text":"...","reason":"..."}
{"action":"done","reason":"...","issue":"..."}
```

---

## 三、E2E 验证

本地测试页（邮箱输入 + 提交按钮），真实 daemon（`FreeModel-账号key`）+ `fm-v1-pro`：

```
#1 type #0 "user@example.com"   ok
#2 click #1                     ok
#3 done                         ok
报告：人设/目标/步数，未记录问题
```

Chromium 153 通过 Playwright 加载扩展；headless 模式下 service worker 不启动，
脚本自动回退到 headed 模式完成验证。

---

## 四、安全

- 扩展不接触网关 key，只保存 daemon 配对 token
- daemon 只监听 127.0.0.1，配对码一次性
- 站点权限按需申请；本地页预授权便于测试
- CORS 只放行 `chrome-extension://` / `moz-extension://` / 回环

---

## 五、下一步

1. 模式 B：录制回放（人工录关键路径，LLM 按人设改变输入和节奏）
2. M4：未登录 3 次免费、余额不足跳 alli/tokenexchange
3. 商店上架：Chrome Web Store + Edge Add-ons
