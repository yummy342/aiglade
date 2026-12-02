"""MCP 连接管理器 — 多服务器连接 + 工具发现 + 注册

对应 Grok Build MCP 层的连接复用与工具命名约定。
"""

from .client import MCPClient
from .protocol import MCPTool as MCPToolDef
from ..tools.base import BaseTool, ToolDefinition, ToolContext, ToolCategory

# Grok Build 命名约定: 用 __ 分隔 server 和 tool
MCP_TOOL_DELIMITER = "__"


def mcp_tool_name(server: str, tool: str) -> str:
    return f"mcp{MCP_TOOL_DELIMITER}{server}{MCP_TOOL_DELIMITER}{tool}"


class _MCPToolWrapper(BaseTool):
    """将远端 MCP 工具包装为本地 BaseTool"""
    category = ToolCategory.MCP

    def __init__(self, server_name: str, tool_def: MCPToolDef, client: MCPClient):
        self._server = server_name
        self._mcp_tool = tool_def
        self._client = client
        self._local_name = mcp_tool_name(server_name, tool_def.name)
        # 转换 JSON Schema: 去掉 $schema 等非标准字段
        self._clean_schema = dict(tool_def.input_schema)
        self._clean_schema.pop("$schema", None)
        # 确保必填字段存在
        self._clean_schema.setdefault("type", "object")
        self._clean_schema.setdefault("properties", {})

    @property
    def name(self) -> str:
        return self._local_name

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self._local_name,
            description=f"[MCP:{self._server}] {self._mcp_tool.description}",
            parameters=self._clean_schema,
        )

    def execute(self, context: ToolContext, **kwargs) -> str:
        try:
            result = self._client.call_tool(self._mcp_tool.name, kwargs)
            text = result.get("_text", "")
            if not text:
                text = str(result)
            return text
        except Exception as e:
            return f"Error calling MCP tool {self._local_name}: {e}"


class MCPManager:
    """MCP 多服务器连接管理器

    用法:
        mgr = MCPManager()
        mgr.add_server("memory-curator", "https://model.leyijian.com/mcp",
                       auth="Bearer sk-xxx")
        mgr.connect_all()
        mgr.register_tools(registry)
    """

    def __init__(self):
        self._servers: dict[str, dict] = {}    # name → {url, auth}
        self._clients: dict[str, MCPClient] = {}
        self._connected = False

    def add_server(self, name: str, url: str, auth: str | None = None) -> None:
        """注册一个 MCP 服务器（不立即连接）"""
        self._servers[name] = {"url": url, "auth": auth}

    def connect_all(self) -> list[str]:
        """连接所有服务器并初始化，返回成功连接的服务器名列表"""
        if self._connected:
            return list(self._clients.keys())
        ok = []
        for name, cfg in self._servers.items():
            try:
                client = MCPClient(cfg["url"], cfg.get("auth"))
                # 初始化握手（可能因服务端单连接限制失败 — 优雅降级）
                init_resp = client.initialize()
                if "error" in init_resp:
                    err_msg = init_resp["error"]
                    if isinstance(err_msg, dict):
                        err_msg = err_msg.get("message", str(err_msg))
                    raise RuntimeError(err_msg)
                self._clients[name] = client
                ok.append(name)
            except Exception as e:
                print(f"  [MCP] 连接 {name} 失败: {e}")
        self._connected = True
        return ok

    def register_tools(self, registry) -> int:
        """从所有已连接服务器发现并注册工具到 ToolRegistry，返回注册数"""
        count = 0
        for srv_name, client in self._clients.items():
            try:
                tools = client.list_tools()
            except Exception as e:
                print(f"  [MCP] {srv_name} 工具发现失败: {e}")
                continue
            for t in tools:
                td = MCPToolDef(
                    name=t.get("name", ""),
                    description=t.get("description", ""),
                    input_schema=t.get("inputSchema", {}),
                )
                if not td.name:
                    continue
                wrapper = _MCPToolWrapper(srv_name, td, client)
                registry.register(wrapper)
                count += 1
        return count

    @property
    def server_count(self) -> int:
        return len(self._clients)
