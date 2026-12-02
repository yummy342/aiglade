# IMPLEMENTATION.md

> 终审日期: 2026-07-20 | 审查结论: ✅ 通过，可开工 | 网站: https://aiglade.cn
> 四轮审查 + MetaGPT 源码研究 | 竞品: MetaGPT / freephdlabor / LangGraph

## 终审结论

**无架构级遗漏，可以开工。**

| 致命问题 | 解决方案 | 位置 |
|------|------|:--:|
| 死循环/账单爆炸 | PipelineGuard: Token 预算 + MaxTurns + StepLimit | §4.3 |
| 工具裸跑安全风险 | Workspace 目录隔离 + allowed_paths 限制 | §4.2 |
| file:// 无人解析 | PipelineExecutor 框架层拦截替换 | §3.3 |
| W1 工作量爆炸 | Pub/Sub + 断点续传推到 W2 | §9 |
| 大模型有工具不会用 | ToolSchemaRegistry 统一管理 | §3.5 |
| 缺第一个可执行任务 | Task 01 + 验收命令 | §10 |

**开工前提**：代码落地 + 跑通测试 + 监控告警 + 回滚预案就绪。

---

## 1. 项目概述与 v1 总体目标

Phase 1 (v1) 完全聚焦于**"营销获客 (Marketing)"场景 MVP**。

**v1 核心目标：**
1. **自动组队与 SOP 编队**（MetaGPT BY_ORDER 模式）：用户输入需求 → 分层路由 → 加载 Pipeline 模板 → 按角色匹配 Agent → 顺序执行
2. **mcshared 记忆架构**：双通道消息（content + instruct JSON）+ 文件引用交接。v1 先做串行 Pipeline 直传，W2 升级为 Pub/Sub 订阅路由
3. **闭环与人机协同**：跑通营销全链路，仅在外部写操作触发人工审核

---

## 2. 核心技术决策

| 决策点 | 方案 | 来源/验证 |
| :--- | :--- | :--- |
| **编排架构** | Pipeline BY_ORDER（非 DAG） | MetaGPT `RoleReactMode.BY_ORDER` |
| **消息传递 v1** | W1 串行直传，W2 升级 Pub/Sub 订阅 | 先跑通再解耦 |
| **上下文传递** | 双通道：JSON 交接摘要 + 文件引用 | MetaGPT `Message.content + instruct_content` |
| **文件引用解析** | 框架层拦截 file:// 自动替换为内容片段 | Agent(LLM) 无文件系统概念 |
| **意图识别** | 分层路由：Layer1 正则→Layer3 大模型（砍 Layer2） | v1 不过度设计 |
| **人机协同** | 审核仅限外部写操作 | 收敛，非每步打断 |
| **熔断保护** | 全局 Token 预算 + 单步 5 轮工具调用上限 + Pipeline 总步数上限 | 防死循环/账单爆炸 |
| **执行沙箱** | Workspace 目录隔离，每个 run 独立子目录 | 防文件污染和工具互相干扰 |
| **Agent 组队** | 静态 Pipeline 模板 + 动态角色插槽 | MVP 不做全自动组队 |
| **工具注册** | ToolSchemaRegistry — 统一管理 8 个工具的 Schema | Layer3 大模型需要动态获取 Schema |
| **LLM 输出** | Structured Output（Pydantic + JSON Schema 校验 + 重试） | 代码层强约束 |
| **链路追踪** | trace_id 注入日志（砍掉完整 OTel） | v1 轻量 |
| **断点续传** | state + latest_observed_msg 双字段（W2） | MetaGPT 恢复模式 |

---

## 3. 数据契约

### 3.1 双通道消息

