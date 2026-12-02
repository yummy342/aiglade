"""rd-cli Smoke Test — 零依赖纯 assert 脚本

用法: python tests/smoke.py   (从 rd-cli 根目录运行)
覆盖: settings 加载 / 工具注册 / mermaid 中文渲染(UTF-8) /
      memory remember-recall 往返 / tool_calls 双格式解析
"""

import sys
import tempfile
import shutil
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from aiglade_core.config.settings import Settings
from aiglade_core.tools.registry import ToolRegistry
from aiglade_core.tools.base import ToolContext
from aiglade_core.tools.bash_tool import BashTool
from aiglade_core.tools.file_tool import ReadTool, WriteTool
from aiglade_core.tools.search_tool import SearchTool
from aiglade_core.tools.mermaid_tool import MermaidTool, _find_mermaid_exe
from aiglade_core.agent.runtime import AgentRuntime
from aiglade_core.memory.store import MemoryStore

PASS = 0
FAIL = 0


def check(name: str, fn):
    global PASS, FAIL
    try:
        fn()
        PASS += 1
        print(f"[PASS] {name}")
    except Exception as e:
        FAIL += 1
        print(f"[FAIL] {name}: {e}")


def test_settings():
    s = Settings.from_toml(str(ROOT / "config.toml"))
    assert s.model.temperature == 0.7, "model.temperature"
    assert s.memory.enabled is True, "memory.enabled"
    assert hasattr(s.memory, "sync_mcshared"), "memory.sync_mcshared 字段缺失"
    assert hasattr(s.mermaid, "exe_path"), "mermaid.exe_path 字段缺失"


def test_registry():
    reg = ToolRegistry()
    for t in (BashTool(), ReadTool(), WriteTool(), SearchTool(), MermaidTool()):
        reg.register(t)
    assert len(reg) == 5, f"期望 5 个工具，实际 {len(reg)}"
    defs = reg.list_definitions()
    names = {d["function"]["name"] for d in defs}
    assert "render_mermaid" in names and "bash" in names, f"工具名缺失: {names}"


def test_mermaid_utf8():
    exe = _find_mermaid_exe()
    assert exe is not None, "mermaid.exe 未找到（需先 cargo build --release）"
    tmp = tempfile.mkdtemp(prefix="rdcli-smoke-")
    try:
        ctx = ToolContext(workspace=tmp, session_id="smoke")
        tool = MermaidTool()
        # 中文节点 — 验证 UTF-8 编码链路（GBK 会导致 Rust 端崩溃）
        result = tool.execute(
            ctx,
            source="flowchart TD\n    A[漏水检测] --> B[报警]",
            theme="dark",
            output="smoke.svg",
        )
        assert result.startswith("OK"), f"渲染失败: {result[:200]}"
        assert "engine=rust" in result, f"未走 Rust 引擎: {result[:200]}"
        svg = (Path(tmp) / "smoke.svg").read_text(encoding="utf-8")
        assert "漏水检测" in svg, "SVG 中文丢失（编码问题）"
        assert "#1e1e1e" in svg, "dark 主题未生效"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_memory_roundtrip():
    tmp = tempfile.mkdtemp(prefix="rdcli-mem-")
    try:
        class Cfg:
            enabled = True
            dir = tmp
            sync_mcshared = False  # 测试不打网络

        store = MemoryStore(Cfg(), workspace=str(ROOT))
        line = store.remember("烟雾测试记忆条目 smoke-marker-42")
        assert "smoke-marker-42" in line
        hits = store.recall("smoke-marker-42")
        assert len(hits) == 1, f"期望 1 条命中，实际 {len(hits)}"
        # 无匹配场景
        assert store.recall("绝不存在的词xyzzy") == []
        # session log
        from aiglade_core.agent.message import Message
        msgs = [Message.user("测试会话"), Message.assistant("回复内容")]
        path = store.save_session_log(msgs)
        assert path is not None and path.exists(), "session log 未生成"
        assert "测试会话" in path.read_text(encoding="utf-8")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_parse_tool_calls():
    from aiglade_core.config.settings import settings
    # 解析器会校验工具是否已注册，必须传入非空 registry
    reg = ToolRegistry()
    reg.register(BashTool())
    reg.register(SearchTool())
    runtime = AgentRuntime(reg, settings)
    # 格式 1: JSON 代码块
    content1 = '好的，我来搜索。\n```json\n{"tool": "search_papers", "query": "leak detection"}\n```'
    calls1 = runtime._parse_tool_calls(content1)
    assert len(calls1) == 1 and calls1[0].name == "search_papers", f"JSON 块解析失败: {calls1}"
    # 格式 2: 行首指令
    content2 = "/bash ls -la"
    calls2 = runtime._parse_tool_calls(content2)
    assert len(calls2) == 1 and calls2[0].name == "bash", f"行首指令解析失败: {calls2}"
    # 纯文本不应误判
    content3 = "这是一段普通回答，不含工具调用。路径 a/b/c 不是指令。"
    assert runtime._parse_tool_calls(content3) == [], "纯文本误判为工具调用"


