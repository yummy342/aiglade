"""Hook 配置 — JSON 格式定义"""

from dataclasses import dataclass, field
from enum import Enum


class HookEvent(str, Enum):
    """Hook 事件类型 — 对应 Grok Build event.rs"""
    PRE_TOOL_USE = "pre_tool_use"
    POST_TOOL_USE = "post_tool_use"
    SESSION_START = "session_start"
    SESSION_END = "session_end"


@dataclass
class HookConfig:
    """单个 Hook 的配置（对应 ~/.rd-cli/hooks/*.json）"""
    name: str
    command: str                  # 可执行命令
    events: list[str] = field(default_factory=list)   # 监听的事件类型
    matcher: str = ""             # 工具名匹配（空=所有工具）
    timeout_secs: int = 10        # 超时秒数
    enabled: bool = True

    @classmethod
    def from_dict(cls, data: dict) -> "HookConfig":
        return cls(
            name=data.get("name", "unnamed"),
            command=data.get("command", ""),
            events=data.get("events", []),
            matcher=data.get("matcher", ""),
            timeout_secs=int(data.get("timeout_secs", 10)),
            enabled=data.get("enabled", True),
        )

    def matches(self, event: str, tool_name: str = "") -> bool:
        """判断此 hook 是否匹配给定的事件+工具"""
        if not self.enabled:
            return False
        if event not in self.events:
            return False
        if self.matcher and tool_name != self.matcher:
            return False
        return True
