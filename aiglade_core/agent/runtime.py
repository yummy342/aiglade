"""Agent 运行时 — Grok Build Shell 的 Python 实现

主事件循环: read → process → respond
"""

import json
import re
from dataclasses import dataclass, field

import time

from .message import Message, Role, ToolCall, ToolResult
from .lifecycle import TurnContext, DoomLoopDetector
from ..tools.registry import ToolRegistry, ToolContext
from ..providers.freemodel import chat, AIResponse
from ..config.settings import Settings, settings as default_settings
from ..workspace import PermissionManager
from ..hooks import HookDispatcher


MAX_TOOL_ROUNDS = 5  # 每轮最多工具调用次数


def _usage_tokens(usage: dict | None) -> int:
    """从 provider usage 中取一次调用的 token 总数。"""
    if not usage:
        return 0
    total = usage.get("total_tokens")
    if total is not None:
        try:
            return int(total)
        except (TypeError, ValueError):
            return 0
    try:
        return int(usage.get("prompt_tokens", 0) or 0) + int(
            usage.get("completion_tokens", 0) or 0
        )
    except (TypeError, ValueError):
        return 0
PRIVACY_META_FMT = "{tool} 输出未发送至外部 AI — 本地模式: {lines} 行 {chars} 字符{exit_hint}"


@dataclass
class Session:
    """会话状态 — Grok Build Session 对应"""
    id: str
    messages: list[Message] = field(default_factory=list)
    tool_context: ToolContext = field(default_factory=lambda: ToolContext(
        workspace=".",
        session_id="default",
    ))

    def add_message(self, msg: Message) -> None:
        self.messages.append(msg)

    def clear(self) -> None:
        """重置会话（保留 system prompt 通过 runtime 重新注入）"""
        self.messages.clear()

    @property
    def history(self) -> list[Message]:
        return self.messages


