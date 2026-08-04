"""Hook 调度器 — 对应 Grok Build hooks 事件分发

支持事件: pre_tool_use (可 deny)、post_tool_use、session_start、session_end
语义: fail-open（hook 失败/超时不阻塞正常操作）
"""

import json
import subprocess
from pathlib import Path

from .config import HookConfig, HookEvent


class HookDispatcher:
    """扫描 hook 目录，分发事件到匹配的 hook"""

    def __init__(self, hooks_dir: str | None = None):
        self._hooks: list[HookConfig] = []
        if hooks_dir is None:
            hooks_dir = str(Path.home() / ".rd-cli" / "hooks")
        self._hooks_dir = Path(hooks_dir)
        self._discover()

    def _discover(self) -> None:
        """扫描 hooks 目录下的 *.json 文件"""
        if not self._hooks_dir.exists():
            return
        for f in sorted(self._hooks_dir.glob("*.json")):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                cfg = HookConfig.from_dict(data)
                if cfg.command and cfg.events:
                    self._hooks.append(cfg)
            except (json.JSONDecodeError, OSError):
                pass

    def reload(self) -> None:
        self._hooks.clear()
        self._discover()

    @property
    def hook_count(self) -> int:
        return len(self._hooks)

    # ── 事件分发 ───────────────────────────────

    def dispatch_pre_tool_use(
        self, tool_name: str, tool_input: dict, session_id: str,
    ) -> bool:
        """pre_tool_use: 返回 True=允许执行, False=拒绝。
        Hook 返回 {"action":"deny",...} 时拒绝；hook 失败/超时 → fail-open (允许)。
        """
        envelope = {
            "event": HookEvent.PRE_TOOL_USE.value,
            "tool_name": tool_name,
            "tool_input": tool_input,
            "session_id": session_id,
        }
        for h in self._hooks:
            if not h.matches(HookEvent.PRE_TOOL_USE.value, tool_name):
                continue
            result = self._run_hook(h, envelope)
            if result.get("action") == "deny":
                return False
        return True

    def dispatch_post_tool_use(
        self, tool_name: str, tool_input: dict, tool_output: str, session_id: str,
    ) -> None:
        """post_tool_use: fire-and-forget（不阻塞主流程）"""
        envelope = {
            "event": HookEvent.POST_TOOL_USE.value,
            "tool_name": tool_name,
            "tool_input": tool_input,
            "tool_output": tool_output[:2000],  # 长输出截断
            "session_id": session_id,
        }
        for h in self._hooks:
            if h.matches(HookEvent.POST_TOOL_USE.value, tool_name):
                self._run_hook_async(h, envelope)

    def dispatch_session_start(self, session_id: str) -> None:
        """session_start: fire-and-forget"""
        envelope = {"event": HookEvent.SESSION_START.value, "session_id": session_id}
        for h in self._hooks:
            if h.matches(HookEvent.SESSION_START.value):
                self._run_hook_async(h, envelope)

    def dispatch_session_end(self, session_id: str) -> None:
        """session_end: fire-and-forget"""
        envelope = {"event": HookEvent.SESSION_END.value, "session_id": session_id}
        for h in self._hooks:
            if h.matches(HookEvent.SESSION_END.value):
                self._run_hook_async(h, envelope)

    # ── Hook 执行 ──────────────────────────────

    def _run_hook(self, hook: HookConfig, envelope: dict) -> dict:
        """同步执行 hook，阻塞等待结果。超时或失败返回空 dict (fail-open)"""
        try:
            r = subprocess.run(
                hook.command,
                shell=True,
                input=json.dumps(envelope, ensure_ascii=False),
                capture_output=True, encoding="utf-8",
                timeout=hook.timeout_secs,
            )
            if r.returncode != 0 or not r.stdout.strip():
                return {}  # fail-open: hook 出错 = 不干预
            return json.loads(r.stdout)
        except (subprocess.TimeoutExpired, json.JSONDecodeError, OSError):
            return {}  # fail-open

    def _run_hook_async(self, hook: HookConfig, envelope: dict) -> None:
        """异步执行 hook (fire-and-forget)，不等待结果。
        通过 stdin 传入 envelope JSON，关闭后子进程可自行处理并退出。"""
        try:
            proc = subprocess.Popen(
                hook.command,
                shell=True,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            # 写入事件 JSON 并关闭 stdin，子进程可读取并自行退出
            try:
                data = json.dumps(envelope, ensure_ascii=False).encode("utf-8")
                proc.stdin.write(data)
                proc.stdin.close()
            except (BrokenPipeError, OSError):
                pass  # 子进程已退出或不需要 stdin
        except OSError:
            pass  # fail-open: hook 启动失败不阻塞主流程
