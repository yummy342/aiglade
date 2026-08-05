"""echo skill — 最简单的示例 skill agent

注册到 aiglade 的全局 agents 表后，可在 Room 内被 CLI 调度：
    输入: "hello"
    输出: "echo: hello"
    RoomMessage kind = SKILL_RESULT

这是 W1 Day 12 的 M6 验收 skill。

调用方式（sub-CLI 模式）：
    python echo_skill.py '{"input": "hello"}'
"""

from __future__ import annotations

import json
import sys
from typing import Any


def run(args: dict[str, Any]) -> dict[str, Any]:
    """skill 主入口。

    Args:
        args: {"input": "..."}

    Returns:
        {"output": "echo: ..."}
    """
    text = str(args.get("input", ""))
    return {"output": f"echo: {text}"}


# ─── 自描述（用于 aiglade 自动注册） ──────────────────────────

SKILL_META = {
    "id": "echo",
    "name": "Echo",
    "description": "原样回显输入文本。最简单的示例 skill。",
    "args_schema": {
        "type": "object",
        "properties": {
            "input": {"type": "string", "description": "要回显的文本"},
        },
        "required": ["input"],
    },
}


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(json.dumps({"error": "missing args JSON"}))
        sys.exit(2)
    args = json.loads(sys.argv[1])
    result = run(args)
    print(json.dumps(result))