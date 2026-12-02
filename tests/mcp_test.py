"""MCP 连通性测试 — 验证 memory-curator 服务器发现工具"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from aiglade_core.mcp.client import MCPClient

client = MCPClient(
    "https://model.leyijian.com/mcp",
    auth_header=f"Bearer {os.environ['MCSHARED_TOKEN']}"
    if os.environ.get("MCSHARED_TOKEN") else None,
)

# 1. Initialize
print("1. initialize...")
try:
    init_resp = client.initialize()
    proto_ver = init_resp.get("result", {}).get("protocolVersion", "?")
    server_name = init_resp.get("result", {}).get("serverInfo", {}).get("name", "?")
    print(f"   OK: protocol={proto_ver}, server={server_name}")
except Exception as e:
    print(f"   FAIL: {e}")
    sys.exit(1)

# 2. List tools
print("2. list_tools...")
try:
    tools = client.list_tools()
    print(f"   OK: {len(tools)} tools")
    for t in tools[:5]:
        print(f"   - {t.get('name')}: {t.get('description', '')[:80]}")
    if len(tools) > 5:
        print(f"   ... and {len(tools) - 5} more")
except Exception as e:
    print(f"   FAIL: {e}")
    sys.exit(1)

# 3. Call a tool (尝试调用 search，如果存在)
search_tool = next((t for t in tools if "search" in t.get("name", "").lower()), None)
if search_tool:
    print(f"3. call_tool: {search_tool['name']}(query='test')...")
    try:
        result = client.call_tool(search_tool["name"], {"query": "test"})
        text = result.get("_text", str(result))[:200]
        print(f"   OK: {text}")
    except Exception as e:
        print(f"   FAIL: {e}")
else:
    print("3. call_tool: 跳过 (无 search 类工具)")

print("\n[MCP] 连通性测试通过" if tools else "\n[MCP] 无可用工具")
