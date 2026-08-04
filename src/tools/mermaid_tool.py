"""Mermaid 渲染工具 — 优先调用 Rust mermaid.exe，回落 render.py

Rust 版 (mermaid-to-svg): ~0.33s，零浏览器依赖
Python 版 (render.py):    ~2s，需要 Playwright + Chromium
"""

import shutil
import subprocess
from pathlib import Path
from .base import BaseTool, ToolDefinition, ToolContext, ToolCategory


def _find_mermaid_exe() -> Path | None:
    """查找 Rust mermaid.exe: 配置 exe_path > 编译产物路径 > PATH"""
    from ..config.settings import settings

    exe_path = getattr(settings.mermaid, "exe_path", "")
    candidates = []
    if exe_path:
        candidates.append(Path(exe_path))
    candidates.append(
        Path("E:/claude carb/mermaid-to-svg/target/release/mermaid.exe")
    )
    for c in candidates:
        if c.exists():
            return c.resolve()
    # PATH 中查找
    found = shutil.which("mermaid")
    if found:
        return Path(found)
    return None


def _find_render_py() -> Path | None:
    """回落方案: 查找 Python render.py (Playwright 版)"""
    candidates = [
        Path(__file__).parent.parent.parent.parent / "mermaid-cli" / "render.py",
        Path("mermaid-cli/render.py"),
        Path("../mermaid-cli/render.py"),
    ]
    for c in candidates:
        if c.exists():
            return c.resolve()
    return None


class MermaidTool(BaseTool):
    category = ToolCategory.RENDER

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="render_mermaid",
            description="Render a Mermaid diagram to SVG. Supports flowchart, sequence, class, ER, gantt, pie, C4, mindmap, and more.",
            parameters={
                "type": "object",
                "properties": {
                    "source": {
                        "type": "string",
                        "description": "Mermaid diagram source code",
                    },
                    "theme": {
                        "type": "string",
                        "enum": ["default", "dark", "forest", "neutral"],
                        "description": "Theme for the diagram",
                    },
                    "output": {
                        "type": "string",
                        "description": "Output file path (optional). Saves SVG to this path.",
                    },
                },
                "required": ["source"],
            },
        )

    def execute(
        self, context: ToolContext,
        source: str, theme: str = "default", output: str = "", **kwargs
    ) -> str:
        # 优先 Rust exe，回落 Python render.py
        exe = _find_mermaid_exe()
        if exe is not None:
            cmd = [str(exe), "-t", theme]
            cwd = None
            engine = "rust"
        else:
            render_py = _find_render_py()
            if render_py is None:
                return (
                    "Error: neither mermaid.exe nor render.py found.\n"
                    "  Build Rust: cd E:\\claude carb\\mermaid-to-svg && cargo build --release\n"
                    "  Or install: cd E:\\claude carb\\mermaid-cli && npm install mermaid"
                )
            cmd = ["python", str(render_py), "-t", theme]
            cwd = str(render_py.parent)
            engine = "python"

        try:
            # encoding='utf-8' 必须显式指定:
            # Windows 中文系统 text=True 默认 GBK，Rust 端 read_to_string
            # 严格校验 UTF-8，GBK 字节流会直接导致渲染失败
            result = subprocess.run(
                cmd,
                input=source,
                capture_output=True,
                encoding="utf-8",
                timeout=30,
                cwd=cwd,
            )
            if result.returncode != 0:
                return f"Error rendering diagram ({engine}):\n{result.stderr[:500]}"

            svg = result.stdout

            if output:
                output_path = Path(output)
                if not output_path.is_absolute():
                    output_path = Path(context.workspace) / output
                output_path.write_text(svg, encoding="utf-8")
                return f"OK: SVG saved to {output_path} (engine={engine})"

            lines = svg.count("\n")
            return f"OK: Rendered diagram ({lines} lines, {len(svg)} bytes, engine={engine}). Use output= to save."

        except subprocess.TimeoutExpired:
            return "Error: rendering timed out (30s)"
        except Exception as e:
            return f"Error: {e}"
