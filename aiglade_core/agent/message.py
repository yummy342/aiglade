"""消息类型 — Grok Build Message 枚举的 Python 实现"""

import uuid
from enum import Enum
from dataclasses import dataclass, field
from typing import Any, Optional

from pydantic import BaseModel, Field


class Role(str, Enum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


@dataclass
class ToolCall:
    """AI 发起的工具调用"""
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class ToolResult:
    """工具执行结果"""
    call_id: str
    name: str
    output: str
    error: Optional[str] = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class Message:
    """统一消息类型"""
    role: Role
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_result: Optional[ToolResult] = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def user(cls, content: str) -> "Message":
        return cls(role=Role.USER, content=content)

    @classmethod
    def assistant(cls, content: str, tool_calls: list[ToolCall] | None = None) -> "Message":
        return cls(role=Role.ASSISTANT, content=content, tool_calls=tool_calls or [])

    @classmethod
    def system(cls, content: str) -> "Message":
        return cls(role=Role.SYSTEM, content=content)

    @classmethod
    def from_tool_result(cls, result: ToolResult) -> "Message":
        # 注意: 不能命名为 tool_result —— 会与同名 dataclass 字段冲突，
        # classmethod 覆盖类属性后 dataclass 会把它当字段默认值，
        # 导致所有普通消息的 m.tool_result 变成 bound method（truthy）。
        return cls(role=Role.TOOL, tool_result=result)


# ── Pipeline 消息类型 (IMPLEMENTATION.md Task 01) ──

class HandoffSummary(BaseModel):
    """Agent 交接摘要 — 双通道消息的 instruct 通道"""
    step_id: str = ""
    agent_id: str = ""
    summary: str = ""
    artifacts: dict[str, Any] = Field(default_factory=dict)
    quality: dict[str, Any] = Field(default_factory=dict)
    next_hint: str = ""


class PipelineMessage(BaseModel):
    """双通道 Pipeline 消息 — Agent 间传递的基本单元"""
    content: str = ""
    instruct: HandoffSummary = Field(default_factory=HandoffSummary)
    files: list[str] = Field(default_factory=list)
    cause_by: str = ""
    sent_from: str = ""
    trace_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    metadata: dict[str, Any] = Field(default_factory=dict)

    def to_prompt(self) -> str:
        """将消息拼接为 LLM 可读的 Prompt 字符串"""
        parts = [
            f"[Trace: {self.trace_id}] From: {self.sent_from} | Cause: {self.cause_by}",
            f"Summary: {self.instruct.summary}",
        ]
        if self.instruct.next_hint:
            parts.append(f"Next Hint: {self.instruct.next_hint}")
        parts.append(f"\nContent:\n{self.content}")
        if self.files:
            parts.append(f"\nAttached Files: {', '.join(self.files)}")
        return "\n".join(parts)
