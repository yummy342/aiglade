"""Pipeline Workspace 管理 — 运行时目录隔离"""

import uuid
from datetime import datetime
from pathlib import Path


class WorkspaceManager:
    """Pipeline 工作区管理器

    为每个 run 创建独立子目录，隔离不同 step 的文件产出。
    """

    def __init__(self, base_dir: str = "pipeline"):
        self.base_dir = Path(base_dir).resolve()
        self.base_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def generate_run_id() -> str:
        """生成唯一 run_id: run_YYYYMMDD_HHMMSS_xxxxxx"""
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        random_suffix = uuid.uuid4().hex[:6]
        return f"run_{timestamp}_{random_suffix}"

    def create_run(self, run_id: str | None = None) -> Path:
        """创建 pipeline/{run_id}/ 目录"""
        if run_id is None:
            run_id = self.generate_run_id()
        run_dir = self.base_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        return run_dir

    def create_step(self, run_id: str, step_id: str) -> Path:
        """创建 pipeline/{run_id}/{step_id}/ 目录"""
        step_dir = self.base_dir / run_id / step_id
        step_dir.mkdir(parents=True, exist_ok=True)
        return step_dir

    def get_step_dir(self, run_id: str, step_id: str) -> Path:
        """获取已存在的 step 目录路径"""
        return self.base_dir / run_id / step_id
