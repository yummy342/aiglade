"""记忆系统 — Grok Build Memory 层的 Python 简化实现

文件式存储（对应 xai-grok-memory 的 markdown 存储设计）:
  ~/.rd-cli/memory/MEMORY.md                       长期记忆（/remember 追加）
  ~/.rd-cli/memory/sessions/YYYY-MM-DD-HHMM-{slug}.md  会话转录（退出自动保存）

项目标识: hashlib.blake2b(workspace, digest_size=8)
  （Grok Build 用 blake3，Python stdlib 无 blake3，blake2b 等效替代）
mc-shared 同步: curl 异步容错，3s 超时，失败静默。
"""

import hashlib
import re
import subprocess
from datetime import datetime
from pathlib import Path

from ..providers import http
from ..providers.freemodel import _get_api_config
from ..config.settings import settings as global_settings
from ..security import redact as _redact

_MCSHARED_BASE = "https://model.leyijian.com/mc-shared/api/projects"


def _make_slug(text: str, max_len: int = 24) -> str:
    """从文本生成文件名安全的 slug（保留中英文与数字）"""
    s = re.sub(r"[^\w一-鿿-]+", "-", text.strip())[:max_len].strip("-")
    return s or "session"


class MemoryStore:
    """文件式记忆存储"""

    def __init__(self, config, workspace: str):
        self.config = config
        self.workspace = workspace
        self.workspace_id = hashlib.blake2b(
            workspace.encode("utf-8"), digest_size=8
        ).hexdigest()
        self._project: str = ""  # P0-1: 当前项目，空 = 默认 "rd-cli"

        base = config.dir or str(Path.home() / ".rd-cli" / "memory")
        self.base_dir = Path(base)
        self.memory_file = self.base_dir / "MEMORY.md"
        self.sessions_dir = self.base_dir / "sessions"

    @property
    def project(self) -> str:
        """当前项目名，默认 'rd-cli'"""
        return self._project or "rd-cli"

    @project.setter
    def project(self, value: str) -> None:
        self._project = value

    @property
    def _mcshared_url(self) -> str:
        """动态 mc-shared URL，按当前项目"""
        return f"{_MCSHARED_BASE}/{self.project}/knowledge/track"

    def _ensure_dirs(self) -> None:
        self.sessions_dir.mkdir(parents=True, exist_ok=True)

    # ── remember / recall ──────────────────────────────────

    def remember(self, text: str) -> str:
        """追加一条记忆到 MEMORY.md，返回写入的行"""
        self._ensure_dirs()
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        line = (
            f"- [{stamp}] [ws:{self.workspace_id}] "
            f"[project:{self.project}] {text.strip()}"
        )
        with open(self.memory_file, "a", encoding="utf-8") as f:
            if self.memory_file.stat().st_size == 0:
                f.write("# rd-cli Memory\n\n")
            f.write(line + "\n")
        return line

    def recall(self, query: str, limit: int = 10, project_filter: bool = True) -> list[str]:
        """关键词搜索 MEMORY.md + 会话日志（大小写不敏感，任一关键词命中）
        project_filter=True 时仅返回当前项目的记忆"""
        words = [w.lower() for w in query.split() if w.strip()]
        if not words:
            return []
        hits: list[str] = []
        project_tag = f"[project:{self.project}]" if project_filter else None
        files: list[Path] = []
        if self.memory_file.exists():
            files.append(self.memory_file)
        if self.sessions_dir.exists():
            files.extend(sorted(self.sessions_dir.glob("*.md"), reverse=True))
        for f in files:
            try:
                text = f.read_text(encoding="utf-8")
            except OSError:
                continue
            for line in text.splitlines():
                low = line.lower()
                if any(w in low for w in words):
                    if project_tag and project_tag not in line:
                        continue
                    hits.append(f"[{f.name}] {line.strip()}")
                    if len(hits) >= limit:
                        return hits
        return hits

    # ── session log ────────────────────────────────────────

    def save_session_log(self, messages) -> Path | None:
        """保存会话转录为 markdown。messages: list[Message]（duck typing）"""
        # 过滤出有实际内容的消息
        meaningful = [
            m for m in messages
            if (getattr(m, "content", "") or getattr(m, "tool_result", None))
        ]
        if not meaningful:
            return None

        self._ensure_dirs()
        now = datetime.now()
        first_user = next(
            (m.content for m in meaningful if getattr(m.role, "value", "") == "user"),
            "session",
        )
        slug = _make_slug(first_user)
        path = self.sessions_dir / f"{now:%Y-%m-%d-%H%M}-{slug}.md"

        lines = [
            f"# Session {now:%Y-%m-%d %H:%M}",
            f"workspace: {self.workspace} (ws:{self.workspace_id})",
            f"project: {self.project}",
            "",
        ]
        for m in meaningful:
            role = getattr(m.role, "value", str(m.role))
            tr = getattr(m, "tool_result", None)
            if tr is not None:
                lines.append(f"## tool:{tr.name}")
                lines.append("```")
                lines.append((tr.output or "")[:500])
                lines.append("```")
            else:
                lines.append(f"## {role}")
                lines.append(m.content)
            lines.append("")
        path.write_text("\n".join(lines), encoding="utf-8")
        return path

    # ── mc-shared 同步 ─────────────────────────────────────

    def sync_mcshared(self, description: str, outcome: str = "done") -> None:
        """Fire-and-forget 同步到 mc-shared 知识图谱（不阻塞主流程）"""
        if not getattr(self.config, "sync_mcshared", False):
            return
        if not http.have_curl():
            return
        key, _ = _get_api_config(global_settings)
        safe_desc = _redact(description)  # 外发前必须先脱敏，防密钥泄露
        try:
            subprocess.Popen(
                [
                    "curl", "-s", "--max-time", "3", "-G", "-X", "POST",
                    self._mcshared_url,
                    "--data-urlencode", f"key={key}",
                    "--data-urlencode", f"description={safe_desc}",
                    "--data-urlencode", f"outcome={outcome}",
                ],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass  # 同步失败不阻塞主流程
