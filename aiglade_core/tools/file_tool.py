"""文件操作工具 — Grok Build EditTool/ReadTool 对应"""

from pathlib import Path
from .base import BaseTool, ToolDefinition, ToolContext, ToolCategory


class ReadTool(BaseTool):
    category = ToolCategory.FILE
    # 流式读取上限（硬防 OOM，10万行远大于实际需求）
    _MAX_STREAM_LINES = 50_000

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="read_file",
            description="Read the contents of a file. Use to view source code, documents, or any text file.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Path to the file to read"},
                    "lines": {"type": "integer", "description": "Max lines to read (default 200)", "default": 200},
                },
                "required": ["path"],
            },
        )

    def execute(self, context: ToolContext, path: str, lines: int = 200, **kwargs) -> str:
        p = Path(path)
        if not p.is_absolute():
            p = Path(context.workspace) / p

        # 安全边界检查（优先用 PermissionManager，回落内联检查）
        pm = context.permission_manager
        if pm is not None:
            decision = pm.check_read(p)
            if not decision.allowed:
                return f"Error: access denied — {decision.reason}"
        else:
            resolved = p.resolve()
            allowed = any(
                str(resolved).startswith(str(Path(r).resolve()))
                for r in context.allowed_paths
            ) or str(resolved).startswith(str(Path(context.workspace).resolve()))
            if not allowed:
                return f"Error: access denied for path '{path}'"

        # 流式逐行读取（最大 N 行），不完整加载文件到内存
        # 避免大文件 OOM + 限制发送到外部 AI 的内容量
        safe_lines = min(lines, self._MAX_STREAM_LINES)
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                buf: list[str] = []
                for i, line in enumerate(f):
                    if i >= safe_lines:
                        buf.append(f"\n... (stopped at {safe_lines} lines, file may be larger)")
                        break
                    buf.append(line.rstrip("\n\r"))
            content = "\n".join(buf)
            return content or "(empty file)"
        except Exception as e:
            return f"Error reading file: {e}"


class WriteTool(BaseTool):
    category = ToolCategory.FILE

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="write_file",
            description="Write or overwrite a file. Use to create or modify files.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Path to the file to write"},
                    "content": {"type": "string", "description": "Content to write to the file"},
                },
                "required": ["path", "content"],
            },
        )

    def execute(self, context: ToolContext, path: str, content: str, **kwargs) -> str:
        p = Path(path)
        if not p.is_absolute():
            p = Path(context.workspace) / p

        pm = context.permission_manager
        if pm is not None:
            decision = pm.check_write(p)
            if not decision.allowed:
                return f"Error: access denied — {decision.reason}"
        else:
            resolved = p.resolve()
            allowed = any(
                str(resolved).startswith(str(Path(r).resolve()))
                for r in context.allowed_paths
            )
            if not allowed:
                return f"Error: access denied for path '{path}'"

        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
            return f"OK: wrote {len(content)} bytes to {p}"
        except Exception as e:
            return f"Error writing file: {e}"
