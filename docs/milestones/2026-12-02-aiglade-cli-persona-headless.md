# Aiglade CLI — headless 拟人测试

**日期**：2026-12-02
**范围**：`aiglade test persona` 从提示扩展改为真正的 Playwright 运行器。

---

## 一、命令

```bash
pipx install 'aiglade-cli[persona]'
playwright install chromium

aiglade test persona --url https://example.com \
  --persona "急躁的中年用户" --goal "完成注册" \
  --max-steps 8 [--headed] [--screenshots dir] [--json]
```

- 默认 headless；`--headed` 调试
- 输出 Markdown 报告；`--json` 输出结构化结果
- 每步可截图到 `--screenshots` 目录

---

## 二、实现

```
aiglade_cli/persona/core.py    提示词、JSON 解析、报告（纯逻辑，可单测）
aiglade_cli/persona/runner.py  Playwright 循环 + chat_openai
src/providers/freemodel.py     新增 chat_openai(messages) 直传
```

- 页面文字与元素作为不可信数据包裹在 `<page>` 中
- 只接受带 `action` 的最后一个 JSON 块；index 必须存在于当前元素表
- 密码/信用卡字段不读取值，报告显示为「已隐藏」
- 模型输出非 JSON 时强制重试一次

---

## 三、验证

```
pytest tests -q
# 140 passed
```

真实模型 + 本地测试页：

```
#1 type 邮箱 "test@example.com"
#2 click 提交
#3 done
报告：3 步，未记录问题
```

---

## 四、边界

- CLI 只做自动探索；录制回放在 Chrome/Edge 扩展里
- 需要 `[persona]` extra 和 Chromium；未安装时给出安装提示
- 与 `aiglade login` / `FREEMODEL_KEY` 共用网关凭据
