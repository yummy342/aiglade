"""AgentRuntime token 用量累计 — 纯单测，不访问网络"""

from __future__ import annotations

import aiglade_core.agent.runtime as runtime_mod
from aiglade_core.agent.runtime import AgentRuntime
from aiglade_core.config.settings import settings
from aiglade_core.providers.freemodel import AIResponse
from aiglade_core.tools.registry import ToolRegistry


def test_last_total_tokens(monkeypatch):
    calls = {"n": 0}

    def fake_chat(*args, **kwargs):
        calls["n"] += 1
        return AIResponse(content="ok", usage={"total_tokens": 7})

    monkeypatch.setattr(runtime_mod, "chat", fake_chat)
    runtime = AgentRuntime(ToolRegistry(), settings=settings)

    assert runtime.process("hi") == "ok"
    assert calls["n"] == 1
    assert runtime.last_total_tokens == 7


def test_last_total_tokens_resets(monkeypatch):
    usages = iter([{"total_tokens": 5}, {"prompt_tokens": 2, "completion_tokens": 3}])

    monkeypatch.setattr(
        runtime_mod, "chat",
        lambda *a, **k: AIResponse(content="ok", usage=next(usages)),
    )
    runtime = AgentRuntime(ToolRegistry(), settings=settings)

    runtime.process("a")
    assert runtime.last_total_tokens == 5
    runtime.process("b")
    assert runtime.last_total_tokens == 5
