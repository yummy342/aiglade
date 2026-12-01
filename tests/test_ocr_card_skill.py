"""ocr_card skill 单测 — 不访问腾讯云"""

from __future__ import annotations

import base64
import importlib.util
from pathlib import Path

SKILL_PATH = (
    Path(__file__).resolve().parents[1]
    / "agents" / "skills" / "ocr_card" / "ocr_card_skill.py"
)


def _load():
    spec = importlib.util.spec_from_file_location("ocr_card_skill", SKILL_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mod = _load()


def test_parse_card_lines():
    lines = [
        "张三",
        "Aiglade 科技有限公司",
        "技术总监",
        "13800138000",
        "zhang@example.com",
        "北京市海淀区中关村大街1号",
    ]
    card = mod.parse_card_lines(lines)
    assert card["name"] == "张三"
    assert card["company"] == "Aiglade 科技有限公司"
    assert card["title"] == "技术总监"
    assert card["phone"] == "13800138000"
    assert card["email"] == "zhang@example.com"
    assert "海淀区" in card["address"]


def test_parse_card_lines_english():
    card = mod.parse_card_lines([
        "Zhang San",
        "Technical Director",
        "Aiglade Technology Co Ltd",
        "13800138000",
        "zhang@example.com",
    ])
    assert card["name"] == "Zhang San"
    assert card["company"] == "Aiglade Technology Co Ltd"
    assert card["phone"] == "13800138000"
    assert card["email"] == "zhang@example.com"
    # "Director" 里的 cto 子串不应再被当成 CTO
    assert card["title"] is None


def test_resolve_image_path(tmp_path):
    path = tmp_path / "card.png"
    path.write_bytes(b"\x89PNG\r\n")
    out = mod._resolve_image(str(path))
    assert base64.b64decode(out["ImageBase64"]) == b"\x89PNG\r\n"


def test_resolve_image_url_and_data_uri():
    assert mod._resolve_image("https://x/y.png") == {"ImageUrl": "https://x/y.png"}
    assert mod._resolve_image("data:image/png;base64,AAAA") == {
        "ImageBase64": "AAAA",
    }


def test_authorization_stable():
    ts, auth = mod.build_authorization(
        "id", "key", '{"ImageBase64":"AAAA"}', timestamp=1700000000,
    )
    assert ts == 1700000000
    assert auth.startswith(
        "TC3-HMAC-SHA256 Credential=id/2023-11-14/ocr/tc3_request, "
        "SignedHeaders=content-type;host, Signature="
    )
    signature = auth.rsplit("Signature=", 1)[1]
    assert len(signature) == 64
    assert all(c in "0123456789abcdef" for c in signature)


def test_run_parses_response(monkeypatch, tmp_path):
    path = tmp_path / "card.png"
    path.write_bytes(b"x")

    def fake_call(payload, action, region):
        return {
            "Response": {
                "TextDetections": [
                    {"DetectedText": "张三"},
                    {"DetectedText": "13800138000"},
                ],
                "RequestId": "req-1",
            }
        }

    monkeypatch.setattr(mod, "_call_ocr", fake_call)
    out = mod.run({"input": str(path)})
    assert out["ok"] is True
    assert out["card"]["name"] == "张三"
    assert out["card"]["phone"] == "13800138000"
    assert out["request_id"] == "req-1"


def test_run_missing_creds(monkeypatch, tmp_path):
    for name in (
        "TENCENT_SECRET_ID", "_OCR_SECRETID",
        "TENCENT_SECRET_KEY", "_OCR_SECRETKEY",
    ):
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / "card.png"
    path.write_bytes(b"x")

    out = mod.run({"input": str(path)})
    assert out["ok"] is False
    assert "missing TENCENT_SECRET" in out["error"]
