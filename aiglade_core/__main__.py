#!/usr/bin/env python3
"""R&D CLI — 研发编程助手

基于 Grok Build 架构的 Python 终端 CLI。
用法: python -m rd_cli
"""

import sys
import os
from pathlib import Path
from datetime import datetime

# 确保项目根目录在 path 中
sys.path.insert(0, str(Path(__file__).parent.parent))

from aiglade_core.agent.runtime import AgentRuntime, Session
from aiglade_core.agent.message import Message, Role
from aiglade_core.agent.loader import AgentLoader
from aiglade_core.tools.registry import ToolRegistry, ToolContext
from aiglade_core.tools.bash_tool import BashTool
from aiglade_core.tools.file_tool import ReadTool, WriteTool
from aiglade_core.tools.search_tool import SearchTool
from aiglade_core.tools.mermaid_tool import MermaidTool
from aiglade_core.tools.leads_tool import LeadsTool
from aiglade_core.tools.send_email_tool import SendEmailTool
from aiglade_core.tools.geo_tool import GeoOptimizeTool
from aiglade_core.config.settings import Settings, settings
from aiglade_core.memory.store import MemoryStore
from aiglade_core.mcp import MCPManager

_PRIVACY_MODES = {
    "local": "本地模式: 工具输出不外发，AI 只收到元数据",
    "redacted": "脱敏模式: 密钥/密码脱敏后外发 (默认)",
    "full": "完全模式: 原文外发 (密钥仍强制脱敏)",
}


def create_runtime() -> AgentRuntime:
    """创建并配置 Agent 运行时"""
    registry = ToolRegistry()
    registry.register(BashTool())
    registry.register(ReadTool())
    registry.register(WriteTool())
    registry.register(SearchTool())
    registry.register(MermaidTool())
    registry.register(LeadsTool())
    registry.register(SendEmailTool())
    registry.register(GeoOptimizeTool())

    runtime = AgentRuntime(registry, settings)
    runtime.set_system_prompt(
        "你是一个研发编程助手，专门辅助技术研发相关的编程工作。\n"
        "你可以搜索论文/专利知识库（search_papers）、搜索企业数据库（search_leads）、\n"
        "执行 shell 命令（bash）、读写文件（read_file/write_file）、\n"
        "渲染 Mermaid 图表（render_mermaid）。\n"
        "回答应简洁、专业，引用论文时附带来源信息。\n"
        "\n"
        "⚠️ 隐私提醒: 工具输出会按隐私模式处理后发送到外部 AI 服务（FreeModel Gateway）。\n"
        "redacted 模式(默认)下密钥/密码类内容自动脱敏；local 模式下工具输出完全不外发，\n"
        "你只会收到行数/字节元数据。请勿主动读取含密码、密钥、令牌的文件；\n"
        "单文件读取上限 100KB。"
    )
    return runtime


def print_banner():
    print("""
╔══════════════════════════════════════════╗
║           R&D CLI — 研发编程助手          ║
║        基于 Grok Build 架构 · Python      ║
╚══════════════════════════════════════════╝
  /chat <msg>      AI 对话
  /search <query>  搜索论文/专利
  /mermaid <code>  渲染图表 (flowchart/seq/...)
  /read <path>     读取文件
  /bash <cmd>      执行命令
  /remember <text> 保存记忆
  /recall <query>  搜索记忆
  /privacy [mode]  隐私模式 (local/redacted/full)
  /model           查看/切换 AI 模型
  /agents [cat]    列出可用 Agent
  /agent <name>    激活 Agent 人格
  /clear           清除对话历史
  /help            帮助
  /quit            退出
""")


