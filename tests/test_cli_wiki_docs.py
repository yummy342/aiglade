"""wiki / docs CLI 薄适配 — 桩掉 sh_client，不访问网络"""

from __future__ import annotations

import pytest

import aiglade_cli.docs_cli as docs_cli
import aiglade_cli.sh_client as sh_client
import aiglade_cli.wiki_cli as wiki_cli


def _stub(mod, monkeypatch, responses):
    """把 mod.client 的项目解析与 HTTP 调用换成桩，返回调用记录。"""
    calls = []
    monkeypatch.setattr(mod.client, "project_id", lambda ref=None: "pid")
    queue = iter(responses)

    def fake_request(method, path, params=None, body=None, timeout=20):
        calls.append({"method": method, "path": path, "params": params, "body": body})
        return next(queue)

    monkeypatch.setattr(mod.client, "request", fake_request)
    return calls


def test_wiki_pages_renders_nulls(monkeypatch, capsys):
    _stub(wiki_cli, monkeypatch, [{"pages": [{
        "slug": "home", "page_type": None, "status": None,
        "revision": None, "title": None,
    }]}])

    assert wiki_cli.main(["pages"]) == 0
    out = capsys.readouterr().out
    assert "home" in out
    assert "None" not in out


def test_wiki_write_reads_body_file(monkeypatch, tmp_path, capsys):
    body = tmp_path / "body.md"
    body.write_text("正文内容", encoding="utf-8")
    calls = _stub(wiki_cli, monkeypatch, [
        {"page": {"slug": "s", "revision": 1, "status": "draft"}},
    ])

    assert wiki_cli.main(["write", "s", "--body-file", str(body)]) == 0
    sent = calls[0]["body"]
    assert sent["body"] == "正文内容"
    # 未显式给 title/type/status/tags 时不能带默认值，否则会覆盖已有页
    assert "title" not in sent
    assert "type" not in sent
    assert "status" not in sent
    assert "tags" not in sent
    assert "✓ s rev 1" in capsys.readouterr().out


def test_wiki_write_minimal_update_sends_only_slug(monkeypatch):
    calls = _stub(wiki_cli, monkeypatch, [
        {"page": {"slug": "s", "revision": 1, "status": "draft"}},
    ])
    assert wiki_cli.main(["write", "s"]) == 0
    assert calls[0]["body"] == {"slug": "s"}


def test_wiki_write_sends_explicit_metadata(monkeypatch):
    calls = _stub(wiki_cli, monkeypatch, [
        {"page": {"slug": "s", "revision": 1, "status": "review"}},
    ])
    assert wiki_cli.main([
        "write", "s", "--title", "标题", "--type", "design",
        "--status", "review", "--tags", "a, b", "--body", "正文",
    ]) == 0
    assert calls[0]["body"] == {
        "slug": "s", "title": "标题", "type": "design",
        "status": "review", "body": "正文", "tags": ["a", "b"],
    }


def test_wiki_write_missing_body_file(monkeypatch):
    _stub(wiki_cli, monkeypatch, [])
    assert wiki_cli.main(["write", "s", "--body-file", "does-not-exist.md"]) == 1


def test_wiki_write_non_utf8_body_file(monkeypatch, tmp_path, capsys):
    body = tmp_path / "gbk.md"
    body.write_bytes("中文".encode("gbk"))
    _stub(wiki_cli, monkeypatch, [])
    assert wiki_cli.main(["write", "s", "--body-file", str(body)]) == 1
    assert "读不到 --body-file" in capsys.readouterr().err


def test_docs_list_null_doc_no(monkeypatch, capsys):
    _stub(docs_cli, monkeypatch, [{"docs": [{
        "doc_no": None, "doc_type": None, "revision": None,
        "status": None, "title": None,
    }]}])

    assert docs_cli.main(["list"]) == 0
    out = capsys.readouterr().out
    assert "-" in out
    assert "None" not in out


def test_docs_register_sends_body_not_params(monkeypatch):
    calls = _stub(docs_cli, monkeypatch, [
        {"doc": {"doc_no": "D", "revision": 1, "status": "draft"}},
    ])
    assert docs_cli.main([
        "register", "--path", "a.md", "--type", "design", "--title", "T",
    ]) == 0
    assert calls[0]["params"] is None
    assert calls[0]["body"] == {
        "path": "a.md", "sources": [], "doc_type": "design", "title": "T",
    }


def test_docs_register_rejects_bad_sources(monkeypatch, capsys):
    _stub(docs_cli, monkeypatch, [])
    assert docs_cli.main(["register", "--path", "a.md", "--sources", "oops"]) == 1
    assert "合法 JSON" in capsys.readouterr().err


class _Resp:
    def __init__(self, raw: bytes):
        self._raw = raw

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def read(self):
        return self._raw


def _stub_urlopen(monkeypatch, raw: bytes):
    monkeypatch.setattr(sh_client, "base_url", lambda: "http://127.0.0.1:1")
    monkeypatch.setattr(sh_client, "token", lambda: "t")
    monkeypatch.setattr(sh_client.urllib.request, "urlopen",
                        lambda *_args, **_kwargs: _Resp(raw))


def test_request_returns_dict(monkeypatch):
    _stub_urlopen(monkeypatch, b'{"ok": true}')
    assert sh_client.request("GET", "/x") == {"ok": True}


def test_request_non_json_200_raises_daemon_error(monkeypatch):
    _stub_urlopen(monkeypatch, b"<html>oops</html>")
    with pytest.raises(sh_client.DaemonError, match="非 JSON"):
        sh_client.request("GET", "/x")


def test_request_null_200_raises_daemon_error(monkeypatch):
    _stub_urlopen(monkeypatch, b"null")
    with pytest.raises(sh_client.DaemonError, match="非对象"):
        sh_client.request("GET", "/x")
