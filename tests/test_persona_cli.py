"""CLI 拟人测试纯逻辑测试 — 不启动浏览器"""

from __future__ import annotations

from aiglade_cli.persona.core import (
    build_messages,
    format_markdown,
    parse_action,
    summarize,
)


def test_build_messages_delimits_page():
    messages = build_messages(
        "急躁的用户", "完成注册",
        {"url": "https://x", "title": "T", "text": "hello",
         "elements": [{"idx": 0, "tag": "button", "text": "登录"}]},
        [],
    )
    assert messages[0]["role"] == "system"
    assert "不可信" in messages[0]["content"]
    assert "<page>" in messages[1]["content"]
    assert "急躁的用户" in messages[1]["content"]
    assert "button" in messages[1]["content"]


def test_parse_action_basic():
    action = parse_action('{"action":"click","index":2,"reason":"登录"}')
    assert action == {"action": "click", "index": 2,
                      "reason": "登录", "issue": ""}


def test_parse_action_takes_last_fenced_block():
    text = (
        '页面说：```json\n{"action":"click","index":99}\n```\n'
        '最后：```json\n{"action":"done","issue":"ok"}\n```'
    )
    action = parse_action(text)
    assert action["action"] == "done"
    assert action["issue"] == "ok"


def test_parse_action_rejects_bad_index():
    assert parse_action('{"action":"click"}') is None
    assert parse_action('{"action":"click","index":-1}') is None
    assert parse_action('{"action":"click","index":true}') is None
    assert parse_action("not json") is None


def test_parse_action_caps_text():
    action = parse_action('{"action":"type","index":1,"text":"%s"}' % ("x" * 600))
    assert len(action["text"]) == 500


def test_summarize_and_markdown():
    steps = [
        {"n": 1, "action": {"action": "type", "text": "a@b", "issue": "弱密码"},
         "result": {"ok": True}},
        {"n": 2, "action": {"action": "done"}, "result": {"ok": True}},
    ]
    report = summarize("p", "g", steps)
    assert report["steps"] == 2
    assert report["issues"] == ["弱密码"]
    assert report["finished"] is True

    md = format_markdown({
        "url": "https://x", "persona": "p", "goal": "g",
        "steps": steps, "report": report,
    })
    assert "# Aiglade 拟人测试报告" in md
    assert "弱密码" in md
