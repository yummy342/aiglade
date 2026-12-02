"""工具 Schema 注册中心 — 统一管理工具 Schema，Pipeline 按需获取

参照 IMPLEMENTATION.md §3.5:
  ToolSchemaRegistry 统一管理工具 Schema，Layer3 大模型按需获取
"""

from .base import BaseTool


# ── Pipeline → 工具映射 ──
PIPELINE_TOOLS: dict[str, list[str]] = {
    "marketing": [
        "search_leads", "send_email", "optimize_geo",
        "read_file", "write_file",
    ],
    "dev": [
        "bash", "read_file", "write_file", "render_mermaid",
    ],
    "research": [
        "search_papers", "render_mermaid", "read_file",
        "write_file", "optimize_geo",
    ],
    "sales": [
        "search_leads", "send_email", "read_file", "write_file",
    ],
    "business": [
        "read_file", "write_file",
    ],
    "creator": [
        "optimize_geo", "read_file", "write_file",
    ],
}


class ToolSchemaRegistry:
    """工具 Schema 注册中心

    用法:
        registry = ToolSchemaRegistry()
        registry.register(bash_tool)
        registry.register(search_leads_tool)
        schemas = registry.get_schemas_for_pipeline("marketing")
    """

    def __init__(self):
        self._tools: dict[str, BaseTool] = {}

    def register(self, tool: BaseTool) -> None:
        """注册工具"""
        self._tools[tool.name] = tool

    def unregister(self, name: str) -> None:
        """注销工具"""
        self._tools.pop(name, None)

    def get(self, name: str) -> BaseTool | None:
        """获取单个工具"""
        return self._tools.get(name)

    def get_schema(self, name: str) -> dict | None:
        """获取单个工具的 OpenAI Function Schema"""
        tool = self._tools.get(name)
        if tool is None:
            return None
        return tool.definition().to_openai_schema()

    def list_for_pipeline(self, pipeline_id: str) -> list[dict]:
        """获取 Pipeline 所需工具的 OpenAI Schema 列表"""
        tool_names = PIPELINE_TOOLS.get(pipeline_id, [])
        schemas = []
        for name in tool_names:
            schema = self.get_schema(name)
            if schema:
                schemas.append(schema)
        return schemas

    def get_tools_for_pipeline(self, pipeline_id: str) -> list[BaseTool]:
        """获取 Pipeline 所需的工具实例列表"""
        tool_names = PIPELINE_TOOLS.get(pipeline_id, [])
        return [t for t in (self._tools.get(n) for n in tool_names) if t is not None]

    @property
    def tool_names(self) -> list[str]:
        return list(self._tools.keys())

    def __contains__(self, name: str) -> bool:
        return name in self._tools

    def __len__(self) -> int:
        return len(self._tools)
