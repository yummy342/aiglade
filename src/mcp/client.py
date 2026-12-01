"""MCP HTTP 客户端 — 基于 curl + JSON-RPC 2.0

本机 urllib 被封，走 http.curl_run 发送 POST。
"""

import json
import os
import subprocess
from .protocol import JSONRPCRequest

try:
    from aiglade_cli import __version__ as _VERSION
except Exception:  # pragma: no cover
    _VERSION = "0.1.0"

# 与 providers/ 共享的 curl runner
from ..providers import http


class MCPClient:
    """单个 MCP 服务器连接"""

    def __init__(self, server_url: str, auth_header: str | None = None):
        self.url = server_url
        if not auth_header:
            token = os.environ.get("MCSHARED_TOKEN", "")
            if token:
                auth_header = f"Bearer {token}"
        self.auth = auth_header
        self._req_id = 0

    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    def send_request(self, method: str, params: dict | None = None) -> dict:
        """发送 JSON-RPC 请求，返回响应 dict；失败抛 RuntimeError"""
        req = JSONRPCRequest(method=method, params=params or {}, id=self._next_id())
        body = json.dumps(req.to_dict(), ensure_ascii=False)
        body_bytes = body.encode("utf-8")

        # 写临时文件（curl --data-binary 需要文件路径）
        import tempfile, os
        tmp = tempfile.NamedTemporaryFile(mode="wb", suffix=".json", delete=False)
        tmp.write(body_bytes)
        tmp.close()

        try:
            args = [
                "curl", "-s", "--max-time", "30", "-X", "POST",
                "-H", "Content-Type: application/json",
            ]
            if self.auth:
                args.extend(["-H", self.auth])
            args.extend(["--data-binary", f"@{tmp.name}", self.url])

            r = http.curl_run(args, timeout=35)
            if r is None:
                raise RuntimeError(f"MCP error: curl 不可用")
            if r.returncode != 0:
                raise RuntimeError(f"MCP HTTP error: {r.stderr[:200]}")
            if not r.stdout.strip():
                raise RuntimeError("MCP error: empty response")

            resp = json.loads(r.stdout)
            if "error" in resp:
                err = resp["error"]
                raise RuntimeError(f"MCP RPC error: {err.get('message', err)}")
            return resp
        finally:
            os.unlink(tmp.name)

    def initialize(self, client_info: dict | None = None) -> dict:
        """发送 initialize 请求，返回服务器能力"""
        params = {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": client_info or {
                "name": "aiglade-cli", "version": _VERSION,
            },
        }
        return self.send_request("initialize", params)

    def list_tools(self) -> list[dict]:
        """获取服务器工具列表"""
        resp = self.send_request("tools/list")
        return resp.get("result", {}).get("tools", [])

    def call_tool(self, tool_name: str, arguments: dict) -> dict:
        """调用远程工具"""
        resp = self.send_request("tools/call", {
            "name": tool_name,
            "arguments": arguments,
        })
        result = resp.get("result", {})
        # MCP 工具结果可能在 content 数组中
        content = result.get("content", [])
        if content and isinstance(content, list):
            texts = []
            for c in content:
                if isinstance(c, dict) and c.get("type") == "text":
                    texts.append(c.get("text", ""))
            result["_text"] = "\n".join(texts)
        return result
