"""web_fetch — 抓取网页并提取正文

Room 内由 CLI 通过 call_skill("web_fetch", "<url>") 调用。

调用：
    python web_fetch_skill.py '{"input": "https://example.com"}'
    python web_fetch_skill.py https://example.com

返回 JSON：
    {"ok": true, "url": ..., "status": 200, "title": ..., "text": ...,
     "truncated": false}
    {"ok": false, "error": "..."}

仅允许 http/https；curl 取回，正则去标签，无第三方依赖。
"""

from __future__ import annotations

import html as html_lib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

MAX_BYTES = 5_000_000
DEFAULT_MAX_CHARS = 20_000
USER_AGENT = "Mozilla/5.0 (compatible; Aiglade/1.0; +https://aiglade.cn)"

SKILL_META = {
    "id": "web_fetch",
    "name": "网页抓取",
    "description": "抓取 http/https 网页，去掉脚本/样式后返回标题和正文文本。",
    "args_schema": {
        "type": "object",
        "properties": {
            "input": {"type": "string", "description": "要抓取的 URL"},
            "max_chars": {
                "type": "integer",
                "description": "正文最大字符数，默认 20000",
            },
        },
        "required": ["input"],
    },
}


def validate_url(value: str) -> str:
    text = (value or "").strip()
    if not text:
        raise ValueError("url is empty")
    parsed = urlparse(text)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("only http/https URLs are allowed")
    return text


def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return raw.decode("gb18030")
        except UnicodeDecodeError:
            return raw.decode("utf-8", "replace")


def fetch(url: str, timeout: int = 20) -> tuple[int, str]:
    """curl 抓取，返回 (status, body_text)。"""
    tmp = tempfile.NamedTemporaryFile(suffix=".body", delete=False)
    tmp.close()
    try:
        cmd = [
            "curl", "-s", "-L", "--compressed",
            "--max-time", str(timeout),
            "--max-filesize", str(MAX_BYTES),
            "-A", USER_AGENT,
            "-o", tmp.name,
            "-w", "%{http_code}",
            url,
        ]
        result = subprocess.run(
            cmd, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout + 10,
        )
        status_text = (result.stdout or "").strip()
        try:
            status = int(status_text or "0")
        except ValueError:
            status = 0
        if result.returncode != 0 or status == 0:
            detail = (result.stderr or "").strip()[:200]
            raise RuntimeError(f"curl failed (code={status}): {detail}")
        raw = Path(tmp.name).read_bytes()
        if not raw:
            return status, ""
        return status, _decode(raw)
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass


def html_to_text(body: str) -> tuple[str, str]:
    """返回 (title, text)。非 HTML 输入按纯文本处理。"""
    title = ""
    m = re.search(r"(?is)<title[^>]*>(.*?)</title>", body)
    if m:
        title = html_lib.unescape(re.sub(r"\s+", " ", m.group(1))).strip()

    # title/head 不进入正文
    body = re.sub(r"(?is)<head[^>]*>.*?</head>", " ", body)
    body = re.sub(r"(?is)<title[^>]*>.*?</title>", " ", body)
    text = re.sub(
        r"(?is)<(script|style|noscript|template|svg)[^>]*>.*?</\1>",
        " ", body,
    )
    text = re.sub(r"(?is)<br\s*/?>", "\n", text)
    text = re.sub(r"(?is)</(p|div|li|tr|h[1-6]|section|article|header|footer)>",
                  "\n", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = html_lib.unescape(text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n[ ]*\n+", "\n\n", text)
    return title, text.strip()


def run(args: dict[str, Any]) -> dict[str, Any]:
    try:
        url = validate_url(str(args.get("input") or args.get("url") or ""))
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    try:
        max_chars = int(args.get("max_chars") or DEFAULT_MAX_CHARS)
    except (TypeError, ValueError):
        max_chars = DEFAULT_MAX_CHARS
    max_chars = max(500, min(max_chars, 100_000))

    try:
        status, body = fetch(url)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

    title, text = html_to_text(body)
    truncated = len(text) > max_chars
    if truncated:
        text = text[:max_chars] + "\n...[truncated]"

    return {
        "ok": True,
        "url": url,
        "status": status,
        "title": title,
        "text": text,
        "truncated": truncated,
    }


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(json.dumps({"ok": False, "error": "missing url"}))
        sys.exit(2)
    raw_arg = sys.argv[1]
    try:
        args = json.loads(raw_arg) if raw_arg.lstrip().startswith("{") else {
            "input": raw_arg,
        }
    except json.JSONDecodeError:
        args = {"input": raw_arg}
    print(json.dumps(run(args), ensure_ascii=False))
