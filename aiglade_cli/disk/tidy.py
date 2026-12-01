"""磁盘清理：只处理明确的临时/缓存，移动而非直接删除。"""

from __future__ import annotations

import fnmatch
import json
import os
import shutil
import time
import uuid
from pathlib import Path

TRASH_DIR = ".aiglade_trash"
EXCLUDE_DIRS = {".git", TRASH_DIR}
CACHE_DIRS = {
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".cache",
}
TEMP_PATTERNS = (
    "*.tmp", "*.temp", "*.bak", "*.old", "*~", "~$*",
    ".DS_Store", "Thumbs.db", "*.swp", "*.swo",
)


def _dir_size(path: Path) -> int:
    total = 0
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def find_candidates(
    root: Path,
    categories: tuple[str, ...] = ("temp", "cache"),
) -> list[dict]:
    """只读查找候选，返回 [{category, kind, path, size}]。"""
    root = Path(root)
    found: list[dict] = []
    stack = [root]

    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name in EXCLUDE_DIRS:
                                continue
                            if "cache" in categories and entry.name in CACHE_DIRS:
                                path = Path(entry.path)
                                found.append({
                                    "category": "cache",
                                    "kind": "dir",
                                    "path": str(path),
                                    "size": _dir_size(path),
                                })
                                continue
                            stack.append(Path(entry.path))
                            continue
                        if "temp" not in categories:
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                        if any(fnmatch.fnmatch(entry.name, p)
                               for p in TEMP_PATTERNS):
                            found.append({
                                "category": "temp",
                                "kind": "file",
                                "path": entry.path,
                                "size": entry.stat(
                                    follow_symlinks=False,
                                ).st_size,
                            })
                    except OSError:
                        continue
        except OSError:
            continue

    found.sort(key=lambda item: item["size"], reverse=True)
    return found


def apply_candidates(
    root: Path,
    candidates: list[dict],
) -> dict:
    """移动到 root/.aiglade_trash/<timestamp>/，写 manifest。"""
    root = Path(root).resolve()
    stamp = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    trash = root / TRASH_DIR / stamp
    trash.mkdir(parents=True, exist_ok=True)

    moved = []
    errors = []
    for item in candidates:
        src = Path(item["path"]).resolve()
        try:
            rel = src.relative_to(root)
        except ValueError:
            errors.append({"path": str(src), "error": "outside root"})
            continue
        dest = trash / rel
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
            moved.append({
                "original": str(src),
                "trashed": str(dest.resolve()),
                "size": item["size"],
                "category": item["category"],
            })
        except OSError as exc:
            errors.append({"path": str(src), "error": str(exc)})

    manifest = {
        "root": str(root),
        "created_at": stamp,
        "moved": moved,
        "errors": errors,
        "reclaimed": sum(item["size"] for item in moved),
    }
    manifest_path = trash / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return {"trash": str(trash), "manifest": str(manifest_path), **manifest}


def purge(trash_dir: Path, dry_run: bool = False) -> dict:
    """永久删除一个隔离目录；只接受 <root>/.aiglade_trash/<ts> 结构。"""
    trash_dir = Path(trash_dir).resolve()
    if trash_dir.parent.name != TRASH_DIR:
        raise ValueError("not an aiglade quarantine directory")
    manifest = trash_dir / "manifest.json"
    if not manifest.exists():
        raise ValueError("manifest.json missing")
    files = 0
    total = 0
    for path in trash_dir.rglob("*"):
        try:
            if path.is_file():
                files += 1
                total += path.stat().st_size
        except OSError:
            continue
    if not dry_run:
        shutil.rmtree(trash_dir)
    return {
        "purged": str(trash_dir),
        "files": files,
        "size": total,
        "dry_run": dry_run,
    }


def restore(manifest_path: Path) -> dict:
    """按 manifest 把文件移回原位；原位置已有文件则跳过。"""
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("invalid manifest")
    root = Path(manifest.get("root") or "").resolve()
    restored = []
    skipped = []
    for item in manifest.get("moved", []):
        try:
            src = Path(item["trashed"]).resolve()
            dest = Path(item["original"]).resolve()
        except (KeyError, TypeError) as exc:
            skipped.append({"path": str(item), "reason": str(exc)})
            continue
        try:
            dest.relative_to(root)
        except ValueError:
            skipped.append({"path": str(dest), "reason": "outside root"})
            continue
        if not src.exists():
            skipped.append({"path": str(src), "reason": "missing"})
            continue
        if dest.exists():
            skipped.append({"path": str(dest), "reason": "exists"})
            continue
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
            restored.append(str(dest))
        except OSError as exc:
            skipped.append({"path": str(src), "reason": str(exc)})
    return {"restored": restored, "skipped": skipped}
