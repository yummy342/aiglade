"""只读磁盘扫描：体积、类型分布、大文件、重复文件。"""

from __future__ import annotations

import hashlib
import heapq
import os
from collections import defaultdict
from pathlib import Path


def human_size(num: float) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    value = float(num)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} TB"


def _hash_file(path: Path, limit: int = 200 * 1024 * 1024) -> str:
    digest = hashlib.sha256()
    read = 0
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            read += len(chunk)
            if read > limit:
                return ""
            digest.update(chunk)
    return digest.hexdigest()


def scan_tree(root: Path, top: int = 10) -> dict:
    """遍历 root，返回统计结果；不修改任何文件。"""
    root = Path(root)
    if not root.exists():
        raise FileNotFoundError(str(root))

    top = max(0, int(top))
    total_size = 0
    file_count = 0
    dir_count = 0
    by_ext: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    # 只保留 top N 大文件，避免把整棵树的路径都放进内存
    top_heap: list[tuple[int, str]] = []
    # 每个大小只记首个路径；出现第二次才进入 size_dups
    size_first: dict[int, str] = {}
    size_dups: dict[int, list[str]] = {}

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
                            dir_count += 1
                            stack.append(Path(entry.path))
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                        size = entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
                    file_count += 1
                    total_size += size
                    ext = Path(entry.name).suffix.lower() or "(none)"
                    by_ext[ext][0] += 1
                    by_ext[ext][1] += size
                    if top:
                        if len(top_heap) < top:
                            heapq.heappush(top_heap, (size, entry.path))
                        elif size > top_heap[0][0]:
                            heapq.heapreplace(top_heap, (size, entry.path))
                    if size > 0:
                        first = size_first.get(size)
                        if first is None:
                            size_first[size] = entry.path
                        else:
                            dups = size_dups.get(size)
                            if dups is None:
                                size_dups[size] = [first, entry.path]
                            else:
                                dups.append(entry.path)
        except OSError:
            continue

    top_files = [
        {"size": size, "path": path}
        for size, path in sorted(top_heap, reverse=True)
    ]
    ext_rows = [
        {"ext": ext, "count": count, "size": size}
        for ext, (count, size) in sorted(
            by_ext.items(), key=lambda item: item[1][1], reverse=True,
        )[:top]
    ]

    duplicates = []
    for size, paths in size_dups.items():
        if len(paths) < 2 or size == 0:
            continue
        buckets: dict[str, list[str]] = defaultdict(list)
        for path in paths:
            try:
                digest = _hash_file(Path(path))
            except OSError:
                continue
            if digest:
                buckets[digest].append(path)
        for digest, same in buckets.items():
            if len(same) > 1:
                duplicates.append({
                    "size": size,
                    "count": len(same),
                    "hash": digest[:12],
                    "paths": same[:5],
                })

    duplicates.sort(key=lambda item: item["size"] * (item["count"] - 1),
                    reverse=True)

    return {
        "root": str(root),
        "total_size": total_size,
        "file_count": file_count,
        "dir_count": dir_count,
        "top_files": top_files,
        "by_ext": ext_rows,
        "duplicates": duplicates[:20],
    }


def format_report(data: dict) -> str:
    lines = [
        f"路径: {data['root']}",
        f"文件: {data['file_count']}  目录: {data['dir_count']}  "
        f"总计: {human_size(data['total_size'])}",
        "",
        "最大文件:",
    ]
    for row in data["top_files"]:
        lines.append(f"  {human_size(row['size']):>10}  {row['path']}")
    lines.append("")
    lines.append("类型分布:")
    for row in data["by_ext"]:
        lines.append(
            f"  {row['ext']:<10} {row['count']:>7} 个  "
            f"{human_size(row['size']):>10}"
        )
    if data["duplicates"]:
        lines.append("")
        lines.append("重复文件:")
        for row in data["duplicates"]:
            wasted = row["size"] * (row["count"] - 1)
            lines.append(
                f"  {human_size(row['size']):>10} × {row['count']}  "
                f"可省 {human_size(wasted)}"
            )
            for path in row["paths"]:
                lines.append(f"      {path}")
    return "\n".join(lines)
