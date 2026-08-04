"""Agency Agents 加载器 — 从 ~/.claude/agents/ 加载 agent 并注入 system prompt"""

import os
import re
from pathlib import Path
from dataclasses import dataclass, field

# 工具别名映射: Agent frontmatter 声明的名称 → registry 中的实际名称
TOOL_ALIASES = {
    "read":          "read_file",
    "write":         "write_file",
    "edit":          "write_file",
    "websearch":     "search_papers",
    "web_search":    "search_papers",
    "web-search":    "search_papers",
    "search":        "search_papers",
    "bash":          "bash",
    "mermaid":       "render_mermaid",
    "render":        "render_mermaid",
    "webfetch":      "web_fetch",
    "web_fetch":     "web_fetch",
    "send_email":    "send_email",
    "send-email":    "send_email",
    "search_leads":  "search_leads",
    "search-leads":  "search_leads",
    "optimize_geo":  "optimize_geo",
    "optimize-geo":  "optimize_geo",
    "leads":         "search_leads",
    "email":         "send_email",
}

# YAML frontmatter 正则: 匹配 ---...--- 块
_FM_RE = re.compile(r'^---\s*\n(.*?)\n---\s*\n?', re.DOTALL)

# 已知列表字段: 逗号分隔时自动拆分为 list，其他字段保持字符串
_LIST_KEYS = {"tools"}


def _parse_yaml_kv(text: str) -> dict:
    """解析简单 YAML key: value 行（非嵌套，非多行字符串）"""
    result = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        m = re.match(r'^([A-Za-z_][A-Za-z0-9_-]*)\s*:\s*(.*)', line)
        if not m:
            continue
        key = m.group(1)
        raw_val = m.group(2).strip()
        if not raw_val:
            continue
        # 去掉引号
        if (raw_val.startswith('"') and raw_val.endswith('"')) or \
           (raw_val.startswith("'") and raw_val.endswith("'")):
            raw_val = raw_val[1:-1]
        # 已知列表字段: 逗号分隔 → 列表
        if key in _LIST_KEYS and ',' in raw_val and not raw_val.startswith('['):
            raw_val = [v.strip() for v in raw_val.split(',') if v.strip()]
        result[key] = raw_val
    return result


def _parse_frontmatter(content: str) -> tuple[dict, str]:
    """提取 YAML frontmatter。返回 (frontmatter_dict, body_content)"""
    m = _FM_RE.match(content)
    if not m:
        return {}, content
    fm_text = m.group(1)
    body = content[m.end():]
    return _parse_yaml_kv(fm_text), body


@dataclass
class AgentDef:
    name: str
    path: str
    category: str
    content: str
    description: str = ""
    description_zh: str = ""  # 中文描述
    # P0-1: YAML frontmatter 字段
    tools: list[str] = field(default_factory=list)
    model: str = ""
    privacy: str = ""
    project: str = ""
    color: str = ""
    emoji: str = ""
    vibe: str = ""


class AgentLoader:
    """管理 Agency Agents 的加载/切换/列表"""

    def __init__(self, agents_dir: str | None = None):
        if agents_dir:
            self._dir = Path(agents_dir)
        else:
            self._dir = Path.home() / ".claude" / "agents"
        self._agents: dict[str, AgentDef] = {}
        self._active: AgentDef | None = None
        self._reload()

    def _reload(self):
        self._agents.clear()
        if not self._dir.exists():
            return
        for f in sorted(self._dir.glob("*.md")):
            try:
                raw = f.read_text(encoding="utf-8")
                name = f.stem
                fm, body = _parse_frontmatter(raw)
                # description: 优先 frontmatter，其次 body 首行，最后 fallback
                desc = fm.get("description", "") or self._extract_desc(body)
                cat = fm.get("category", "") or self._guess_category(name)
                # tools: 确保是 list
                tools = fm.get("tools", [])
                if isinstance(tools, str):
                    tools = [t.strip() for t in tools.split(",") if t.strip()]
                self._agents[name] = AgentDef(
                    name=fm.get("name", name),
                    path=str(f),
                    category=str(cat),
                    content=body,  # body only（不含 YAML frontmatter）
                    description=str(desc),
                    description_zh=str(fm.get("description_zh", "")),
                    tools=tools if isinstance(tools, list) else [],
                    model=str(fm.get("model", "")),
                    privacy=str(fm.get("privacy", "")),
                    project=str(fm.get("project", "")),
                    color=str(fm.get("color", "")),
                    emoji=str(fm.get("emoji", "")),
                    vibe=str(fm.get("vibe", "")),
                )
            except Exception as e:
                # 单文件解析失败不阻塞其他 agent 加载，仅在 stderr 输出警告
                import sys as _sys
                print(f"[AgentLoader] skip {f.name}: {e}", file=_sys.stderr)

    def _extract_desc(self, content: str) -> str:
        for line in content.split("\n"):
            line = line.strip()
            if line.startswith("> ") or line.startswith("# "):
                return line.lstrip("># ").strip()[:80]
        return content[:80].replace("\n", " ")

    def _guess_category(self, name: str) -> str:
        cats = ["academic", "design", "engineering", "finance", "game",
                "healthcare", "legal", "marketing", "product", "project",
                "sales", "security", "strategy", "testing"]
        for c in cats:
            if name.startswith(c) or c in name:
                return c
        return "general"

    @property
    def count(self) -> int:
        return len(self._agents)

    def list_agents(self, category: str = "") -> list[AgentDef]:
        agents = list(self._agents.values())
        if category:
            agents = [a for a in agents if a.category == category]
        return sorted(agents, key=lambda a: a.name)

    def list_categories(self) -> list[str]:
        cats = set(a.category for a in self._agents.values())
        counts = {c: len([a for a in self._agents.values() if a.category == c]) for c in cats}
        return sorted(cats, key=lambda c: -counts.get(c, 0))

    def get(self, name: str) -> AgentDef | None:
        if name in self._agents:
            return self._agents[name]
        matches = [a for a in self._agents.values() if name.lower() in a.name.lower()]
        return matches[0] if matches else None

    def activate(self, name: str) -> str | None:
        """激活 agent，返回 system prompt 或 None (agent 不存在)"""
        agent = self.get(name)
        if not agent:
            return None
        self._active = agent
        return self._build_system_prompt(agent)

    def deactivate(self) -> str:
        """取消 agent，返回默认 system prompt"""
        self._active = None
        return ""

    def normalize_tools(self, raw_tools: list[str]) -> list[str]:
        """将 Agent frontmatter 中的工具名映射为 registry 实际名称"""
        if not raw_tools:
            return []
        normalized = []
        for name in raw_tools:
            key = name.strip().lower()
            normalized.append(TOOL_ALIASES.get(key, key))
        return normalized

    @property
    def active(self) -> AgentDef | None:
        return self._active

    def _build_system_prompt(self, agent: AgentDef) -> str:
        if agent.tools:
            tool_list = ", ".join(self.normalize_tools(agent.tools))
            tool_hint = f"当前可用工具: {tool_list}"
        else:
            tool_hint = "当前可用工具: 全部"
        base = (
            "你是一个研发编程助手，专门辅助技术研发相关的编程工作。\n"
            f"{tool_hint}\n"
            "\n"
            "⚠️ 隐私提醒: 工具输出会按隐私模式处理后发送到外部 AI 服务。\n"
        )
        header = f"── 已激活 Agent: {agent.name} ({agent.category}) ──\n"
        agent_body = agent.content[:3000]  # content 已是 body-only（不含 YAML）
        return header + agent_body + "\n\n" + base
