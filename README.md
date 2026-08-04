# Aiglade

AI 的林中空地 — 各种 CLI agent 在这里汇合协作。

## 定位

一个承载**双类 agent 的开放平台**：
- **CLI agent**：hermes / openclaw / codex / opencode / Claude Code
- **工具 agent**：MCP / A2A

## 架构

```
Aiglade
├── src/              # 核心代码（rd-cli 进化）
├── agents/           # CLI agent 集成
│   └── hermes/       # Hermes Agent（已集成 FreeModel provider）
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

## 快速开始

```bash
# 启动 Aiglade
python -m src.client.server --port 8765

# 启动 Hermes（使用 FreeModel）
cd agents/hermes
export FREEMODEL_API_KEY=sk-xxx
python cli.py
```

## 里程碑

- **M1**：本地 App MVP — 检测 + 启动 hermes + 网关注入
- **M2**：adapter 规范 + 接入 openclaw / opencode
- **M3**：工具 agent 注册 + MCP 调用链路打通
- **M4**：编排场景：graph 多 agent 协作 demo

## 相关链接

- FreeModel: https://model.leyijian.com
- mcshared: https://model.leyijian.com/mcp
- 文档: https://aiglade.cn