```python
class PipelineMessage(BaseModel):
    # 通道1: 自然语言（给人看 + LLM 理解上下文）
    content: str                    # "已搜索到 50 家广东制造业企业"

    # 通道2: 结构化数据（给下游 Agent 程序化消费）
    instruct: HandoffSummary       # JSON Schema 约束

    # 路由
    cause_by: str                  # 哪个 step 创建
    sent_from: str                 # 哪个 Agent 发送
    trace_id: str                  # 全链路追踪
```

### 3.2 交接摘要 JSON Schema

```json
{
  "step_id": "content",
  "agent_id": "content_gen_agent",
  "summary": "已生成广东制造业营销邮件草稿",
  "artifacts": {
    "email_draft": "file://run_001/content/email.md",
    "recipients": "file://run_001/leads/targets.json",
    "key_points": ["数字化转型", "降本增效", "政策支持"]
  },
  "quality": {"self_score": 0.85, "needs_review": false},
  "next_hint": "建议关键词：制造业、数字化、B2B"
}
```

### 3.3 file:// 解析机制

**Agent（LLM）不能直接读文件，由框架层拦截解析：**

```
Agent A 产出 artifacts: {email: "file://run_001/content/email.md"}
  │
  ▼
PipelineExecutor 拦截 PipelineMessage
  ├── 将 file:// 路径解析为 Workspace 绝对路径
  ├── 读取文件内容（前 2000 字符）
  └── 替换 instruct.artifacts 中的 file:// 为 {path, preview, size}
  │
  ▼
Agent B 收到 Message：instruct.artifacts.email = {path: "file://...", preview: "尊敬的...", size: "3.2KB"}
Agent B 如需完整内容 → 调用 read_file(path)
```

**Workspace 结构**：
```
pipeline/
  {run_id}/
    {step_id}/
      artifacts.json    # 结构化产物
      content.md        # 大段文本
    checkpoint.json     # 断点续传状态
```

### 3.4 分层路由

```
用户输入 → Layer 1: 关键词/正则（<10ms，90% 场景）
  ├── 命中 → 加载 Pipeline 模板
  └── 未命中 → Layer 3: 大模型兜底
```

路由表 `config/routes.yaml`：
```yaml
marketing:
  keywords: [找企业, 搜客户, 发邮件, 营销, 获客, SEO, GEO]
  pipeline: marketing
```

### 3.5 工具 Schema 注册中心

```python
class ToolSchemaRegistry:
    """统一管理 8 个工具的 OpenAI Function Schema，Layer3 大模型按需获取"""
    
    def register(self, tool: BaseTool): ...
    def get_schema(self, tool_name: str) -> dict: ...
    def list_for_pipeline(self, pipeline_id: str) -> list[dict]: ...
```

---

## 4. 系统架构

### 4.1 核心模块

| 模块 | 文件 | 策略 | 阶段 |
| :--- | :--- | :--: | :--: |
| Pipeline 执行器 | `aiglade_core/agent/pipeline.py` | **新增** BY_ORDER 调度 + 状态管理 + file://解析 | W1 |
| Message 模型 | `aiglade_core/agent/message.py` | **扩展** PipelineMessage + HandoffSummary | W1 |
| 工具注册中心 | `aiglade_core/tools/schema_registry.py` | **新增** 8 个工具 Schema 统一管理 | W1 |
| 分层路由 | `aiglade_core/agent/router.py` | **新增** Layer1 规则→Layer3 LLM | W1 |
| 熔断器 | `aiglade_core/agent/guard.py` | **新增** Token 预算 + MaxTurns + StepLimit | W1 |
| 工作流定义 | `aiglade_core/client/workflows.py` | **重构** Pipeline 模板格式 | W1 |
| Agent 运行时 | `aiglade_core/agent/runtime.py` | **改造** execute_with_handoff() | W1 |
| 记忆存储 | `aiglade_core/memory/store.py` | **改造** write_handoff()/read_handoff() | W1 |
| Pub/Sub Broker | `aiglade_core/agent/broker.py` | **新增** 订阅注册+消息路由（**W2**） | W2 |
| 通信通道 | `aiglade_core/acp/channel.py` | **重写** Pub/Sub（**W2**） | W2 |
| 断点续传 | `aiglade_core/agent/pipeline.py` | **扩展** checkpoint save/resume（**W2**） | W2 |
| 审核端点 | `aiglade_core/client/server.py` | **扩展** approve/reject/modify/resume | W3 |

