"""人工审核状态机 — W3: approve/reject/modify/resume

参照 IMPLEMENTATION.md §6:
  审核触发条件:
    1. send_email 工具调用前（外部写操作）
    2. Agent 主动设置 quality.needs_review=true
    3. 连续 2 次 Retry 后仍失败

状态转换:
  RUNNING → PAUSED (需审核)
  PAUSED → RUNNING (approved/modified)
  PAUSED → FAILED (rejected)
  RUNNING → COMPLETED (全部完成)
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from enum import Enum
from typing import Any

from .checkpoint import PipelineState, CheckpointManager

logger = logging.getLogger("Review")
CST = timezone(timedelta(hours=8))


class ReviewAction(str, Enum):
    APPROVE = "approve"    # 批准，继续下一步
    REJECT = "reject"      # 拒绝，终止 Pipeline
    MODIFY = "modify"      # 修改后重试当前 step


class ReviewTrigger(str, Enum):
    EXTERNAL_WRITE = "external_write"    # send_email 等外部写操作
    AGENT_REQUEST = "agent_request"       # Agent 主动 needs_review
    CONSECUTIVE_RETRY = "consecutive_retry"  # 连续重试失败
    QUALITY_LOW = "quality_low"          # 质量分低于阈值
    MANUAL = "manual"                    # 手动挂起


@dataclass
class ReviewRequest:
    """审核请求"""
    run_id: str
    step_id: str
    agent_id: str
    trigger: ReviewTrigger
    reason: str = ""
    context: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""
    resolved_at: str = ""
    action: ReviewAction | None = None
    comment: str = ""


class ReviewManager:
    """人工审核管理器

    用法:
        rm = ReviewManager(checkpoint_mgr)
        rm.request_review(run_id, step_id, agent_id, ReviewTrigger.EXTERNAL_WRITE, "发送邮件前需确认")
        # ... 用户操作 ...
        rm.approve(run_id, "looks good")
    """

    def __init__(self, checkpoint_mgr: CheckpointManager):
        self.checkpoint = checkpoint_mgr
        self._pending: dict[str, ReviewRequest] = {}  # run_id → pending review

    # ── 审核请求 ──

    def request_review(
        self,
        run_id: str,
        step_id: str,
        agent_id: str,
        trigger: ReviewTrigger,
        reason: str = "",
        context: dict | None = None,
    ) -> ReviewRequest:
        """创建审核请求，挂起 Pipeline"""
        req = ReviewRequest(
            run_id=run_id,
            step_id=step_id,
            agent_id=agent_id,
            trigger=trigger,
            reason=reason,
            context=context or {},
            created_at=datetime.now(CST).isoformat(),
        )
        self._pending[run_id] = req

        # 更新 checkpoint 状态为 PAUSED
        self.checkpoint.update_state(run_id, PipelineState.PAUSED, error=reason)

        logger.info(f"Review requested: {run_id}/{step_id} ({trigger.value}) — {reason}")
        return req

    def should_pause(self, step_result, step_id: str) -> tuple[bool, str]:
        """检查是否应该挂起等待审核

        Args:
            step_result: StepResult from PipelineAgent
            step_id: current step ID

        Returns:
            (should_pause, reason)
        """
        msg = step_result.message
        if msg is None:
            return False, ""

        # 1. Agent 主动请求审核
        if msg.instruct.quality.get("needs_review"):
            return True, f"Agent '{step_result.agent_id}' requested review"

        # 2. 质量分过低
        score = msg.instruct.quality.get("self_score", 1.0)
        if score < 0.6:
            return True, f"Quality score {score} below threshold (0.6)"

        # 3. 连续重试失败
        if step_result.retries >= 2:
            return True, f"Step failed after {step_result.retries} retries"

        return False, ""

    # ── 审核动作 ──

    def approve(self, run_id: str, comment: str = "") -> ReviewRequest | None:
        """批准：继续下一步"""
        return self._resolve(run_id, ReviewAction.APPROVE, comment)

    def reject(self, run_id: str, comment: str = "") -> ReviewRequest | None:
        """拒绝：终止 Pipeline"""
        req = self._resolve(run_id, ReviewAction.REJECT, comment)
        if req:
            self.checkpoint.update_state(run_id, PipelineState.FAILED,
                error=f"Rejected: {comment}")
        return req

    def modify(self, run_id: str, comment: str = "") -> ReviewRequest | None:
        """修改后重试：重置当前 step，继续 RUNNING"""
        req = self._resolve(run_id, ReviewAction.MODIFY, comment)
        if req:
            # 回退一个 step（从 completed_step_ids 中移除当前 step）
            data = self.checkpoint.load(run_id)
            if data and data.completed_step_ids:
                # 移除最后一个完成的 step（即当前需要重试的 step）
                rolled_back = data.completed_step_ids[:-1]
                last_idx = max(0, data.current_step_index - 1)
                self.checkpoint.save(
                    run_id=run_id,
                    current_step_index=last_idx,
                    total_steps=data.total_steps,
                    last_message=None,
                    pipeline_id=data.pipeline_id,
                    state=PipelineState.RUNNING,
                    completed_step_ids=rolled_back,
                )
            else:
                self.checkpoint.update_state(run_id, PipelineState.RUNNING)
        return req

    def _resolve(
        self,
        run_id: str,
        action: ReviewAction,
        comment: str = "",
    ) -> ReviewRequest | None:
        """执行审核"""
        req = self._pending.pop(run_id, None)
        if req is None:
            logger.warning(f"No pending review for {run_id}")
            return None

        req.action = action
        req.comment = comment
        req.resolved_at = datetime.now(CST).isoformat()

        logger.info(f"Review resolved: {run_id} → {action.value} ({comment})")
        return req

    # ── 查询 ──

    @property
    def pending_reviews(self) -> list[ReviewRequest]:
        return list(self._pending.values())

    def get_pending(self, run_id: str) -> ReviewRequest | None:
        return self._pending.get(run_id)

    def has_pending(self, run_id: str) -> bool:
        return run_id in self._pending
