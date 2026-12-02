"""MCP 层 — 对应 Grok Build 的 xai-grok-mcp

Model Context Protocol 客户端，通过 HTTP + JSON-RPC 对接 MCP 服务器。
首发对接: memory-curator (https://model.leyijian.com/mcp)
"""

from .manager import MCPManager

__all__ = ["MCPManager"]
