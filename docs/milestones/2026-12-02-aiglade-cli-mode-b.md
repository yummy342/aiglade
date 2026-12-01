# Aiglade CLI — 拟人测试模式 B（录制回放）

**日期**：2026-12-02
**范围**：人工录制关键流程，LLM 按人设改写输入并回放。

---

## 一、录制

- 侧边栏模式选「录制回放」→ 开始录制
- 向目标页注入监听器，记录：
  - `click`：元素描述（id/name/tag/type/text/placeholder/cssPath）
  - `type`：输入框最终值（`change` / `blur` 触发）
  - `navigate`：URL 变化（侧边栏轮询发现后补一条）
- 导航后自动重新注入，已录步骤保留在侧边栏
- 停止时合并连续 type（同一元素只留最后一次），存 `chrome.storage.local.flow`

---

## 二、回放

每个录制步骤调用一次模型：

```
人设 + 目标 + 录制步骤 + 当前页面元素 + 已执行历史
  └ 模型输出：
     {"action":"perform","text":"...","reason":"...","issue":"..."}
     {"action":"skip","reason":"...","issue":"..."}
     {"action":"stop","reason":"...","issue":"..."}
```

- `type` 步骤：模型按人设改写输入（例如把正常邮箱改成 `a@b.com`）
- `click` 步骤：一般 perform；元素消失时 skip/stop
- 执行前用录制描述重新定位元素（id → name → cssPath → text+tag）
- 每步后截图、等待加载；最后汇总问题

---

## 三、E2E

本地测试页（邮箱输入 + 提交），真实 daemon + `fm-v1-pro`：

```
录制：2 步
回放：
  #1 type "a@b.com"     （模型改了录制值 recorded@example.com）
  #2 click 提交
状态：完成
报告：2 步，未记录问题
```

---

## 四、限制

- 只录主 frame，Shadow DOM / iframe 内元素不记录
- 录制期间的元素定位以 DOM 描述为准，页面结构大改会定位失败
- 暂不支持拖拽、上传、文件选择
