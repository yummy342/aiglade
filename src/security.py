"""密钥/凭证脱敏 — 横切安全能力（供 provider、memory、日志 等处复用）"""

import re

# 6 类强制脱敏 pattern — 任何外发路径（Context Pack、mc-shared、日志上传）都应过 _redact
_SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),                        # OpenAI/FreeModel 风格 key
    re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]{16,}"),             # Bearer token
    re.compile(r"AKIA[A-Z0-9]{16}"),                             # AWS Access Key
    re.compile(r"ghp_[A-Za-z0-9]{36,}"),                         # GitHub PAT
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)(password|passwd|secret|token|api_key|apikey)\s*[=:]\s*\S{6,}"),
]


def redact(text: str) -> str:
    """将文本中的密钥/凭证类内容替换为 [REDACTED]"""
    for pat in _SECRET_PATTERNS:
        text = pat.sub("[REDACTED]", text)
    return text
