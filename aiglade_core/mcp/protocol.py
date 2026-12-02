"""MCP JSON-RPC 2.0 消息类型 — 对应 Grok Build MCP 协议层"""

from dataclasses import dataclass, field
from typing import Any


@dataclass
class JSONRPCRequest:
    """JSON-RPC 2.0 请求"""
    method: str
    params: dict[str, Any] = field(default_factory=dict)
    id: int = 1
    jsonrpc: str = "2.0"

    def to_dict(self) -> dict:
        return {
            "jsonrpc": self.jsonrpc,
            "id": self.id,
            "method": self.method,
            "params": self.params,
        }


@dataclass
class JSONRPCNotification:
    """JSON-RPC 2.0 通知（无 id，不期待响应）"""
    method: str
    params: dict[str, Any] = field(default_factory=dict)
    jsonrpc: str = "2.0"

    def to_dict(self) -> dict:
        return {
            "jsonrpc": self.jsonrpc,
            "method": self.method,
            "params": self.params,
        }


@dataclass
class MCPTool:
    """MCP 工具定义（从 tools/list 响应解析）"""
    name: str
    description: str = ""
    input_schema: dict[str, Any] = field(default_factory=dict)


def parse_tools_list(result: dict) -> list[MCPTool]:
    """解析 tools/list 响应为 MCPTool 列表"""
    tools = result.get("tools", [])
    return [
        MCPTool(
            name=t.get("name", ""),
            description=t.get("description", ""),
            input_schema=t.get("inputSchema", {}),
        )
        for t in tools
    ]


def parse_jsonrpc_response(raw: dict) -> tuple[Any | None, str | None]:
    """解析 JSON-RPC 响应，返回 (result, error_msg)"""
    if "error" in raw:
        err = raw["error"]
        return None, err.get("message", str(err))
    if "result" in raw:
        return raw["result"], None
    return None, f"Invalid JSON-RPC response: {raw}"
