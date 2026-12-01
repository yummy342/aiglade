"""ocr_card — 腾讯云 OCR 名片/文字识别 skill

Room 内由 CLI 通过 call_skill("ocr_card", "<image>") 调用。
`<image>` 可以是本地图片路径、http(s) URL、data URI 或裸 base64。

调用：
    python ocr_card_skill.py '{"input": "C:/tmp/card.png"}'
    python ocr_card_skill.py C:/tmp/card.png

凭据（不写死）：
    TENCENT_SECRET_ID / TENCENT_SECRET_KEY
    vault 注入时的变量名：_OCR_SECRETID / _OCR_SECRETKEY

返回 JSON：
    {"ok": true, "text": ..., "lines": [...], "card": {...}, "request_id": ...}
    {"ok": false, "error": "..."}
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Windows 控制台默认 GBK，中文 JSON 可能编码失败
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

HOST = "ocr.tencentcloudapi.com"
SERVICE = "ocr"
VERSION = "2018-11-19"
DEFAULT_ACTION = "GeneralAccurateOCR"
DEFAULT_REGION = "ap-guangzhou"
MAX_BASE64 = 7_000_000  # 腾讯云 ImageBase64 上限约 7MB

SKILL_META = {
    "id": "ocr_card",
    "name": "名片 OCR",
    "description": "用腾讯云 OCR 识别名片/图片文字，返回文本行与保守解析出的名片字段。",
    "args_schema": {
        "type": "object",
        "properties": {
            "input": {
                "type": "string",
                "description": "图片路径、http(s) URL、data URI 或 base64",
            },
        },
        "required": ["input"],
    },
}


def _creds() -> tuple[str, str]:
    secret_id = (
        os.environ.get("TENCENT_SECRET_ID")
        or os.environ.get("_OCR_SECRETID")
        or ""
    )
    secret_key = (
        os.environ.get("TENCENT_SECRET_KEY")
        or os.environ.get("_OCR_SECRETKEY")
        or ""
    )
    return secret_id, secret_key


def _sha256hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def build_authorization(
    secret_id: str,
    secret_key: str,
    payload: str,
    timestamp: int | None = None,
) -> tuple[int, str]:
    """TC3-HMAC-SHA256；与 chengyiji server.v7.js 的实现一致。"""
    ts = int(timestamp if timestamp is not None else time.time())
    date = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
    scope = f"{date}/{SERVICE}/tc3_request"
    canonical_headers = (
        "content-type:application/json; charset=utf-8\n"
        f"host:{HOST}\n"
    )
    signed_headers = "content-type;host"
    canonical_request = (
        "POST\n/\n\n" + canonical_headers + "\n"
        + signed_headers + "\n" + _sha256hex(payload)
    )
    string_to_sign = (
        "TC3-HMAC-SHA256\n" + str(ts) + "\n" + scope + "\n"
        + _sha256hex(canonical_request)
    )
    k_date = _hmac(("TC3" + secret_key).encode("utf-8"), date)
    k_service = _hmac(k_date, SERVICE)
    k_signing = _hmac(k_service, "tc3_request")
    signature = hmac.new(
        k_signing, string_to_sign.encode("utf-8"), hashlib.sha256,
    ).hexdigest()
    auth = (
        f"TC3-HMAC-SHA256 Credential={secret_id}/{scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    return ts, auth


def _resolve_image(value: str) -> dict[str, str]:
    text = value.strip()
    if not text:
        raise ValueError("input is empty")
    if text.startswith(("http://", "https://")):
        return {"ImageUrl": text}
    if text.startswith("data:"):
        return {"ImageBase64": text.split(",", 1)[-1]}

    path = Path(text)
    if path.exists() and path.is_file():
        data = path.read_bytes()
        if not data:
            raise ValueError("image file is empty")
        encoded = base64.b64encode(data).decode("ascii")
        if len(encoded) > MAX_BASE64:
            raise ValueError(f"image base64 too large: {len(encoded)} chars")
        return {"ImageBase64": encoded}

    compact = text.replace("\n", "").replace("\r", "")
    if len(compact) > 100 and re.fullmatch(r"[A-Za-z0-9+/=]+", compact):
        return {"ImageBase64": compact}
    raise ValueError("input must be an image path, URL, or base64")


def _call_ocr(payload: dict[str, Any], action: str, region: str) -> dict:
    secret_id, secret_key = _creds()
    if not secret_id or not secret_key:
        raise RuntimeError(
            "missing TENCENT_SECRET_ID / TENCENT_SECRET_KEY "
            "(vault 注入时是 _OCR_SECRETID / _OCR_SECRETKEY)"
        )

    body = json.dumps(payload, ensure_ascii=False)
    ts, auth = build_authorization(secret_id, secret_key, body)

    tmp = tempfile.NamedTemporaryFile(
        mode="w", suffix=".json", delete=False, encoding="utf-8",
    )
    tmp.write(body)
    tmp.close()
    try:
        cmd = [
            "curl", "-s", "--max-time", "30", "-X", "POST",
            f"https://{HOST}/",
            "-H", f"Authorization: {auth}",
            "-H", "Content-Type: application/json; charset=utf-8",
            "-H", f"X-TC-Action: {action}",
            "-H", f"X-TC-Version: {VERSION}",
            "-H", f"X-TC-Timestamp: {ts}",
            "-H", f"X-TC-Region: {region}",
            "--data-binary", f"@{tmp.name}",
        ]
        result = subprocess.run(
            cmd, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=35,
        )
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass

    if result.returncode != 0:
        raise RuntimeError(
            f"curl failed ({result.returncode}): {(result.stderr or '')[:200]}"
        )
    out = (result.stdout or "").strip()
    if not out:
        raise RuntimeError("OCR 返回空响应")
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        raise RuntimeError(f"OCR 返回非 JSON: {out[:200]}")


def parse_card_lines(lines: list[str]) -> dict[str, str | None]:
    """通用文字识别行 → 名片字段，保守规则，识别不到保持 null。"""
    out: dict[str, str | None] = {
        "name": None, "company": None, "title": None,
        "phone": None, "email": None, "address": None,
    }

    for raw in lines:
        line = str(raw or "").strip()
        if not line:
            continue
        if not out["email"]:
            m = re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", line)
            if m:
                out["email"] = m.group(0)
                continue
        if not out["phone"]:
            m = re.search(r"1[3-9]\d{9}", line) or re.search(
                r"0\d{2,3}[-\s]?\d{7,8}", line,
            )
            if m:
                out["phone"] = m.group(0)
        if not out["company"] and re.search(
            r"有限公司|集团|公司|工作室|事务所|研究院|中心|"
            r"Co\.?\s*Ltd|Ltd\.?|Limited|Inc\.?|LLC|Corp\.?|Company|Technolog",
            line, re.IGNORECASE,
        ):
            out["company"] = line
            continue
        if (not out["address"]
                and re.search(r"省|市|区|县|路|街|大道|号", line)
                and len(line) > 8):
            out["address"] = re.sub(
                r"^(地址|所在地|ADD|Add)[：:\s]*", "", line,
            )
            continue
        if not out["title"] and re.search(
            r"总监|经理|主管|工程师|主理人|负责人|董事|创始人|"
            r"合伙人|设计师|顾问|\bCEO\b|\bCTO\b|\bCOO\b",
            line, re.IGNORECASE,
        ):
            out["title"] = line

    # \u540d\u5b57\uff1a\u4e2d\u6587 2-4 \u5b57\uff0c\u6216\u82f1\u6587 2-3 \u4e2a\u9996\u5b57\u6bcd\u5927\u5199\u7684\u8bcd\uff1b\u6392\u9664\u804c\u4f4d\u884c
    if not out["name"]:
        title_words = re.compile(
            r"\b(Director|Manager|Engineer|Founder|Partner|Consultant|"
            r"Designer|President|Officer)\b",
            re.IGNORECASE,
        )
        for line in (str(x or "").strip() for x in lines):
            if line in (out["company"], out["title"], out["address"]):
                continue
            if title_words.search(line):
                continue
            if (re.fullmatch(r"[\u4e00-\u9fa5]{2,4}", line)
                    or re.fullmatch(
                        r"[A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2}", line,
                    )):
                out["name"] = line
                break
    return out


def run(args: dict[str, Any]) -> dict[str, Any]:
    raw = str(args.get("input") or args.get("image") or "").strip()
    if not raw:
        return {"ok": False, "error": "missing input (image path/url/base64)"}
    try:
        payload = _resolve_image(raw)
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}

    action = os.environ.get("TENCENT_OCR_ACTION", DEFAULT_ACTION)
    region = os.environ.get("TENCENT_OCR_REGION", DEFAULT_REGION)
    try:
        data = _call_ocr(payload, action, region)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

    resp = data.get("Response") or {}
    if resp.get("Error"):
        err = resp["Error"]
        return {
            "ok": False,
            "error": f"{err.get('Code', 'Error')}: {err.get('Message', '')}",
        }

    request_id = resp.get("RequestId")
    cards = resp.get("BusinessCardInfos") or []
    if cards:
        return {"ok": True, "card": cards[0], "request_id": request_id}

    detections = resp.get("TextDetections") or []
    lines = [
        str(d.get("DetectedText", "")).strip()
        for d in detections if d.get("DetectedText")
    ]
    return {
        "ok": True,
        "text": "\n".join(lines),
        "lines": lines,
        "card": parse_card_lines(lines),
        "request_id": request_id,
    }


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(json.dumps({"ok": False, "error": "missing input"}))
        sys.exit(2)
    raw_arg = sys.argv[1]
    try:
        args = json.loads(raw_arg) if raw_arg.lstrip().startswith("{") else {
            "input": raw_arg,
        }
    except json.JSONDecodeError:
        args = {"input": raw_arg}
    print(json.dumps(run(args), ensure_ascii=False))
