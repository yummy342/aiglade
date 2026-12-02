"""Pipeline 检查点 — 断点续传支持

W2: 每个 step 完成后保存状态，支持从中断处恢复。
MetaGPT 兼容: state + latest_observed_msg 双字段。

用法:
    ckpt = CheckpointManager(workspace_mgr)
    ckpt.save(run_id, step_index, last_message, state="running")
    state = ckpt.load(run_id)
    if state and state.can_resume:
        executor.resume_from(state)
"""

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from pathlib import Path
from enum import Enum

from .message import PipelineMessage
from .workspace import WorkspaceManager

logger = logging.getLogger("Checkpoint")

CST = timezone(timedelta(hours=8))


class PipelineState(str, Enum):
    RUNNING = "running"
    PAUSED = "paused"       # 等待人工审核
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass
class CheckpointData:
    """检查点数据 — 对应 MetaGPT 的 State + latest_observed_msg"""
    run_id: str
    pipeline_id: str = ""
    current_step_index: int = 0
    total_steps: int = 0
    completed_step_ids: list[str] = field(default_factory=list)
    state: PipelineState = PipelineState.RUNNING

    # 双字段恢复（MetaGPT 兼容）
    last_message_json: str = ""          # serialized PipelineMessage
    latest_observed_msg_json: str = ""   # 最后一条外部消息

    # 元数据
    created_at: str = ""
    updated_at: str = ""
    error: str = ""

    @property
    def can_resume(self) -> bool:
        """是否可以恢复"""
        return self.state in (PipelineState.RUNNING, PipelineState.PAUSED)

    @property
    def next_step_index(self) -> int:
        """下一个待执行的 step 索引"""
        return len(self.completed_step_ids)


class CheckpointManager:
    """检查点管理器

    每个 run 的检查点保存在 pipeline/{run_id}/checkpoint.json
    """

    def __init__(self, workspace_mgr: WorkspaceManager | None = None):
        self.workspace_mgr = workspace_mgr or WorkspaceManager()

    def _checkpoint_path(self, run_id: str) -> Path:
        """获取检查点文件路径"""
        run_dir = self.workspace_mgr.base_dir / run_id
        return run_dir / "checkpoint.json"

    def save(
        self,
        run_id: str,
        current_step_index: int,
        total_steps: int,
        last_message: PipelineMessage | None,
        pipeline_id: str = "",
        state: PipelineState = PipelineState.RUNNING,
        error: str = "",
        completed_step_ids: list[str] | None = None,
    ) -> CheckpointData:
        """保存检查点"""
        now = datetime.now(CST).isoformat()

        # 保留首次创建时间（如果已有检查点）
        existing = self.load(run_id)
        created_at = existing.created_at if existing else now

        data = CheckpointData(
            run_id=run_id,
            pipeline_id=pipeline_id,
            current_step_index=current_step_index,
            total_steps=total_steps,
            completed_step_ids=completed_step_ids or [],
            state=state,
            last_message_json=last_message.model_dump_json() if last_message else "",
            latest_observed_msg_json="",
            created_at=created_at,
            updated_at=now,
            error=error,
        )

        ckpt_path = self._checkpoint_path(run_id)
        ckpt_path.parent.mkdir(parents=True, exist_ok=True)

        ckpt_path.write_text(
            json.dumps(self._serialize(data), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        logger.info(f"Checkpoint saved: {run_id} step {current_step_index}/{total_steps} ({state.value})")
        return data

    def load(self, run_id: str) -> CheckpointData | None:
        """加载检查点"""
        ckpt_path = self._checkpoint_path(run_id)
        if not ckpt_path.exists():
            return None

        try:
            raw = json.loads(ckpt_path.read_text(encoding="utf-8"))
            return self._deserialize(raw)
        except (json.JSONDecodeError, KeyError) as e:
            logger.warning(f"Failed to load checkpoint {run_id}: {e}")
            return None

    def update_state(
        self,
        run_id: str,
        state: PipelineState,
        error: str = "",
    ) -> CheckpointData | None:
        """更新检查点状态（不改变 step 进度）"""
        data = self.load(run_id)
        if data is None:
            return None

        data.state = state
        data.error = error
        data.updated_at = datetime.now(CST).isoformat()

        ckpt_path = self._checkpoint_path(run_id)
        ckpt_path.write_text(
            json.dumps(self._serialize(data), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return data

    def delete(self, run_id: str) -> bool:
        """删除检查点（Pipeline 完成后）"""
        ckpt_path = self._checkpoint_path(run_id)
        if ckpt_path.exists():
            ckpt_path.unlink()
            logger.debug(f"Checkpoint deleted: {run_id}")
            return True
        return False

    def list_runs(self) -> list[str]:
        """列出所有有检查点的 run"""
        runs = []
        base = self.workspace_mgr.base_dir
        if base.exists():
            for run_dir in base.iterdir():
                if run_dir.is_dir() and (run_dir / "checkpoint.json").exists():
                    runs.append(run_dir.name)
        return sorted(runs)

    def list_resumable(self) -> list[CheckpointData]:
        """列出可恢复的运行"""
        resumable = []
        for run_id in self.list_runs():
            data = self.load(run_id)
            if data and data.can_resume:
                resumable.append(data)
        return resumable

    # ── 序列化 ──

    def _serialize(self, data: CheckpointData) -> dict:
        return {
            "run_id": data.run_id,
            "pipeline_id": data.pipeline_id,
            "current_step_index": data.current_step_index,
            "total_steps": data.total_steps,
            "completed_step_ids": data.completed_step_ids,
            "state": data.state.value,
            "last_message_json": data.last_message_json,
            "latest_observed_msg_json": data.latest_observed_msg_json,
            "created_at": data.created_at,
            "updated_at": data.updated_at,
            "error": data.error,
        }

    def _deserialize(self, raw: dict) -> CheckpointData:
        return CheckpointData(
            run_id=raw.get("run_id", ""),
            pipeline_id=raw.get("pipeline_id", ""),
            current_step_index=raw.get("current_step_index", 0),
            total_steps=raw.get("total_steps", 0),
            completed_step_ids=raw.get("completed_step_ids", []),
            state=PipelineState(raw.get("state", "running")),
            last_message_json=raw.get("last_message_json", ""),
            latest_observed_msg_json=raw.get("latest_observed_msg_json", ""),
            created_at=raw.get("created_at", ""),
            updated_at=raw.get("updated_at", ""),
            error=raw.get("error", ""),
        )