def test_privacy():
    from aiglade_core.security import redact
    from aiglade_core.providers.freemodel import _build_context_pack
    from aiglade_core.config.settings import Settings
    from aiglade_core.agent.message import Message, ToolResult

    # 密钥脱敏
    assert "sk-abc" not in redact("key is sk-abcdefghijklmnop123456"), "sk- key 未脱敏"
    assert "[REDACTED]" in redact("password=supersecret123"), "password 未脱敏"
    assert redact("正常文本 no secrets") == "正常文本 no secrets", "正常文本被误伤"

    from aiglade_core.agent.runtime import PRIVACY_META_FMT

    # local 模式: 隐私预处理由 runtime 完成，_build_context_pack 透传元数据
    s = Settings()
    s.workspace.privacy_mode = "local"
    raw = "secret file content here"
    lines = raw.count("\n") + 1
    processed = "(" + PRIVACY_META_FMT.format(tool="bash", lines=lines, chars=len(raw), exit_hint="") + ")"
    msgs = [
        Message.user("跑个命令"),
        Message.from_tool_result(ToolResult(call_id="c1", name="bash", output=processed)),
    ]
    pack = _build_context_pack(msgs, None, s)
    assert "secret file content" not in pack, "local 模式下 bash 输出泄露"
    assert "本地模式" in pack, "local 模式元数据缺失"

    # redacted 模式: 内容外发但密钥脱敏
    s2 = Settings()
    s2.workspace.privacy_mode = "redacted"
    msgs2 = [
        Message.from_tool_result(ToolResult(call_id="c2", name="bash", output="line1\nsk-abcdefghijklmnop123456")),
    ]
    pack2 = _build_context_pack(msgs2, None, s2)
    assert "line1" in pack2, "redacted 模式内容丢失"
    assert "sk-abcdefghijklmnop" not in pack2, "redacted 模式密钥泄露"

    # full 模式: 内容外发，密钥仍强制脱敏
    s3 = Settings()
    s3.workspace.privacy_mode = "full"
    msgs3 = [
        Message.from_tool_result(ToolResult(call_id="c3", name="bash", output="result: ok\napi_key=supersecret999")),
    ]
    pack3 = _build_context_pack(msgs3, None, s3)
    assert "result: ok" in pack3, "full 模式内容丢失"
    assert "supersecret999" not in pack3, "full 模式密钥未强制脱敏"


def test_regex_crossblock():
    """验证正则不对跨代码块吞噬 — 第一个块无 tool 键不应消耗第二个块"""
    from aiglade_core.config.settings import settings
    from aiglade_core.agent.runtime import AgentRuntime
    from aiglade_core.tools.registry import ToolRegistry
    from aiglade_core.tools.search_tool import SearchTool
    from aiglade_core.tools.file_tool import WriteTool
    reg = ToolRegistry()
    reg.register(SearchTool())
    reg.register(WriteTool())
    runtime = AgentRuntime(reg, settings)
    # 第一个块是普通 JSON 示例(无 tool 键)，第二个块才是工具调用
    content = (
        '好的，返回格式如下：\n'
        '```json\n{"name": "示例", "value": 42}\n```\n'
        '现在搜索：\n'
        '```json\n{"tool": "search_papers", "query": "leak detection"}\n```'
    )
    calls = runtime._parse_tool_calls(content)
    assert len(calls) == 1, f"期望 1 个工具调用(第二个块)，实际 {len(calls)}"
    assert calls[0].name == "search_papers", f"工具名错误: {calls[0].name}"
    # 同时验证单块内反引号不破坏匹配 (上轮修复 — 单反引号常见于代码片段)
    content2 = '```json\n{"tool": "write_file", "content": "# 使用 `foo()` 调用"}\n```'
    calls2 = runtime._parse_tool_calls(content2)
    assert calls2, "参数含单反引号时工具调用丢失"
    assert calls2[0].name == "write_file", f"工具名错误: {calls2[0].name}"


def test_hooks_lifecycle():
    """验证 HookDispatcher / DoomLoopDetector 基础功能"""
    from aiglade_core.hooks import HookDispatcher, HookEvent
    from aiglade_core.agent.lifecycle import DoomLoopDetector

    # HookDispatcher 无目录时优雅降级
    hd = HookDispatcher(hooks_dir="/nonexistent/path")
    assert hd.hook_count == 0, "hooks_dir 不存在时应为 0"
    assert hd.dispatch_pre_tool_use("bash", {}, "s1"), "无 hook 时应允许"

    # DoomLoopDetector 尾重复检测
    dd = DoomLoopDetector(max_repeat=3)
    assert not dd.feed_text("hello world"), "首次不应触发"
    assert not dd.feed_text("hello world"), "2 次不应触发"
    assert dd.feed_text("hello world"), "3 次相同应触发"
    dd.reset()
    # 短文本(<5字符)不应触发
    for _ in range(3):
        assert not dd.feed_text("OK"), "短文本不应触发"

    # 工具循环检测
    fp = DoomLoopDetector.tool_fingerprint("bash", {"command": "ls"})
    assert not dd.feed_tool_calls(fp), "首次工具调用"
    assert not dd.feed_tool_calls(fp), "2 次"
    assert dd.feed_tool_calls(fp), "3 次相同工具调用应触发"