def repl():
    """REPL 主循环"""
    runtime = create_runtime()
    memory = MemoryStore(settings.memory, workspace=os.getcwd()) if settings.memory.enabled else None
    loader = AgentLoader()

    def _save_log():
        """退出时保存会话转录"""
        if memory is None:
            return
        try:
            path = memory.save_session_log(runtime.session.messages)
            if path:
                print(f"  [Memory] 会话已保存: {path}")
        except Exception:
            pass  # 记忆保存失败不阻塞退出

    print(f"  Session: {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print(f"  Model: {settings.model.model or 'auto'} @ {settings.model.platform or 'auto'}")
    # MCP 连接（启动时初始化）
    mcp_mgr = None
    if settings.mcp.enabled and settings.mcp.servers:
        mcp_mgr = MCPManager()
        for srv_name, cfg in settings.mcp.servers.items():
            if cfg.get("url"):
                mcp_mgr.add_server(srv_name, cfg["url"], cfg.get("auth"))
        connected = mcp_mgr.connect_all()
        n = mcp_mgr.register_tools(runtime.registry)
        if n:
            print(f"  MCP: {n} 工具来自 {len(connected)} 个服务器")

    print(f"  RAG: {'on' if settings.rag.enabled else 'off'} ({settings.rag.server_url})")
    print(f"  Memory: {'on' if memory else 'off'}" + (f" ({memory.base_dir})" if memory else ""))
    pm = settings.workspace.privacy_mode
    pl = _PRIVACY_MODES.get(pm, pm)
    print(f"  Privacy: {pm} — {pl}")
    print(f"  Agents: {loader.count} 个可用 (/{chr(39)}agents{chr(39)} 列出)")
    print()

    while True:
        try:
            user_input = input("rd> ").strip()
        except (EOFError, KeyboardInterrupt):
            _save_log()
            print("\n再见！")
            break

        if not user_input:
            continue

        # ── 命令分派 ──
        parts = user_input.split(maxsplit=1)
        cmd = parts[0]
        args = parts[1] if len(parts) > 1 else ""

        if cmd in ("/quit", "/q"):
            _save_log()
            print("再见！")
            break
        if cmd == "/help":
            print_banner()
            continue
        if cmd == "/model":
            _handle_model(user_input)
            continue
        if cmd == "/privacy":
            _handle_privacy(user_input)
            continue
        if cmd == "/clear":
            _save_log()
            runtime.new_session("main")
            print("\n[OK] 对话历史已清除\n")
            continue
        if cmd == "/agents":
            _handle_agents(args, loader)
            continue
        if cmd == "/agent":
            _handle_agent(args, runtime, loader, memory)
            continue

        # 参数化命令（统一 dispatch）
        handled = _dispatch_cmd(
            cmd, args, runtime, memory, settings,
        )
        if handled:
            continue

        # AI 对话
        msg = args if cmd == "/chat" else user_input
        if not msg.strip():
            continue

        print(f"\nAI> ", end="", flush=True)
        try:
            response = runtime.process(msg)
            print(response)
            print()
        except Exception as e:
            print(f"\n[Error] {e}\n")


def _handle_model(input_str: str):
    """处理 /model 命令"""
    parts = input_str.split()
    if len(parts) == 1:
        print(f"\n当前模型: {settings.model.model or 'auto'} @ {settings.model.platform or 'auto'}")
        print("用法: /model <platform> <model>  或  /model auto")
        print("示例: /model stepfun step-3.7-flash")
        print("      /model zhipu glm-4-plus")
        print("      /model auto\n")
    elif len(parts) == 2 and parts[1] == "auto":
        settings.model.platform = ""
        settings.model.model = ""
        print("\n[OK] 已切换为自动选择模型\n")
    elif len(parts) >= 3:
        settings.model.platform = parts[1]
        settings.model.model = parts[2]
        print(f"\n[OK] 已切换: {parts[1]} / {parts[2]}\n")
    else:
        print("\n用法: /model <platform> <model>\n")


def _dispatch_cmd(cmd: str, args: str, runtime, memory, settings) -> bool:
    """统一命令分派。返回 True=已处理, False=不识别(走AI)"""
    # 工具映射: /命令 → (tool_name, {参数映射})
    tool_map = {
        "/search":  ("search_papers",  {"query": args}),
        "/mermaid": ("render_mermaid", {"source": args, "theme": settings.mermaid.theme, "output": "output.svg"}),
        "/read":    ("read_file",      {"path": args}),
        "/bash":    ("bash",           {"command": args}),
    }
    if cmd in tool_map:
        t_name, kwargs = tool_map[cmd]
        if not args.strip():
            print(f"\n用法: {cmd} <参数>\n")
            return True
        result = runtime.registry.execute(t_name, runtime.session.tool_context, **kwargs)
        # 记入会话历史，AI 可以引用
        runtime.session.add_message(Message.from_tool_result(
            ToolResult(call_id=f"cmd_{cmd[1:]}", name=t_name, output=result)
        ))
        print(f"\n{result}\n")
        return True

    # Memory 命令
    if cmd == "/remember":
        if not args.strip():
            print("\n[Memory] 用法: /remember <文本>\n")
            return True
        if memory is None:
            print("\n[Memory] 记忆功能未启用\n")
        else:
            line = memory.remember(args)
            print(f"\n[Memory] 已保存: {line}")
            memory.sync_mcshared(args)
            print()
        return True

    if cmd == "/recall":
        # /recall --all 跳过项目过滤，搜索全部记忆
        all_projects = args.startswith("--all ")
        query = args[6:] if all_projects else args
        if not query.strip():
            print("\n[Memory] 用法: /recall <关键词>  [/recall --all <关键词> 搜索全部项目]\n")
            return True
        if memory is None:
            print("\n[Memory] 记忆功能未启用\n")
        else:
            hits = memory.recall(query, project_filter=not all_projects)
            if hits:
                tag = " (全部项目)" if all_projects else ""
                print(f"\n[Memory] 命中 {len(hits)} 条{tag}:")
                for h in hits:
                    print(f"  {h}")
                print()
            else:
                print("\n[Memory] 无匹配记忆\n")
        return True

    return False  # 不识别 → 走 AI


def _handle_agents(category: str, loader: AgentLoader):
    """列出可用 Agents"""
    if category:
        agents = loader.list_agents(category)
        if not agents:
            cats = loader.list_categories()
            print(f"\n未知分类 '{category}'，可用: {', '.join(cats)}\n")
            return
        print(f"\n── {category} ({len(agents)} 个) ──")
    else:
        agents = loader.list_agents()
        print(f"\n── 全部 Agents ({len(agents)} 个) ──")
        cats = loader.list_categories()
        print(f"分类: {', '.join(f'{c}({loader.list_agents(c).__len__()})' for c in cats[:10])}")

    for a in agents[:20]:
        mark = " *" if loader.active and loader.active.name == a.name else ""
        print(f"  {a.name}{mark}: {a.description}")
    if len(agents) > 20:
        print(f"  ... 和其他 {len(agents) - 20} 个 (用 /agents <分类> 筛选)")
    print()


def _handle_agent(name: str, runtime, loader: AgentLoader, memory=None):
    """激活 Agent 人格"""
    if not name:
        active = loader.active
        if active:
            tools_info = f", tools={active.tools}" if active.tools else ""
            proj_info = f", project={active.project}" if active.project else ""
            print(f"\n当前 Agent: {active.name} ({active.category}{tools_info}{proj_info})")
            print(f"  {active.description}")
            print("用法: /agent none 取消激活\n")
        else:
            print(f"\n未激活 Agent。{loader.count} 个可用 (/agents 列出)")
            print("用法: /agent <名称>\n")
        return

    if name == "none":
        default = loader.deactivate()
        runtime.set_system_prompt(default or create_runtime()._system_prompt)
        runtime.set_agent_tools(None)  # P0-1: 恢复全部工具
        if memory:
            memory.project = ""  # P0-1: 恢复默认项目
        # 恢复 agent 激活前的 privacy 模式
        if hasattr(loader, '_prev_privacy'):
            settings.workspace.privacy_mode = loader._prev_privacy
            loader._prev_privacy = None
        print("\n[OK] 已取消 Agent，恢复默认模式\n")
        return

    prompt = loader.activate(name)
    if not prompt:
        print(f"\n未找到 Agent: {name}")
        print("用法: /agents 查看可用列表\n")
        return

    runtime.set_system_prompt(prompt)
    agent = loader.active

    # P0-1: 设置 agent 工具白名单
    if agent.tools:
        normalized = loader.normalize_tools(agent.tools)
        runtime.set_agent_tools(normalized)
    else:
        runtime.set_agent_tools(None)  # 未声明工具 → 全部可用

    # P0-1: 应用 agent 隐私覆盖（先保存当前值，/agent none 时恢复）
    if agent.privacy and agent.privacy in ("local", "redacted", "full"):
        if not hasattr(loader, '_prev_privacy') or loader._prev_privacy is None:
            loader._prev_privacy = settings.workspace.privacy_mode
        settings.workspace.privacy_mode = agent.privacy

    # P0-1: 设置记忆项目
    if memory and agent.project:
        memory.project = agent.project

    print(f"\n[OK] 已激活: {agent.name} ({agent.category})")
    if agent.tools:
        print(f"  Tools: {', '.join(agent.tools)}")
    if agent.project:
        print(f"  Project: {agent.project}")
    print(f"  {agent.description}\n")


def _handle_privacy(input_str: str):
    """处理 /privacy 命令 — 查看/切换隐私模式（会话级，重启后恢复 config.toml 值）"""
    parts = input_str.split()
    if len(parts) == 1:
        cur = settings.workspace.privacy_mode
        print(f"\n当前隐私模式: {cur} — {_PRIVACY_MODES.get(cur, '?')}")
        for m, desc in _PRIVACY_MODES.items():
            mark = " *" if m == cur else ""
            print(f"  {m}{mark}: {desc}")
        print("用法: /privacy <local|redacted|full>\n")
    elif parts[1] in _PRIVACY_MODES:
        settings.workspace.privacy_mode = parts[1]
        print(f"\n[OK] 隐私模式已切换: {parts[1]} — {_PRIVACY_MODES[parts[1]]}")
        print("⚠️ 此设置仅在本次会话有效，重启后将恢复 config.toml 的值\n")
    else:
        print(f"\n无效模式 '{parts[1]}'，可选: local / redacted / full\n")


def main():
    import argparse
    parser = argparse.ArgumentParser(description="R&D CLI — 研发编程助手")
    parser.add_argument("-c", "--command", help="执行单条命令后退出")
    parser.add_argument("--no-banner", action="store_true", help="不显示 banner")
    args = parser.parse_args()

    if args.command:
        runtime = create_runtime()
        response = runtime.process(args.command)
        print(response)
    else:
        if not args.no_banner:
            print_banner()
        repl()


if __name__ == "__main__":
    main()
