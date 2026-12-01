"""网关凭据：优先系统凭据管理器，回退到 0600 文件。"""

from __future__ import annotations

import json
import os
from pathlib import Path

SERVICE = "aiglade"
ACCOUNT = "gateway"


def _cred_file() -> Path:
    return Path.home() / ".aiglade" / "credentials.json"


def _keyring():
    try:
        import keyring  # type: ignore
    except ImportError:
        return None
    return keyring


def save_key(key: str) -> str:
    """保存 key，返回存储位置。"""
    key = key.strip()
    if not key:
        raise ValueError("key is empty")
    kr = _keyring()
    if kr is not None:
        try:
            kr.set_password(SERVICE, ACCOUNT, key)
            return "os-keyring"
        except Exception:
            pass  # 无可用后端时回退到文件
    path = _cred_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"gateway_key": key}), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return str(path)


def load_key() -> str:
    kr = _keyring()
    if kr is not None:
        try:
            value = kr.get_password(SERVICE, ACCOUNT)
            if value:
                return value
        except Exception:
            pass
    path = _cred_file()
    if not path.exists():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str(data.get("gateway_key") or "")


def clear_key() -> None:
    kr = _keyring()
    if kr is not None:
        try:
            kr.delete_password(SERVICE, ACCOUNT)
        except Exception:
            pass  # 后端不可用时只清文件
    try:
        _cred_file().unlink()
    except OSError:
        pass


def mask(key: str) -> str:
    if not key:
        return "(none)"
    if len(key) <= 8:
        return key[:2] + "***"
    return key[:4] + "***" + key[-2:]
