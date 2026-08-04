# rd-cli 统一平台 — 需求报告 v1.0

> 日期: 2026-07-20 | 状态: 设计审查完成，待实施

## 一、项目定位

rd-cli 从 "终端编程助手" 升级为 **研发+营销统一平台**。

核心价值：把 FreeModel (18平台AI)、mcshared (知识图谱记忆)、论文专利库 (663k)、企业数据库 (314万)、邮件发送 (39 SMTP) 整合到一个 Web 界面，通过 263 个专业 Agent 人格驱动。

## 二、现状

| 模块 | 状态 |
|------|:--:|
| Agent Runtime (REPL + 消息循环) | ✅ |
| 5 个工具 (bash/file/search/mermaid) | ✅ |
| FreeModel provider (curl→网关) | ✅ |
| Memory (本地 + mcshared) | ✅ |
| 263 Agency Agents 加载 | ✅ |
| Web 客户端 (基础聊天) | ✅ |
| Leads 企业搜索 | ❌ |
| 邮件发送 | ❌ |
| GEO 内容优化 | ❌ |
| Agent 卡片浏览器 | ❌ |

## 三、需求

### REQ-1: Agent 可执行单元

Agent 不只是 system prompt。需携带元数据：

```markdown
---
tools: [search_leads, send_email, optimize_geo]
model: auto
privacy: redacted
project: leads
---

# B2B 营销专家
你是 B2B 冷邮件营销专家...
```

Agent markdown 文件支持 YAML frontmatter，声明自己的工具集、模型偏好、隐私模式、知识图谱项目。

### REQ-2: 动态工具加载

激活 agent 时只注册它声明的工具。营销 agent 看不到 bash，工程师 agent 看不到 send_email。

### REQ-3: mcshared 项目隔离

Memory 支持按 agent 切换项目：
- `rd-cli` — 研发对话记忆
- `leads` — 营销知识
- `patentman` — 论文检索历史

### REQ-4: search_leads 工具

查询 314 万企业数据库：
```
输入: query, limit, value_tier, province
输出: [{company_name, industry, city, email, phone, score}]
```

需要在 101 服务器新增 API 端点。

### REQ-5: send_email 工具

通过 warmup 系统发邮件：
```
输入: recipients, subject, body
输出: {sent, failed, remaining}
```

复用 pickTransporter 选信誉最好的 SMTP。

### REQ-6: optimize_geo 工具

GEO (Generative Engine Optimization) 评分：
```
输入: content, keywords
输出: {score: 0-100, checklist: [...], suggestions: [...], improved: "..."}
```

检查项：BLUF 结构、统计数据引用、权威来源、结构化格式、实体一致性、CTA 明确。

### REQ-7: Web UI 三面板

| 面板 | 位置 | 功能 |
|------|:--:|------|
| Agent 浏览器 | 左 | 分类标签 + 卡片网格 + 搜索 |
| 工作区 | 中 | 聊天 + 工具结果 |
| 数据面板 | 右 | 搜索历史 + 记忆 + 统计 |

### REQ-8: 场景模式

| 模式 | Agent | 工具 | 数据面板 |
|------|------|------|---------|
| 研发 | 学术/工程类 | search_papers, bash, mermaid | 论文列表 |
| 营销 | 营销/销售类 | search_leads, send_email | 企业+邮件统计 |
| GEO | SEO/内容类 | optimize_geo, read_file | GEO评分 |

### REQ-9: leads API (101服务器)

新增端点供 rd-cli 调用：
```
GET /admin/leads/api/search?q=制造业&value_tier=A&province=广东&pageSize=50&token=warmup2026
→ {code:200, data:{rows:[...], total:1234}}
```

### REQ-10: Agent 元数据迁移

263 个 agent markdown 文件批量添加 frontmatter。按现有 16 个分类自动分配默认工具集和项目。

## 四、数据流

### 营销闭环
```
用户输入 → Agent激活 → recall历史知识 → search_leads筛选企业
→ AI生成邮件(注入GEO原则) → optimize_geo评分 → send_email发送
→ track结果到mcshared
```

### 研发闭环
```
用户输入 → Agent激活 → search_papers检索 → AI总结
→ render_mermaid图表 → track到mcshared
```

## 五、实施计划

| 阶段 | 需求 | 工时 | 产出 |
|------|------|:--:|------|
| P0 | REQ-1/2/3 Agent单元+动态工具+项目隔离 | 2.5h | Agent可携带工具/模型/隐私配置 |
| P0 | REQ-9 leads API + REQ-4 工具 | 2h | 可从rd-cli搜索企业 |
| P1 | REQ-7 Web双面板(agent浏览器+聊天) | 3h | 可点击选agent的Web界面 |
| P1 | REQ-5 send_email工具 | 1.5h | agent可发邮件 |
| P2 | REQ-6 optimize_geo | 1h | agent可做GEO评分 |
| P2 | REQ-8 场景模式 | 1h | 研发/营销/GEO三模式 |
| P3 | REQ-10 263 agent迁移 | 2h | 全部agent带元数据 |

## 六、验收

1. Web打开 → 左侧263个agent卡片 + 分类筛选 → 点击激活 → 聊天带人格
2. 搜"广东制造业" → 企业名片列表 → 生成邮件 → GEO评分 → 发送
3. 搜"管道泄漏检测" → 5篇论文 → AI总结 → 流程图SVG
4. 关闭重开 → mcshared recall → 历史记忆可用
