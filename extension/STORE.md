# 商店上架材料

Chrome Web Store 与 Edge Add-ons 共用同一份 zip。

## 基本信息

- 名称：Aiglade 拟人测试
- 简短描述：选一个人设，让 AI 像真实用户一样操作网页，输出步骤与问题报告。
- 分类：Developer Tools / Productivity
- 语言：中文（简体）、English
- 版本：0.1.0

## 详细描述

Aiglade 拟人测试把「用户测试」变成可重复的自动化流程：

- 选择目标标签页，填入人设（例如「急躁的中年用户」）和目标（例如「完成注册」）
- 自动探索：AI 读取页面元素，自己决定点击、输入、滚动
- 录制回放：人工操作一遍关键流程，AI 按人设改写输入内容后重放
- 每一步记录动作、截图和问题，结束后可导出 Markdown 报告

模型调用走本机 Aiglade daemon，扩展只保存一次性配对 token，不接触 API key。

## 权限说明

- `sidePanel`：侧边栏界面
- `storage`：保存配对 token 与录制流程
- `scripting` / `activeTab` / `tabs`：在用户选中的标签页读取元素、执行操作
- `host_permissions` `127.0.0.1:17600`：连接本机 daemon
- `host_permissions` `127.0.0.1/*`、`localhost/*`：本地测试页
- `optional_host_permissions`：其他站点按需申请，不默认全站放行

## 隐私

- 页面文字与元素会发送到用户自己配置的模型网关，用于决策
- 不收集分析数据，不上传浏览历史
- 密码/信用卡字段不读取值，报告里显示为「已隐藏」
- token 与流程只存在本机 `chrome.storage.local`

## 上架前检查

- [ ] 512×512 商店图标（另备）
- [ ] 1280×800 截图 3–5 张
- [ ] 隐私政策 URL
- [ ] 权限用途逐条填写
- [ ] zip 根目录有 `manifest.json`