### 4.2 执行沙箱

```
pipeline/
  run_20260720_001/          ← 每个 run 独立 Workspace
    leads_search/
      artifacts.json
      companies.json
    content/
      artifacts.json
      email_draft.md
    ...
    checkpoint.json          ← 运行时可恢复
```

- 每个 run 独立目录，工具操作限制在 Workspace 内
- bash/file 操作的 allowed_paths 限制为本 run 目录 + 配置的 allowed_paths

### 4.3 熔断保护

```python
@dataclass
class PipelineGuard:
    max_token_budget: int = 100_000       # 全局 Token 上限
    max_tool_rounds: int = 5              # 单步工具调用上限（已有）
    max_pipeline_steps: int = 10          # Pipeline 总步数上限
    max_retries_per_step: int = 3         # 单步重试上限
    
    def check(self, run: PipelineRun) -> bool:
        """任一超限 → 强制终止 + 通知用户"""
```

---

## 5. 消息流（串行直传 → W2 升级 Pub/Sub）

```
用户 "找广东制造业企业发营销邮件"
  │
  ▼
Router: Layer1 关键词命中 → marketing pipeline
  │
  ▼
PipelineExecutor: 加载模板 → 按角色匹配 Agent → BY_ORDER 执行
  │
  ├─ Step 1: leads_search
  │   Agent: Growth Hacker
  │   search_leads("广东制造业") → 50 家企业
  │   产出 PipelineMessage(cause_by="leads_search", instruct={...})
  │   写 Workspace: run_001/leads_search/companies.json
  │   │
  │   ▼ (W1: 串行直传给下一步; W2: 发布到 Broker)
  │
  ├─ Step 2: content
  │   Agent: Content Creator
  │   收到 Message → 解析 file:// → read_file 读企业数据
  │   生成邮件草稿
  │   产出 PipelineMessage(cause_by="content", instruct={...})
  │   写 Workspace: run_001/content/email_draft.md
  │   │
  │   ▼
  │
  ├─ Step 3: seo
  │   Agent: Baidu SEO Specialist
  │   收到 Message → 读邮件草稿 → optimize_geo 评分
  │   ⚠ 评分 < 0.6 → 质量门禁 → Refine 1 次
  │   产出 PipelineMessage(cause_by="seo", instruct={score: 85, ...})
  │   │
  │   ▼
  │
  ├─ Step 4: distribution
  │   Agent: Email Marketing Strategist
  │   🔴 审核点: send_email 前挂起 → 用户确认 → 批量发送
  │   send_email 返回逐收件人 success/failed
  │   产出 PipelineMessage(cause_by="distribution", instruct={sent:48, failed:2})
  │   │
  │   ▼
  │
  └─ Step 5: analytics
      Agent: Analytics Reporter
      汇总全链路数据 → 生成报告
```

---

## 6. 异常处理

| 场景 | 处理策略 |
| :--- | :--- |
| **search_leads 返回 0 结果** | 工具已返回 "(no results found)" → Agent 设 needs_review=true → Pipeline 终止 |
| **GEO 评分 < 0.6** | Refine 最多 2 次 → 仍低 → needs_review=true 交人工 |
| **批量发送部分失败** | 逐收件人记录 → failed 的单独重试 |
| **LLM Schema 校验失败** | Pydantic 校验 → 重试 3 次（逐次降 Temperature）→ 仍失败 → 挂起 |
| **Agent 超时 300s** | 挂起 Pipeline，支持从当前 step 恢复（W2） |
| **熔断触发** | Token/轮次/步数任一超限 → 强制终止 + 通知用户 |
| **用户审核改主意** | 状态机: Approved/Rejected/Modified → Modified 重置当前 step |

