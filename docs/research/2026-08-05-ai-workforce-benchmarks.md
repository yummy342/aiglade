# AI Workforce 平台调研 — Sierra / Relevance AI / Personal AI / Artisan

**调研时间**：2026-08-05
**调研人**：Claude (基于公开 web search 整理)
**目的**：对标 aiglade 会议室工作区设计

---

## 一、四款产品定位

### 1. Sierra Platform (sierra.ai/platform)

> "A purpose-built platform for AI employees. Deploy multiple AI employees
> in shared project workspaces, each with a tailored set of skills, tools,
> and agents."

- **核心实体**：AI employee（员工）+ Project workspace（项目空间）
- **每员工**：独立的 skill + tool + agent 集合
- **协作**：shared workspace 内多 AI 共存
- **匹配度**：★★★★★（一对一对应"老板+AI 员工"模型）

### 2. Relevance AI (relevanceai.com)

> "The AI Workforce Platform — Build, deploy, and manage AI employees that
> execute end-to-end workflows. A secure, enterprise-grade control center
> for AI agents."

- **核心实体**：AI workforce + control center
- **重点**：end-to-end workflow 执行、企业级权限/审计/SSO
- **匹配度**：★★★★（更偏企业 SaaS，更重）

### 3. Personal AI M1 Project (personal.ai/m1-project)

> "AI workforce platform to compose AI employees — specialized agents that
> share context, project workspaces, and tools."

- **核心实体**：composable AI employees
- **重点**：员工可组合、共享上下文
- **匹配度**：★★★★（与 Sierra 形态接近）

### 4. Artisan / Ava (artisan.co/ai-employees/)

- **场景**：销售 / 营销 / 招聘 等垂直领域 AI 员工
- **匹配度**：★★★（场景化预制 skill，不够通用）

---

## 二、产品形态映射表

```
┌────────────────┬──────────────┬───────────────┬─────────────────────┐
│ 产品           │ Workspace    │ AI Employee   │ Skill 注册方式      │
├────────────────┼──────────────┼───────────────┼─────────────────────┤
│ Sierra         │ shared       │ 独立身份/记忆 │ per-employee skill  │
│                │ project WS   │ + skill set   │ set                │
│ Relevance AI   │ control      │ workforce 池  │ 企业级 skill 库     │
│                │ center       │               │ (可自定义)          │
│ Personal AI    │ M1 project   │ composable    │ agent = skill       │
│                │ workspace    │ 组合体        │ composition         │
│ Artisan        │ 场景化模板   │ 销售/营销/招聘│ 预制 + 有限定制    │
│                │              │ 角色          │                     │
└────────────────┴──────────────┴───────────────┴─────────────────────┘
```

---

## 三、4 个行业共识设计模式

调研 4 款平台 + Anthropic/OpenAI/LangChain 框架资料后，4 个模式已成行业共识：

### 模式 1: Supervisor / Overseer Pattern
```
主 agent (PM / supervisor)
  ├→ worker agent 1 (技能 A)
  ├→ worker agent 2 (技能 B)
  └→ worker agent 3 (技能 C)
```
- 主 agent 负责：拆任务、调度、回传
- worker 负责：执行原子任务
- 框架实现：Anthropic Agent SDK / LangGraph / CrewAI / AutoGen

### 模式 2: Skill vs Agent 区分
```
Skill  = 原子能力（tool / prompt 模板 / function call）
Agent  = 自主循环 + 组合 skill + 维护状态
```
- 用户配置 Skill 库
- Agent 实例化时绑定 Skill 集合
- 可观测性：skill 调用 = 一行日志，agent 决策 = 多步推理

### 模式 3: Visible Tool Calls
```
[thinking] user wants to search code
[tool] grep_search("TODO", path="/src") → 12 results
[thinking] now I need to filter by file type
[tool] filter(results, ext=".py") → 5 results
[response] Found 5 Python TODOs: ...
```
- 默认显示 tool call，不允许"hidden auto-approve"
- 用户实时看到 agent 怎么用 skill
- 合规 + 调试 + 信任都受益

### 模式 4: CLI-First 作为审计面
```
$ aiglade room open --project=p1
$ aiglade task assign --room=r1 --task=t1 --cli=hermes1
$ aiglade room watch --room=r1 --follow
[hermes1 → skill:crawler] crawl(url) → 12 results
[hermes1 → user] Found 12 articles, summarized:
  1. ...
  2. ...
```
- 每条调度都是一行可审计文本
- CLI 同时是接口 + 日志面
- 对企业 audit / 用户 debugging 都友好

---

## 四、aiglade 现状映射

| 用户模型 | aiglade 现状 | 缺口 |
|---------|--------------|------|
| CLI agent（PM，多实例） | hermes / codex / claude / deepseek 已注册 | 单实例为主，缺多实例隔离 |
| 技能 agent（重工具） | 无 | 通用 skill agent 注册协议 |
| 项目/会议室 | 无 | Room / Task / Message 数据模型 |
| 共享上下文（log） | 无 | Room-level message log |
| Visible tool calls | FreeModel 已 trace | 需前移到 Room 视图 |
| 人 ↔ CLI 直连 | 已有（CLI agent 直接对话） | OK，无需改 |

**结论**：aiglade 缺的恰好是 Sierra 的"workspace + per-employee skill set"那一层。
CLI agent + FreeModel provider 已就位，加上一层组织结构即可。

---

## 五、aiglade 借鉴清单

1. **Workspace 实体**：Room = aiglade 中的"项目"
2. **AI Employee 卡片**：每个 CLI role 有 name / skill list / memory 三个字段
3. **Skill 注册表**：独立 module，支持 tool / MCP / sub-CLI 三种接入
4. **Visible tool calls 默认开启**：Room 页面实时展示
5. **CLI-first 审计面**：`aiglade room watch` 类命令保留所有调度痕迹
6. **Shared context**：Room message log，所有 CLI role 共享可见

---

## 六、未验证项（待亲自验证）

本调研基于 web search 公开资料整理，以下未亲自验证：
- Sierra / Relevance AI 的具体定价 / 上手流程
- M1 Project / Artisan 的实际 UI 形态
- 4 个平台的"可见性粒度"差异

如需精读，建议路径：
1. 注册 Sierra / Relevance AI 免费试用账号，亲自走一遍 onboarding
2. 抓他们的 product demo 视频（YouTube / 官网）
3. 读 Anthropic Agent SDK 文档（理解 supervisor pattern 落地的代码层细节）

---

## Sources

- [Sierra Platform](https://sierra.ai/platform)
- [Relevance AI Workforce Platform](https://relevanceai.com)
- [Personal AI M1 Project](https://personal.ai/m1-project)
- [Artisan AI Employees](https://artisan.co/ai-employees/)
- [Anthropic - Building Effective Agents](https://www.anthropic.com/engineering/building-effective-agents)
- [LangChain - Multi-Agent Workflows](https://blog.langchain.dev/multi-agent-workflows/)
- [OpenAI - Practical Guide to Building Agents](https://openai.com/index/a-practical-guide-to-building-agents/)