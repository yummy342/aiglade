"""工具注册表 — Grok Build ToolRegistry 的 Python 实现"""

from .base import BaseTool, ToolContext


class ToolRegistry:
    """工具注册表：名称 → 工具实例的映射"""

    def __init__(self):
        self._tools: dict[str, BaseTool] = {}

    def register(self, tool: BaseTool) -> None:
        """注册工具"""
        self._tools[tool.name] = tool

    def unregister(self, name: str) -> None:
        """注销工具"""
        self._tools.pop(name, None)

    def get(self, name: str) -> BaseTool | None:
        """获取工具"""
        return self._tools.get(name)

    def tool_names(self) -> list[str]:
        """返回所有已注册工具的名称"""
        return list(self._tools.keys())

    def list_definitions(self, filter_names: set[str] | None = None) -> list[dict]:
        """列出工具的 OpenAI function schema，可选按名称过滤"""
        tools = self._tools.values()
        if filter_names is not None:
            tools = [t for t in tools if t.name in filter_names]
        return [t.definition().to_openai_schema() for t in tools]

    def execute(self, name: str, context: ToolContext, **kwargs) -> str:
        """执行工具"""
        tool = self._tools.get(name)
        if tool is None:
            return f"Error: unknown tool '{name}'"
        try:
            return tool.execute(context, **kwargs)
        except Exception as e:
            return f"Error executing {name}: {e}"

    def __contains__(self, name: str) -> bool:
        return name in self._tools

    def __len__(self) -> int:
        return len(self._tools)

    def __iter__(self):
        return iter(self._tools.values())
