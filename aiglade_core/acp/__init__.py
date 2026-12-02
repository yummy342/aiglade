"""ACP 层 — 对应 Grok Build 的 xai-acp-lib

Agent Communication Protocol 薄封装。
当前 rd-cli 通过直接函数调用 (runtime.process())，ACP 为 GUI/IDE 集成预留。
"""

from .channel import AgentChannel

__all__ = ["AgentChannel"]
