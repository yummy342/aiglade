"""Shell 执行工具 — Grok Build BashTool 对应"""

import subprocess
from .base import BaseTool, ToolDefinition, ToolContext, ToolCategory


class BashTool(BaseTool):
    category = ToolCategory.SHELL

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="bash",
            description="Execute a shell command and return its output. Use for running Python scripts, git commands, file operations, etc.",
            parameters={
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "The shell command to execute",
                    },
                    "timeout": {
                        "type": "integer",
                        "description": "Timeout in seconds (default 60)",
                        "default": 60,
                    },
                },
                "required": ["command"],
            },
        )

    # 危险命令拦截（后续可由 workspace 沙盒策略替代）
    _DANGEROUS = {"rm -rf /", "dd if=", "mkfs.", ":(){ :|:& };:", "> /dev/sda"}

    def execute(self, context: ToolContext, command: str, timeout: int = 60, **kwargs) -> str:
        cmd_lower = command.lower().replace(" ", "")
        for pattern in self._DANGEROUS:
            if pattern.lower().replace(" ", "") in cmd_lower:
                return f"Error: blocked dangerous command pattern '{pattern}'"

        try:
            result = subprocess.run(
                command,
                shell=True,
                capture_output=True,
                encoding="utf-8",
                timeout=timeout,
                cwd=context.workspace,
                env={**__import__("os").environ, **context.env},
            )
            output = result.stdout
            if result.stderr:
                output += "\n[stderr]\n" + result.stderr
            if result.returncode != 0:
                output += f"\n[exit code: {result.returncode}]"
            return output or "(no output)"
        except subprocess.TimeoutExpired:
            return f"Error: command timed out after {timeout}s"
        except Exception as e:
            return f"Error: {e}"
