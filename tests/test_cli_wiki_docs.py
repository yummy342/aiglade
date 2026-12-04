"""wiki / docs CLI 薄适配 — 桩掉 sh_client，不访问网络"""

from __future__ import annotations

import aiglade_cli.docs_cli as docs_cli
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
    assert calls[0]["body"]["body"] == "正文内容"
    assert calls[0]["body"]["title"] == "s"
    assert "✓ s rev 1" in capsys.readouterr().out


def test_wiki_write_missing_body_file(monkeypatch):
    _stub(wiki_cli, monkeypatch, [])
    assert wiki_cli.main(["write", "s", "--body-file", "does-not-exist.md"]) == 1


def test_docs_list_null_doc_no(monkeypatch, capsys):
    _stub(docs_cli, monkeypatch, [{"docs": [{
        "doc_no": None, "doc_type": None, "revision": None,
        "status": None, "title": None,
    }]}])

    assert docs_cli.main(["list"]) == 0
    out = capsys.readouterr().out
    assert "-" in out
    assert "None" not in out


def test_docs_register_rejects_bad_sources(monkeypatch, capsys):
    _stub(docs_cli, monkeypatch, [])
    assert docs_cli.main(["register", "--path", "a.md", "--sources", "oops"]) == 1
    assert "合法 JSON" in capsys.readouterr().err
