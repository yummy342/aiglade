"""FreeModel provider 响应解析 — 不访问网络"""

from __future__ import annotations

import pytest

import aiglade_core.providers.freemodel as fm
from aiglade_core.agent.message import Message
from aiglade_core.config.settings import settings


def test_chat_parses_openai_response(monkeypatch):
    seen = {}

    def fake_call(endpoint, payload, settings_arg):
        seen["endpoint"] = endpoint
        seen["payload"] = payload
        return {
            "model": "fm-v1-lite",
            "choices": [{"message": {"content": "hello"}}],
            "usage": {"total_tokens": 9},
        }

    monkeypatch.setattr(fm, "_call_freemodel_api", fake_call)
    resp = fm.chat([Message.user("hi")], settings)

    assert seen["endpoint"] == "chat/completions"
    assert seen["payload"]["model"] == settings.model.model
    assert seen["payload"]["messages"][0]["role"] == "user"
    assert resp.content == "hello"
    assert resp.usage["total_tokens"] == 9
    assert resp.platform == "freemodel"


def test_chat_raises_on_error(monkeypatch):
    monkeypatch.setattr(
        fm, "_call_freemodel_api",
        lambda *args: {
            "error": {"code": "invalid_api_key", "message": "bad key"},
        },
    )
    with pytest.raises(RuntimeError, match="invalid_api_key"):
        fm.chat([Message.user("hi")], settings)


def test_chat_missing_key(monkeypatch):
    import aiglade_cli.auth as auth

    for name in ("MC_UNIFIED_KEY", "FREEMODEL_KEY", "FM_GATEWAY",
                 "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(auth, "load_key", lambda: "")
    monkeypatch.setattr(settings, "freemodel_key", "")
    with pytest.raises(RuntimeError, match="API key missing"):
        fm.chat([Message.user("hi")], settings)


def test_chat_maps_legacy_error(monkeypatch):
    monkeypatch.setattr(
        fm, "_call_freemodel_api",
        lambda *args: {"code": 401, "message": "bad key"},
    )
    with pytest.raises(RuntimeError, match="code=401"):
        fm.chat([Message.user("hi")], settings)


def test_chat_requires_choices(monkeypatch):
    monkeypatch.setattr(fm, "_call_freemodel_api", lambda *args: {})
    with pytest.raises(RuntimeError, match="choices"):
        fm.chat([Message.user("hi")], settings)
