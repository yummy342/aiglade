"""共享 HTTP transport — curl 子进程包装

本机 Python urllib 被封，网络请求统一走 curl 子进程。
此模块提供缓存的 curl 可用性检测 + 统一的编码/超时/错误处理。
"""

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional


# Windows 下 PATH 里的 mingw64 curl 可能不随 python 进程解析到，
# 显式候选链：系统自带 curl.exe 优先，其次 PATH 中的 curl。
_CURL_CANDIDATES = [
    r"C:\Windows\System32\curl.exe",
    "curl",
]

# 模块级缓存：curl 路径只在首次查询时解析
_CURL_PATH: Optional[str] = None
_CURL_RESOLVED: bool = False


def _resolve_curl() -> Optional[str]:
    """解析 curl 可执行文件路径（缓存结果，含"找不到"态）"""
    global _CURL_PATH, _CURL_RESOLVED
    if not _CURL_RESOLVED:
        _CURL_RESOLVED = True
        _CURL_PATH = None
        for c in _CURL_CANDIDATES:
            p = shutil.which(c)
            if p:
                _CURL_PATH = p
                break
    return _CURL_PATH


def have_curl() -> bool:
    """curl 是否可用（缓存结果）"""
    return _resolve_curl() is not None


def curl_post_json(
    url: str,
    headers: dict[str, str],
    payload: dict,
    timeout: int = 60,
    encoding: str = "utf-8",
) -> Optional[subprocess.CompletedProcess]:
    """POST JSON，密钥走 curl 配置文件，不出现在 argv / 进程命令行。

    返回 CompletedProcess；curl 不可用或超时返回 None。
    """
    curl = _resolve_curl()
    if not curl:
        return None

    payload_file = tempfile.NamedTemporaryFile(
        mode="w", suffix=".json", delete=False, encoding="utf-8",
    )
    payload_file.write(json.dumps(payload, ensure_ascii=False))
    payload_file.close()
    payload_path = Path(payload_file.name).as_posix()

    config_file = tempfile.NamedTemporaryFile(
        mode="w", suffix=".curl", delete=False, encoding="utf-8",
    )
    lines = [
        f'url = "{url}"',
        'request = "POST"',
        f'data-binary = "@{payload_path}"',
        "silent",
        "show-error",
        f"max-time = {int(timeout)}",
    ]
    for name, value in headers.items():
        safe = str(value).replace("\\", "\\\\").replace('"', '\\"')
        lines.append(f'header = "{name}: {safe}"')
    config_file.write("\n".join(lines))
    config_file.close()
    try:
        os.chmod(config_file.name, 0o600)
    except OSError:
        pass

    try:
        return subprocess.run(
            [curl, "--config", config_file.name],
            capture_output=True, encoding=encoding, timeout=timeout + 10,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    finally:
        for path in (payload_file.name, config_file.name):
            try:
                os.unlink(path)
            except OSError:
                pass


def curl_run(
    args: list[str],
    timeout: int = 30,
    encoding: str = "utf-8",
) -> Optional[subprocess.CompletedProcess]:
    """运行 curl 命令，统一 encoding='utf-8' 避免 Windows GBK 陷阱。
    返回 CompletedProcess 或 None（curl 不可用/超时/OSError）。
    """
    curl = _resolve_curl()
    if not curl:
        return None
    args = [curl] + args[1:]
    try:
        return subprocess.run(
            args,
            capture_output=True, encoding=encoding, timeout=timeout,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
