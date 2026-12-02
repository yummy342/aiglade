"""Pipeline 熔断保护 — Token 预算 + 步数/轮次/重试上限

参照 IMPLEMENTATION.md §4.3:
  任一超限 → 强制终止 + 通知用户
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Callable


class GuardStatus(Enum):
    OK = "ok"
    WARN = "warn"        # 接近上限
    TERMINATED = "terminated"  # 已超限


@dataclass
class GuardEvent:
    """熔断事件"""
    status: GuardStatus
    reason: str = ""
    limit: str = ""       # 哪个限制被触发
    current: float = 0.0  # 当前值
    threshold: float = 0.0  # 阈值


@dataclass
class PipelineGuard:
    """Pipeline 熔断保护

    用法:
        guard = PipelineGuard(max_token_budget=100_000)
        guard.check_token(50000)  # → GuardEvent(status=OK)
        guard.check_step(10)      # → GuardEvent(status=WARN, 接近上限)
    """

    max_token_budget: int = 100_000       # 全局 Token 上限
    max_tool_rounds: int = 5              # 单步工具调用上限
    max_pipeline_steps: int = 10          # Pipeline 总步数上限
    max_retries_per_step: int = 3         # 单步重试上限

    # 告警阈值（触发 WARN 但不终止）
    warn_token_ratio: float = 0.80        # Token 用量 80% 告警
    warn_step_ratio: float = 0.80         # 步数 80% 告警

    # 内部计数器
    _total_tokens: int = field(default=0, init=False, repr=False)
    _total_steps: int = field(default=0, init=False, repr=False)
    _terminated: bool = field(default=False, init=False, repr=False)

    # 可选回调（熔断时通知）
    on_terminate: Callable[[GuardEvent], None] | None = field(
        default=None, init=False, repr=False,
    )

    # ── Token 检查 ──

    def check_token(self, tokens_used: int) -> GuardEvent:
        """检查 Token 用量"""
        self._total_tokens += tokens_used
        ratio = self._total_tokens / self.max_token_budget

        if self._total_tokens >= self.max_token_budget:
            self._terminated = True
            evt = GuardEvent(
                status=GuardStatus.TERMINATED,
                reason=f"Token 预算耗尽: {self._total_tokens}/{self.max_token_budget}",
                limit="max_token_budget",
                current=self._total_tokens,
                threshold=self.max_token_budget,
            )
            if self.on_terminate:
                self.on_terminate(evt)
            return evt

        if ratio >= self.warn_token_ratio:
            return GuardEvent(
                status=GuardStatus.WARN,
                reason=f"Token 用量 {ratio:.0%}，接近上限",
                limit="warn_token_ratio",
                current=ratio,
                threshold=self.warn_token_ratio,
            )

        return GuardEvent(status=GuardStatus.OK)

    # ── 步数检查 ──

    def check_step(self, current_step: int) -> GuardEvent:
        """检查 Pipeline 步数"""
        self._total_steps = current_step
        ratio = current_step / self.max_pipeline_steps

        if current_step >= self.max_pipeline_steps:
            self._terminated = True
            evt = GuardEvent(
                status=GuardStatus.TERMINATED,
                reason=f"Pipeline 步数超限: {current_step}/{self.max_pipeline_steps}",
                limit="max_pipeline_steps",
                current=current_step,
                threshold=self.max_pipeline_steps,
            )
            if self.on_terminate:
                self.on_terminate(evt)
            return evt

        if ratio >= self.warn_step_ratio:
            return GuardEvent(
                status=GuardStatus.WARN,
                reason=f"Pipeline 步数 {ratio:.0%}，接近上限",
                limit="warn_step_ratio",
                current=ratio,
                threshold=self.warn_step_ratio,
            )

        return GuardEvent(status=GuardStatus.OK)

    # ── 工具调用轮次 ──

    def check_tool_rounds(self, round_num: int) -> GuardEvent:
        """检查单步工具调用轮次"""
        if round_num >= self.max_tool_rounds:
            return GuardEvent(
                status=GuardStatus.TERMINATED,
                reason=f"工具调用轮次超限: {round_num}/{self.max_tool_rounds}",
                limit="max_tool_rounds",
                current=round_num,
                threshold=self.max_tool_rounds,
            )
        return GuardEvent(status=GuardStatus.OK)

    # ── 重试次数 ──

    def check_retry(self, retry_num: int) -> GuardEvent:
        """检查单步重试次数"""
        if retry_num >= self.max_retries_per_step:
            return GuardEvent(
                status=GuardStatus.TERMINATED,
                reason=f"重试次数超限: {retry_num}/{self.max_retries_per_step}",
                limit="max_retries_per_step",
                current=retry_num,
                threshold=self.max_retries_per_step,
            )
        return GuardEvent(status=GuardStatus.OK)

    # ── 综合检查 ──

    def is_terminated(self) -> bool:
        """是否已被终止"""
        return self._terminated

    def reset(self) -> None:
        """重置计数器（新 run）"""
        self._total_tokens = 0
        self._total_steps = 0
        self._terminated = False

    @property
    def summary(self) -> dict:
        """当前状态摘要"""
        return {
            "tokens": f"{self._total_tokens}/{self.max_token_budget}",
            "steps": f"{self._total_steps}/{self.max_pipeline_steps}",
            "terminated": self._terminated,
        }