def test_acp_channel():
    """验证 ACP AgentChannel 基础功能"""
    from aiglade_core.acp import AgentChannel
    from aiglade_core.acp.channel import AgentRequest

    ch = AgentChannel()
    # 未绑定 runtime 时返回 error
    resp = ch.send(AgentRequest(method="chat", params={"message": "hi"}))
    assert "runtime not bound" in resp.error, "未绑定时应报错"
    # 空 message 应拒绝
    ch._runtime = type("R", (), {"process": lambda s, m: "ok"})()
    resp2 = ch.send(AgentRequest(method="chat", params={}))
    assert "message required" in resp2.error, "空 message 应拒绝"


def test_workspace_sandbox():
    """验证 PermissionManager 路径安全"""
    from aiglade_core.workspace import PermissionManager

    pm = PermissionManager(
        allowed_paths=["E:/wiki", "E:/claude carb"],
        workspace="E:/claude carb/rd-cli",
    )
    # 允许: 在 workspace 内
    assert pm.check_read(Path("E:/wiki/doc.md")).allowed, "wiki 路径应允许"
    assert pm.check_read(Path("E:/claude carb/rd-cli/src/main.py")).allowed
    # 拒绝: 路径遍历
    assert not pm.check_read(Path("E:/wiki/../../etc/passwd")).allowed, "路径遍历应拒绝"
    # 拒绝: 不在允许范围
    assert not pm.check_read(Path("C:/Windows/System32/cmd.exe")).allowed
    # Windows 大小写不敏感
    assert pm.check_read(Path("e:/wiki/doc.md")).allowed, "大小写应不敏感"
    # is_subpath 边界: 父目录不等于子目录前缀
    assert not PermissionManager._is_subpath(
        Path("C:/Users"), Path("C:/user")
    ), "C:/Users != C:/user"


def test_mcp_protocol():
    """验证 MCP JSON-RPC 消息类型和工具解析"""
    from aiglade_core.mcp.protocol import (
        JSONRPCRequest, JSONRPCNotification, MCPTool, parse_tools_list,
        parse_jsonrpc_response,
    )

    # JSON-RPC 请求序列化
    req = JSONRPCRequest(method="tools/list", id=1)
    d = req.to_dict()
    assert d["jsonrpc"] == "2.0" and d["method"] == "tools/list"
    # 通知（无 id）
    notif = JSONRPCNotification(method="notifications/initialized")
    nd = notif.to_dict()
    assert "id" not in nd

    # 工具列表解析
    raw = {"tools": [
        {"name": "search", "description": "搜索", "inputSchema": {"type": "object"}},
        {"name": "recall", "description": "召回", "inputSchema": {}},
    ]}
    tools = parse_tools_list(raw)
    assert len(tools) == 2 and tools[0].name == "search"

    # 响应解析
    r, e = parse_jsonrpc_response({"result": {"ok": True}})
    assert r == {"ok": True} and e is None
    r2, e2 = parse_jsonrpc_response({"error": {"code": -1, "message": "fail"}})
    assert r2 is None and e2 == "fail"

    # MCPManager 无服务器时优雅降级
    from aiglade_core.mcp import MCPManager
    mgr = MCPManager()
    mgr.add_server("test", "https://127.0.0.1:99999/mcp", auth="Bearer x")
    connected = mgr.connect_all()
    assert len(connected) == 0, "无法连接的服务器应返回空"


def main():
    print("=== rd-cli smoke test ===")
    check("settings 加载", test_settings)
    check("工具注册 (5 tools)", test_registry)
    check("mermaid 中文渲染 UTF-8 (Rust engine)", test_mermaid_utf8)
    check("memory remember/recall/session-log", test_memory_roundtrip)
    check("tool_calls 双格式解析", test_parse_tool_calls)
    check("隐私模式 + 密钥脱敏", test_privacy)
    check("正则跨块吞噬回归", test_regex_crossblock)
    check("Hook + DoomLoop 检测器", test_hooks_lifecycle)
    check("ACP AgentChannel", test_acp_channel)
    check("Workspace 权限沙盒", test_workspace_sandbox)
    check("MCP 协议 + 降级", test_mcp_protocol)
    print(f"=== {PASS} passed, {FAIL} failed ===")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
