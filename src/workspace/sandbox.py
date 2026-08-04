"""工作区沙盒 — Grok Build Workspace 权限模型的 Python 实现

集中管理路径安全：允许/拒绝规则、路径遍历检测、Windows 大小写兼容。
"""

import os
from enum import Enum
from pathlib import Path


class PermissionMode(Enum):
    ALLOW = "allow"
    DENY = "deny"
    ASK = "ask"  # 预留：交互式询问


class PermissionDecision:
    """权限检查结果"""
    def __init__(self, allowed: bool, reason: str = ""):
        self.allowed = allowed
        self.reason = reason


class PermissionManager:
    """工作区权限管理器

    用法:
        pm = PermissionManager(
            allowed_paths=["E:/wiki", "E:/claude carb"],
            workspace="E:/claude carb/rd-cli",
        )
        decision = pm.check_read(Path("E:/wiki/doc.md"))
        if not decision.allowed:
            return f"Access denied: {decision.reason}"
    """

    def __init__(self, allowed_paths: list[str] | None = None, workspace: str = "."):
        resolved = Path(workspace).resolve()
        self._workspace = resolved
        # 规范化所有路径（Windows 大小写不敏感 + 展开符号链接）
        self._allowed: list[Path] = [resolved]
        for p in (allowed_paths or []):
            try:
                rp = Path(p).resolve()
                self._allowed.append(rp)
            except OSError:
                pass  # 路径不存在则跳过（允许不存在，后续创建后再加）

    def check_read(self, path: Path) -> PermissionDecision:
        return self._check(path, "read")

    def check_write(self, path: Path) -> PermissionDecision:
        return self._check(path, "write")

    def check_execute(self, path: Path) -> PermissionDecision:
        return self._check(path, "execute")

    def _check(self, path: Path, operation: str) -> PermissionDecision:
        """核心路径安全校验"""
        # 1. 路径遍历检测（拒绝 ../ 类攻击，resolve 会把 .. 展开但攻击者可能用符号链接绕过）
        raw = str(path)
        if ".." in raw.split(os.sep):
            return PermissionDecision(False, f"path traversal detected: {raw}")

        # 2. 展开为绝对路径
        try:
            resolved = path.resolve()
        except OSError:
            return PermissionDecision(False, f"cannot resolve path: {path}")

        # 3. 检查是否在允许范围内（Windows 大小写不敏感比较）
        for allowed in self._allowed:
            if self._is_subpath(resolved, allowed):
                return PermissionDecision(True, "ok")

        return PermissionDecision(
            False,
            f"access denied for path '{path}' (outside allowed workspace)",
        )

    @staticmethod
    def _is_subpath(child: Path, parent: Path) -> bool:
        """判断 child 是否在 parent 的子树内（Windows 大小写不敏感）"""
        # os.path.normcase 处理大小写、os.path.commonpath 处理层级
        try:
            nc = os.path.normcase(str(child))
            np = os.path.normcase(str(parent))
            # commonpath 提取公共前缀
            common = os.path.commonpath([nc, np])
            return common == np
        except (ValueError, OSError):
            return False