### 人工审核触发条件
- `send_email` 工具调用前（外部写操作）
- Agent 主动设置 `quality.needs_review=true`
- 连续 2 次 Retry 后仍失败

---

## 7. 测试策略

| 层级 | 阶段 | 内容 | 验收标准 |
| :--- | :--- | :--- | :--- |
| **L0: Message 模型** | W1 | PipelineMessage 序列化/反序列化 + file://解析 + Schema 校验 | 100% 通过 |
| **L1: Agent 单元** | W2 | Mock LLM，验证双通道输出 + tools 调用正确 | Schema 校验 100% |
| **L2: Pipeline 集成** | W3 | MockAgent，测试 BY_ORDER 流转 + 熔断 + 边界情况 | 边界全覆盖 |
| **L3: E2E 评估** | W4 | 10-15 个真实场景 + LLM-as-Judge | 通过率 > 85% |

---

## 8. 可观测性

- **trace_id**：PipelineExecutor 生成 UUID，注入所有日志
- **结构化日志**：`{trace_id, run_id, step_id, agent_id, cause_by, token_used}`
- **指标**：意图准确率 > 90%、Pipeline 成功率 > 90%、人工介入率 < 30%

---

## 9. 时间线

| 阶段 | 核心任务 | 交付物 |
| :--- | :--- | :--- |
| **W1: 核心骨架** | PipelineMessage 模型 + PipelineExecutor 串行调度 + file://解析 + ToolSchemaRegistry + 分层路由 + 熔断器 + trace_id | **Task 01 验收**: 2-Agent 串行跑通"生成文件→file://引用→读取解析"闭环 |
| **W2: Agent + Pub/Sub** | 43 Agent 迁移 + L1 测试 + Pub/Sub Broker + 断点续传 | Agent Schema 100% + 消息订阅路由正常 |
| **W3: 闭环联调** | 5 步 SOP 串联 + 人工审核状态机 + 异常处理 + L2 测试 | 全链路跑通 |
| **W4: 验收发布** | 黄金测试集 + LLM-as-Judge + Bug 修复 | **v1 MVP 发布** |

---

## 10. Task 01 — 开工第一个任务（精确描述）

**目标**：定义 Message 数据模型 + 2-Agent 串行闭环，验证 file:// 解析。

**Day 1-2 动作**：
1. 用 Pydantic 定义 `PipelineMessage`、`HandoffSummary`（`aiglade_core/agent/message.py`）
2. 实现 Workspace 管理：`pipeline/{run_id}/{step_id}/` 目录创建与清理
3. 实现 `PipelineExecutor` 最简版：加载硬编码 2-step Pipeline → 顺序执行
4. 实现 file:// 解析：`PipelineExecutor._resolve_files(message)` → 读取内容 → 替换为 `{path, preview}`
5. 写硬编码 Demo：
   - Step 1 Agent：调 `search_leads("广东制造业", limit=5)` → 产出行文本 → 写 Workspace → 返回 PipelineMessage(artifacts={leads: "file://..."})
   - Step 2 Agent：收 Message → framework 自动解析 file:// → Agent 读 preview → 输出摘要

**验收标准**：
- [ ] `PipelineMessage` 序列化/反序列化正确
- [ ] file:// 被框架层自动替换为 `{path, preview, size}`
- [ ] Step 1 → Step 2 串行跑通，trace_id 贯穿
- [ ] `pipeline/{run_id}/` 下有完整的 artifacts 文件

**验收命令**：
```bash
cd "E:\claude carb\rd-cli"
python -c "from aiglade_core.agent.pipeline import demo; demo()"
# 预期输出: trace_id=xxx | Step 1 done | Step 2 done | Summary: 找到5家广东制造业企业
```
