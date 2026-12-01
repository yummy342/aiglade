"""web_fetch skill 单测 — HTML 解析 + 本地 HTTP 抓取"""

from __future__ import annotations

import importlib.util
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SKILL_PATH = (
    Path(__file__).resolve().parents[1]
    / "agents" / "skills" / "web_fetch" / "web_fetch_skill.py"
)


def _load():
    spec = importlib.util.spec_from_file_location("web_fetch_skill", SKILL_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mod = _load()


def test_validate_url():
    assert mod.validate_url("https://example.com/a?b=1") == "https://example.com/a?b=1"
    for bad in ("", "file:///etc/passwd", "ftp://x/y", "javascript:alert(1)"):
        with pytest.raises(ValueError):
            mod.validate_url(bad)


def test_html_to_text():
    body = """
    <html><head><title>  Demo &amp; Test </title>
    <style>body{color:red}</style></head>
    <body><h1>Hello</h1><script>var secret=1</script>
    <p>World &amp; more</p></body></html>
    """
    title, text = mod.html_to_text(body)
    assert title == "Demo & Test"
    assert "Hello" in text
    assert "World & more" in text
    assert "secret" not in text
    assert "color:red" not in text


def test_run_uses_fetch(monkeypatch):
    monkeypatch.setattr(
        mod, "fetch",
        lambda url: (200, "<title>T</title><p>body text</p>"),
    )
    out = mod.run({"input": "https://example.com", "max_chars": 1000})
    assert out["ok"] is True
    assert out["status"] == 200
    assert out["title"] == "T"
    assert out["text"] == "body text"
    assert out["truncated"] is False


def test_extract_links():
    body = """
    <a href="/a">A</a>
    <a href='https://example.com/b#frag'>B</a>
    <a href="mailto:x@y.z">mail</a>
    <a href="javascript:void(0)">js</a>
    <a href="doc.pdf">pdf</a>
    <a href="#top">top</a>
    """
    links = mod.extract_links(body, "https://example.com/start")
    assert links == ["https://example.com/a", "https://example.com/b"]


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/a":
            body = b"<title>A</title><p>Page A</p>"
        elif self.path == "/b":
            body = b"<title>B</title><p>Page B</p>"
        else:
            body = (
                b"<html><head><title>Local</title></head><body>"
                b"<h1>Hello</h1><script>var secret=1</script>"
                b"<a href='/a'>A</a><a href='/b'>B</a>"
                b"<p>World &amp; more</p></body></html>"
            )
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def test_crawl_multiple_pages():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        out = mod.run({
            "input": f"http://127.0.0.1:{server.server_port}/",
            "max_pages": 3,
            "max_depth": 1,
            "delay": 0,
        })
    finally:
        server.shutdown()
        thread.join(timeout=3)

    assert out["ok"] is True, out
    assert out["count"] == 3
    titles = {p.get("title") for p in out["pages"]}
    assert titles == {"Local", "A", "B"}


def test_fetch_local_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        out = mod.run({"input": f"http://127.0.0.1:{server.server_port}/"})
    finally:
        server.shutdown()
        thread.join(timeout=3)

    assert out["ok"] is True, out
    assert out["title"] == "Local"
    assert "Hello" in out["text"]
    assert "World & more" in out["text"]
    assert "secret" not in out["text"]
