# Aiglade

AI 的林中空地 — 各种 CLI agent 在这里汇合协作。

## 定位

一个承载**双类 agent 的开放平台**：
- **CLI agent**：hermes / openclaw / codex / opencode / Claude Code
- **工具 agent**：MCP / A2A

## 架构

```
Aiglade
├── aiglade_core/     # 核心代码（rd-cli 进化）
├── agents/           # CLI agent 集成
│   ├── hermes/       # Hermes Agent（upstream submodule）
│   └── hermes_plugins/  # FreeModel provider 覆盖层
├── providers/        # FreeModel provider 系统
├── config/           # 配置文件
├── docs/             # 文档
└── tests/            # 测试
```

## 核心能力

1. **adapter 配置注入**：改 settings/config，agent 模型端点指向 freemodel 网关
2. **记忆持久化**：mcshared 保存任务/上下文/结果
3. **全量可检索**：所有工作有索引可查
4. **编排内核**：PDA-M-R 闭环（感知-决策-行动-记忆-反思）
5. **统一模型**：freemodel 网关，一个 key 通 34+ 平台
6. **开放接入**：adapter 协议，新 agent 写 adapter 即进生态

## 安装（独立 CLI）

```bash
git clone --recurse-submodules https://github.com/yummy342/aiglade.git
# 已经 clone 过：git submodule update --init agents/hermes

pipx install .          # 或 pip install -e .
aiglade project new demo --stack python
aiglade disk scan .
aiglade login           # 保存 alli.website 网关 key
```

命令：`project new`、`disk scan/tidy/restore/purge`、`test persona`、
`serve`（扩展 daemon）、`wiki`（项目 wiki）、`docs`（文档登记册）、`room`。
`wiki` 与 `docs` 打本机 sh_core 平台 daemon（`~/.sh/config.json` 的 SH_HOST/SH_PORT）。

```bash
pipx install 'aiglade-cli[persona]'
playwright install chromium
aiglade test persona --url https://example.com \
  --persona "急躁的中年用户" --goal "完成注册" --max-steps 8
```

```bash
aiglade disk tidy .              # dry-run
aiglade disk tidy . --apply      # 确认后移到 .aiglade_trash，可 restore
aiglade disk purge .aiglade_trash/<ts> --yes   # 永久删除隔离区
aiglade serve                    # 127.0.0.1:17600，打印一次性配对码
```

## 拟人测试扩展

`extension/` 是 Chrome/Edge MV3 扩展：选一个人设，让 AI 像真实用户一样操作页面，
输出步骤、截图和问题报告。支持自动探索和录制回放两种模式。

```bash
aiglade serve        # 本机 daemon，打印配对码
```

Chrome/Edge 加载 `extension/` 解压目录，侧边栏里配对即可。
免费试用 3 次（daemon 配 `AIGLADE_TRIAL_KEY`）；登录后用自己的额度，
额度不足会跳 alli 控制台。详见 [extension/README.md](extension/README.md)。

## Room（多 agent 协作室）

所有消息落 PostgreSQL，支持多 CLI / Skill 进程、任务 DAG、浏览器时间线。

```bash
python aiglade.py room open --name=demo --cli=hermes1 --skill=ocr_card
python aiglade.py room list
python aiglade.py start        # 打开 http://localhost:8765/room
```

使用说明与后端配置见 [docs/room/README.md](docs/room/README.md)，
实现与测试记录见 [W2 里程碑](docs/milestones/2026-12-01-room-w2-cli-launch.md)。

## 快速开始

```bash
# 启动 Aiglade
python -m aiglade_core.client.server --port 8765

# 启动 Hermes（使用 FreeModel）
python aiglade.py install     # 安装 FreeModel provider 覆盖层
python aiglade.py hermes
```

Hermes 需要 Python 3.11–3.13 和它自己的依赖；直接 `cd agents/hermes && python
cli.py` 前也要先跑一次 `python aiglade.py install`。

## 里程碑

- **M1**：本地 App MVP — 检测 + 启动 hermes + 网关注入
- **M2**：adapter 规范 + 接入 openclaw / opencode
- **M3**：工具 agent 注册 + MCP 调用链路打通
- **M4**：编排场景：graph 多 agent 协作 demo

## License

MIT。见 [LICENSE](LICENSE)。

## 相关链接

- FreeModel 网关: https://alli.website/v1
- mcshared: 原 `model.leyijian.com/mcp` 域名已失效，待更新
- 文档: https://aiglade.cn