class AgentRuntime:
    """Agent 运行时 — 主事件循环"""

    def __init__(
        self,
        registry: ToolRegistry,
        settings: Settings | None = None,
    ):
        self.registry = registry
        self.settings = settings or default_settings
        self.session = Session(id="main")
        self._system_prompt = ""
        self._turn_count = 0
        self._active_tool_filter: set[str] | None = None  # P0-1: agent 工具白名单
        self.last_total_tokens = 0  # 最近一次 process() 的累计 token 用量
        self._doom_detector = DoomLoopDetector(max_repeat=3)
        # 构建权限管理器
        self._permission_manager = PermissionManager(
            allowed_paths=self.settings.workspace.allowed_paths,
            workspace=".",
        )
        self.session.tool_context.permission_manager = self._permission_manager
        # Hook 系统
        self._hooks = HookDispatcher()

    def set_system_prompt(self, prompt: str) -> None:
        self._system_prompt = prompt

    def set_agent_tools(self, tool_names: list[str] | None) -> None:
        """设置当前 agent 的工具白名单。None 或空列表 = 全部工具可用"""
        if not tool_names:
            self._active_tool_filter = None
            return
        available = set(self.registry.tool_names())
        filtered = set(tool_names) & available
        # 交集为空 → 安全兜底：全部工具可用
        self._active_tool_filter = filtered if filtered else None

    def new_session(self, session_id: str = "main") -> None:
        """开始新会话"""
        self.session = Session(id=session_id)
        self.session.tool_context.permission_manager = self._permission_manager
        self._doom_detector.reset()  # 清除旧会话指纹，避免虚假 doom 检测
        self._hooks.dispatch_session_start(session_id)

    def process(self, user_input: str) -> str:
        """处理用户输入，返回 AI 响应（单轮，支持工具调用循环）"""
        self._turn_count += 1
        t0 = time.time()
        self.last_total_tokens = 0
        self.session.add_message(Message.user(user_input))

        messages = list(self.session.messages)
        if self._system_prompt:
            messages.insert(0, Message.system(self._system_prompt))

        tools = self.registry.list_definitions(
            filter_names=self._active_tool_filter
        ) if len(self.registry) > 0 else None

        for round_num in range(MAX_TOOL_ROUNDS):
            response = chat(messages, self.settings, tools=tools)
            self.last_total_tokens += _usage_tokens(response.usage)
            content = response.content

            # 空 content 检查
            if not content or not content.strip():
                self.session.add_message(Message.assistant("(empty response)"))
                return "(AI returned empty response)"

            # doom-loop 检测: 尾重复
            if self._doom_detector.feed_text(content):
                self._doom_detector.reset()
                self.session.add_message(Message.assistant(content))
                return (
                    f"{content}\n\n"
                    f"[Agent 检测到重复输出 (连续 {self._doom_detector.max_repeat} 轮相同)，"
                    f"已中断。请重新描述问题或尝试不同方法。]"
                )

            # 检查是否有工具调用
            tool_calls = self._parse_tool_calls(content)
            if not tool_calls:
                # 无工具调用，返回纯文本
                self._doom_detector.reset()
                self.session.add_message(Message.assistant(content))
                return content

            # 有工具调用：执行并继续循环
            self.session.add_message(Message.assistant(content, tool_calls))

            for tc in tool_calls:
                # doom-loop 检测: 连续调用同一工具+同一参数
                fp = DoomLoopDetector.tool_fingerprint(tc.name, tc.arguments)
                if self._doom_detector.feed_tool_calls(fp):
                    self._doom_detector.reset()
                    return (
                        f"[Agent 检测到工具调用循环 ({tc.name} ×{self._doom_detector.max_repeat} "
                        f"次相同参数)，已中断。]"
                    )

                # pre_tool_use hook (可拒绝)
                if not self._hooks.dispatch_pre_tool_use(
                    tc.name, tc.arguments, self.session.id,
                ):
                    result = f"[Hook 拒绝执行] {tc.name} 被 pre_tool_use hook 阻止"
                    result_meta = {}
                else:
                    result = self.registry.execute(
                        tc.name, self.session.tool_context, **tc.arguments
                    )
                    # 结构化元数据: bash 的 exit_code
                    result_meta = {}
                    if tc.name == "bash":
                        m = re.search(r"\[exit code: (-?\d+)\]", result)
                        if m:
                            result_meta["exit_code"] = int(m.group(1))

                    # 隐私策略: local 模式下元数据替代实际输出
                    privacy = self.settings.workspace.privacy_mode
                    if privacy == "local":
                        lines = result.count("\n") + 1
                        ec_hint = f", exit code {result_meta['exit_code']}" if "exit_code" in result_meta else ""
                        result = "(" + PRIVACY_META_FMT.format(
                            tool=tc.name, lines=lines,
                            chars=len(result), exit_hint=ec_hint,
                        ) + ")"
                        result_meta["privacy_processed"] = True

                self.session.add_message(Message.from_tool_result(
                    ToolResult(call_id=tc.id, name=tc.name, output=result, metadata=result_meta)
                ))

                # post_tool_use hook (fire-and-forget)
                self._hooks.dispatch_post_tool_use(
                    tc.name, tc.arguments, result, self.session.id,
                )

            # 重建消息列表（包含工具结果）
            messages = list(self.session.messages)
            if self._system_prompt:
                messages.insert(0, Message.system(self._system_prompt))

        self._doom_detector.reset()
        return "(max tool rounds reached)"

    def _parse_tool_calls(self, content: str) -> list[ToolCall]:
        """从 AI 响应中解析工具调用

        识别格式:
        1. JSON 块: ```json { "tool": "search_papers", "query": "..." } ```
        2. 行首指令: 行开头的 /tool_name key=value（避免匹配正文中的文本）
        """
        calls = []

        # 格式 1: JSON 代码块
        # 两步法: (1) 非贪婪提取每个 ```...``` 块 (2) 逐块试解析 JSON 查 "tool" 键
        # 已知限制: JSON 参数值内含 ``` (三重反引号) 会发生截断 → json.loads 失败 → 跳过
        # 实战中极少发生 (工具调用 JSON 通常不含 markdown 代码块)
        block_pattern = r'```(?:json)?\s*\n?(.+?)\n?```'
        for match in re.finditer(block_pattern, content, re.DOTALL):
            body = match.group(1).strip()
            if not (body.startswith("{") and '"tool"' in body):
                continue
            try:
                data = json.loads(body)
                tool_name = data.get("tool", "")
                if tool_name and tool_name in self.registry:
                    args = {k: v for k, v in data.items() if k != "tool"}
                    calls.append(ToolCall(
                        id=f"call_{len(calls)}",
                        name=tool_name,
                        arguments=args,
                    ))
            except json.JSONDecodeError:
                continue

        # 格式 2: 行首 /tool_name（仅匹配段落开头，避免匹配正文引用）
        cmd_pattern = r'(?:^|\n\n)\s*/(\w+)\s+(.+)'
        for match in re.finditer(cmd_pattern, content, re.MULTILINE):
            tool_name = match.group(1)
            if tool_name in self.registry:
                args_str = match.group(2).strip()
                args = self._parse_args(args_str)
                calls.append(ToolCall(
                    id=f"call_{len(calls)}",
                    name=tool_name,
                    arguments=args,
                ))

        return calls

    def _parse_args(self, args_str: str) -> dict:
        """参数解析: 支持 JSON 和 key=value 两种格式"""
        args = {}
        if not args_str:
            return args

        # JSON 格式
        if args_str.strip().startswith("{"):
            try:
                return json.loads(args_str)
            except json.JSONDecodeError:
                pass

        # key=value 格式 (支持引号包裹的值)
        for match in re.finditer(r'(\w+)=("[^"]*"|\'[^\']*\'|\S+)', args_str):
            key = match.group(1)
            val = match.group(2).strip("\"'")
            args[key] = val

        return args
