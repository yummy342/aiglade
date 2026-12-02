"""Hooks 层 — 对应 Grok Build 的 xai-grok-hooks"""

from .dispatcher import HookDispatcher, HookEvent

__all__ = ["HookDispatcher", "HookEvent"]
