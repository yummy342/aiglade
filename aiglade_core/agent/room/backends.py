"""Room CLI 后端 — runner 的可切换执行器

由 agents.launch.host 选择：

    host = "room-runner"   → RuntimeBackend（默认，aiglade AgentRuntime）
    host = "sub-cli"       → SubCliBackend（每条消息拉起外部 CLI）

sub-cli 的 launch 结构：

    {
      "host": "sub-cli",
      "cmd": "python",                      # 或 ["python", "-u"]
      "args": ["agents/hermes/cli.py", "-q"],
      "input": "argv",                      # argv  = 消息作为最后一个参数
                                            # json  = 追加 {"input": 消息} 的 JSON 参数
                                            # stdin = 消息写入子进程 stdin（默认）
      "timeout": 120
    }
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Protocol

from .models import Agent

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _expand(value: str) -> str:
    """展开 {project} / {workspace}，让 sub-cli 配置不依赖 cwd。"""
    return (
        value.replace("{project}", str(PROJECT_ROOT))
        .replace("{workspace}", os.getcwd())
    )


class Backend(Protocol):
    def respond(self, text: str) -> str:
        ...


class RuntimeBackend:
    """默认后端：进程内 AgentRuntime。"""

    def __init__(
        self,
        agent_id: str,
        name: str,
        extra_tools: list | None = None,
        system_prompt: str | None = None,
    ):
        self.agent_id = agent_id
        self.name = name
        self.extra_tools = list(extra_tools or [])
        self.system_prompt = system_prompt
        self._runtime = None

    def _get_runtime(self):
        if self._runtime is None:
            from aiglade_core.__main__ import create_runtime

            runtime = create_runtime()
            for tool in self.extra_tools:
                runtime.registry.register(tool)
            runtime.set_system_prompt(
                self.system_prompt
                or f"你是 Aiglade Room 中的 CLI agent「{self.name}」"
                   f"（agent={self.agent_id}）。回答简洁，只说结论和必要步骤。"
            )
            self._runtime = runtime
        return self._runtime

    def respond(self, text: str) -> str:
        return self._get_runtime().process(text)

    @property
    def token_used(self) -> int:
        """最近一次 respond 消耗的 token（sub-cli 后端没有）。"""
        return int(getattr(self._runtime, "last_total_tokens", 0) or 0)


class SubCliBackend:
    """每条消息拉起一个外部 CLI 进程，stdout 即回复。"""

    def __init__(self, name: str, launch: dict):
        self.name = name
        cmd = launch.get("cmd")
        args = launch.get("args") or []
        if isinstance(cmd, str):
            base = [cmd]
        elif isinstance(cmd, (list, tuple)):
            base = [str(x) for x in cmd]
        else:
            base = []
        if not base:
            raise ValueError(f"sub-cli agent {name!r} missing launch.cmd")
        if not isinstance(args, (list, tuple)):
            raise ValueError(f"sub-cli agent {name!r} launch.args must be a list")

        self.command = [_expand(str(a)) for a in base + list(args)]
        self.input_mode = launch.get("input", "stdin")
        if self.input_mode not in ("stdin", "argv", "json"):
            raise ValueError(
                f"sub-cli agent {name!r} invalid input mode: {self.input_mode!r}"
            )
        self.timeout = float(launch.get("timeout", 120))

    def respond(self, text: str) -> str:
        if self.input_mode == "argv":
            command, stdin = self.command + [text], None
        elif self.input_mode == "json":
            command = self.command + [
                json.dumps({"input": text}, ensure_ascii=False),
            ]
            stdin = None
        else:
            command, stdin = self.command, text

        result = subprocess.run(
            command,
            input=stdin,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=self.timeout,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()[:500]
            raise RuntimeError(
                f"{self.name} exited {result.returncode}: {detail}"
            )
        return (result.stdout or "").strip() or "(empty response)"


def make_backend(agent: Agent, **runtime_kwargs) -> Backend:
    """按 agent.launch.host 选择后端。runtime_kwargs 只传给 RuntimeBackend。"""
    launch = agent.launch or {}
    host = launch.get("host", "room-runner")
    if host == "sub-cli":
        return SubCliBackend(agent.name, launch)
    return RuntimeBackend(agent.id, agent.name, **runtime_kwargs)
