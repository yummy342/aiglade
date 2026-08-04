"""工具基类 — Grok Build Tool trait 的 Python 实现"""

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ToolCategory(Enum):
    """工具分类 — 对应 Grok Build ToolCategory"""
    FILE = "file"       # 文件读写
    SHELL = "shell"     # 命令执行
    SEARCH = "search"   # 搜索/检索
    RENDER = "render"   # 渲染/生成
    MCP = "mcp"         # MCP 远端工具
    OTHER = "other"


@dataclass
class ToolDefinition:
    """工具定义（对应 Grok Build 的 ToolDefinition）"""
    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema 格式

    def to_openai_schema(self) -> dict:
        """转为 OpenAI function calling 格式"""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


@dataclass
class ToolContext:
    """工具执行上下文（对应 Grok Build 的 ToolExecutionContext）"""
    workspace: str          # 工作目录
    session_id: str         # 会话 ID
    allowed_paths: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    # 延迟初始化权限管理器（避免循环导入）
    permission_manager: Any | None = None


@dataclass
class ToolExecutionResult:
    """工具执行元数据 — 对应 Grok Build ExecutionMetadata"""
    output: str
    duration_ms: float = 0.0
    truncated: bool = False
    exit_code: int | None = None


class BaseTool(ABC):
    """工具抽象基类（对应 Grok Build 的 ToolProvider trait）"""

    # 工具分类（子类覆盖）
    category: ToolCategory = ToolCategory.OTHER

    @abstractmethod
    def definition(self) -> ToolDefinition:
        """返回工具定义"""
        ...

    @abstractmethod
    def execute(self, context: ToolContext, **kwargs) -> str:
        """执行工具并返回结果字符串"""
        ...

    @property
    def name(self) -> str:
        return self.definition().name
