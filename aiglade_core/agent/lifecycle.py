"""Agent 生命周期 — 对应 Grok Build 的 xai-agent-lifecycle

TurnContext:    每轮对话的元数据
DoomLoopDetector: 检测重复/循环输出，防止无限工具调用
"""

import json
import time
from dataclasses import dataclass, field


@dataclass
class TurnContext:
    """单轮对话上下文 — 对应 Grok Build 的 TurnContext"""
    turn_number: int = 1
    started_at: float = 0.0          # time.time()
    input_tokens: int = 0             # 预留：输入 token 数
    tool_rounds_used: int = 0         # 本轮实际用了几轮工具调用


class DoomLoopDetector:
    """检测 Agent 陷入循环 — Grok Build doom-loop recovery 的简化实现

    策略:
    1. 尾重复检测: 连续 N 轮输出完全相同时触发
    2. 工具循环检测: 连续 N 轮调用同一工具且参数不变时触发
    """

    MAX_REPEAT_DEFAULT = 3  # 类常量，供外部引用

    def __init__(self, max_repeat: int = MAX_REPEAT_DEFAULT):
        self.max_repeat = max_repeat  # 公开属性
        self._recent_outputs: list[str] = []     # 最近 N 轮纯文本输出
        self._recent_tool_calls: list[str] = []  # 最近 N 轮工具调用指纹

    def feed_text(self, content: str) -> bool:
        """记录纯文本输出，返回 True 表示检测到循环"""
        self._recent_outputs.append(content)
        if len(self._recent_outputs) > self.max_repeat:
            self._recent_outputs.pop(0)
        return self._check_text_loop()

    def feed_tool_calls(self, fingerprint: str) -> bool:
        """记录工具调用指纹，返回 True 表示检测到循环"""
        self._recent_tool_calls.append(fingerprint)
        if len(self._recent_tool_calls) > self.max_repeat:
            self._recent_tool_calls.pop(0)
        return self._check_tool_loop()

    def reset(self) -> None:
        self._recent_outputs.clear()
        self._recent_tool_calls.clear()

    def _check_text_loop(self) -> bool:
        if len(self._recent_outputs) < self.max_repeat:
            return False
        first = self._recent_outputs[0]
        if len(first) < 5:  # 极短输出(如"OK")不检测 — 可能是正常确认
            return False
        return all(o == first for o in self._recent_outputs)

    def _check_tool_loop(self) -> bool:
        if len(self._recent_tool_calls) < self.max_repeat:
            return False
        first = self._recent_tool_calls[0]
        return all(c == first for c in self._recent_tool_calls)

    @staticmethod
    def tool_fingerprint(name: str, arguments: dict) -> str:
        """生成工具调用的唯一指纹。对嵌套值做安全序列化防止 TypeError。"""
        safe_args = []
        for k in sorted(arguments):
            v = arguments[k]
            if isinstance(v, dict):
                safe_args.append((k, json.dumps(v, sort_keys=True)))
            else:
                safe_args.append((k, str(v)))
        return f"{name}:{safe_args}"
