# Aiglade CLI — M1/M2

**日期**：2026-12-02
**范围**：独立 CLI 包、项目新建、磁盘扫描/清理、扩展用本机 daemon。

---

## 一、M1（已完成）

```
pyproject.toml        console script: aiglade
aiglade_cli/
  cli.py              project / disk / test / login / serve / room
  auth.py             keyring 优先，回退 0600 文件
  project/            python / next 脚手架
  disk/scan.py        只读扫描：体积、类型、大文件、重复
```

命令：

```bash
pipx install .            # 或 pip install -e .
aiglade project new demo --stack python
aiglade disk scan .
aiglade login             # 保存 alli.website 网关 key
aiglade whoami / logout
```

`room` / `task` / 旧命令转发到原 `aiglade.py`。

---

## 二、M2（已完成）

### 2.1 disk tidy

- 候选：`*.tmp/*.temp/*.bak/*.old/*~/*.swp`、`__pycache__`、`.pytest_cache`、`.mypy_cache`、`.ruff_cache`、`.cache`
- 默认 dry-run；`--apply` 才移动；`--yes` 跳过确认
- 不直接删除：移动到 `<root>/.aiglade_trash/<timestamp>/`，写 manifest
- `aiglade disk restore <manifest>` 按原路径恢复
- 跳过 `.git`、`.aiglade_trash`、符号链接

### 2.2 daemon

```bash
aiglade serve                  # 127.0.0.1:17600
# daemon: http://127.0.0.1:17600
# 配对码: 123456
```

接口：

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/health` | 健康检查 |
| POST | `/api/pair` | 一次性配对码换 token |
| POST | `/api/llm/chat` | 代理到网关 `/v1/chat/completions` |

安全：

- 只监听 127.0.0.1
- 配对码一次性；token 只存内存
- 网关 key 只在 daemon 进程，不进入扩展
- CORS 只放行 `chrome-extension://`、`moz-extension://`、回环 Origin

---

## 三、验证

```bash
pytest tests -q        # 117 passed
```

手工：

```bash
aiglade project new demo --stack python
aiglade disk scan .
aiglade disk tidy .              # dry-run
aiglade disk tidy . --apply      # 交互确认
aiglade disk restore .aiglade_trash/<ts>/manifest.json
aiglade serve                    # 配对 + 扩展联调
```

---

## 四、下一步（M3）

1. `extension/` MV3：Chrome + Edge 共用
2. 侧边栏：配对、人设、开始测试、步骤/截图报告
3. 拟人测试引擎：自动探索（A），后续加录制回放（B）
4. 付费闸门：未登录 3 次免费，余额不足提示去 alli/tokenexchange
