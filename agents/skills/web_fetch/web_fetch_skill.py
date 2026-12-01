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
import time
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

# Windows 控制台默认 GBK，正文里的非 ASCII 字符会让 print 崩溃
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

MAX_BYTES = 5_000_000
DEFAULT_MAX_CHARS = 20_000
MAX_PAGES_CAP = 20
MAX_DEPTH_CAP = 2
USER_AGENT = "Mozilla/5.0 (compatible; Aiglade/1.0; +https://aiglade.cn)"

_BINARY_EXT = {
    ".pdf", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".ico",
    ".zip", ".rar", ".7z", ".gz", ".tar", ".exe", ".dmg", ".apk",
    ".mp3", ".mp4", ".mov", ".avi", ".wav", ".flac",
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".csv",
}

SKILL_META = {
    "id": "web_fetch",
    "name": "网页抓取",
    "description": "抓取 http/https 网页，返回标题和正文；可限深度抓取同站链接。",
    "args_schema": {
        "type": "object",
        "properties": {
            "input": {
                "type": "string",
                "description": "一个或多个 URL（空格/逗号分隔，或 JSON 数组）",
            },
            "max_pages": {
                "type": "integer",
                "description": "最多抓取页数，默认 1，上限 20",
            },
            "max_depth": {
                "type": "integer",
                "description": "链接深度，默认 0（不跟链接），上限 2",
            },
            "same_domain": {
                "type": "boolean",
                "description": "只跟同域链接，默认 true",
            },
            "delay": {
                "type": "number",
                "description": "请求间隔秒数，默认 0.2，上限 2",
            },
            "max_chars": {
                "type": "integer",
                "description": "每页正文最大字符数，默认 20000",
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


def extract_links(body: str, base_url: str) -> list[str]:
    """提取 http/https 链接，解析相对路径，过滤锚点/脚本/二进制。"""
    links: list[str] = []
    seen: set[str] = set()
    pattern = re.compile(
        r"(?is)<a\s[^>]*href\s*=\s*(?:\"([^\"]+)\"|'([^']+)'|([^\s>]+))"
    )
    for m in pattern.finditer(body):
        href = html_lib.unescape(next((g for g in m.groups() if g), "")).strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        absolute = urljoin(base_url, href).split("#", 1)[0]
        parsed = urlparse(absolute)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            continue
        if Path(parsed.path).suffix.lower() in _BINARY_EXT:
            continue
        if absolute not in seen:
            seen.add(absolute)
            links.append(absolute)
    return links


def _parse_seeds(value: str) -> list[str]:
    text = (value or "").strip()
    if text.startswith("["):
        try:
            data = json.loads(text)
            if isinstance(data, list):
                return [str(x) for x in data]
        except (TypeError, ValueError):
            pass
    return [p for p in re.split(r"[\s,]+", text) if p]


def run(args: dict[str, Any]) -> dict[str, Any]:
    seeds = []
    for raw in _parse_seeds(str(args.get("input") or args.get("url") or "")):
        try:
            seeds.append(validate_url(raw))
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
    if not seeds:
        return {"ok": False, "error": "url is empty"}

    try:
        max_seed = int(args.get("max_pages") or 1)
    except (TypeError, ValueError):
        max_seed = 1
    max_pages = max(1, min(max_seed, MAX_PAGES_CAP))
    try:
        depth_seed = int(args.get("max_depth") or 0)
    except (TypeError, ValueError):
        depth_seed = 0
    max_depth = max(0, min(depth_seed, MAX_DEPTH_CAP))
    same_domain = bool(args.get("same_domain", True))
    try:
        delay = float(args.get("delay", 0.2))
    except (TypeError, ValueError):
        delay = 0.2
    delay = max(0.0, min(delay, 2.0))
    try:
        max_chars = int(args.get("max_chars") or DEFAULT_MAX_CHARS)
    except (TypeError, ValueError):
        max_chars = DEFAULT_MAX_CHARS
    max_chars = max(500, min(max_chars, 100_000))

    allowed_hosts = {urlparse(s).netloc for s in seeds}
    queue: list[tuple[str, int]] = [(s, 0) for s in seeds]
    seen: set[str] = set()
    pages: list[dict[str, Any]] = []

    while queue and len(pages) < max_pages:
        url, depth = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        try:
            status, body = fetch(url)
            title, text = html_to_text(body)
            truncated = len(text) > max_chars
            if truncated:
                text = text[:max_chars] + "\n...[truncated]"
            links = extract_links(body, url)
            pages.append({
                "url": url, "status": status, "title": title,
                "text": text, "truncated": truncated, "links": len(links),
            })
            if depth < max_depth and len(pages) < max_pages:
                for link in links:
                    if link in seen:
                        continue
                    if same_domain and urlparse(link).netloc not in allowed_hosts:
                        continue
                    queue.append((link, depth + 1))
        except Exception as exc:
            pages.append({"url": url, "error": str(exc)})
        if queue and len(pages) < max_pages and delay:
            time.sleep(delay)

    ok_pages = [p for p in pages if "error" not in p]
    if not ok_pages:
        first_error = pages[0].get("error") if pages else "no pages"
        return {"ok": False, "error": first_error}

    first = ok_pages[0]
    return {
        "ok": True,
        "url": first["url"],
        "status": first["status"],
        "title": first["title"],
        "text": first["text"],
        "truncated": first["truncated"],
        "count": len(ok_pages),
        "pages": pages,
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
