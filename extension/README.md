# Aiglade 拟人测试扩展（Chrome / Edge）

MV3，一套源码，两个商店共用。

## 安装（开发版）

1. Chrome 打开 `chrome://extensions`，开启「开发者模式」
2. 「加载已解压的扩展程序」→ 选 `extension/` 目录
3. Edge 打开 `edge://extensions`，同样操作

## 使用

```bash
aiglade serve              # 127.0.0.1:17600，打印配对码
```

1. 打开要测试的网页
2. 点扩展图标打开侧边栏（不支持的版本会退回弹窗）
3. 填 daemon 地址和配对码 → 配对
4. 选目标标签页 → 填人设和目标
5. 选模式：
   - **自动探索**：AI 自己决定每一步
   - **录制回放**：先「开始录制」操作一遍关键流程，再回放；AI 会按人设改写输入内容
6. 看步骤、问题、截图；完成后「导出报告」

## 权限

- `sidePanel` / `storage` / `scripting` / `tabs` / `activeTab`
- `127.0.0.1:17600`：只连本机 daemon
- `127.0.0.1/*`、`localhost/*`：预授权本地测试页
- 其他站点：首次点「授权当前站点」按需申请，不默认全站放行

模型 key 只在本机 daemon，扩展只保存配对 token。

## 额度

- 没有登录 user key 时，daemon 可配 `AIGLADE_TRIAL_KEY` 提供 3 次免费测试
- 试用次数记在 `~/.aiglade/usage.json`
- 登录后 `aiglade login` 保存自己的 key，直接用自己的额度
- 额度不足或 key 失效时，侧边栏显示跳转链接

## 商店打包

```bash
python scripts/pack_extension.py          # 输出 dist/aiglade-extension-0.1.0.zip
```

zip 根目录是 `manifest.json`，已排除 README 和测试脚本。
上架文案与权限说明见 [STORE.md](STORE.md)。

`icons`（16/48/128）和 `minimum_chrome_version` 已就绪。

Edge 侧 `side_panel` 需要较新版本；不支持时 manifest 的 action 点击会走弹窗 fallback。
