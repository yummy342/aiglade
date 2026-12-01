"""Aiglade CLI 骨架测试 — 不访问网络"""

from __future__ import annotations

import json

import aiglade_cli.auth as auth
from aiglade_cli.cli import main


def test_help(capsys):
    assert main([]) == 0
    assert "Aiglade CLI" in capsys.readouterr().out


def test_unknown_command(capsys):
    assert main(["nope"]) == 2
    assert "未知命令" in capsys.readouterr().err


def test_project_new_python(tmp_path, capsys):
    code = main([
        "project", "new", "demo", "--stack", "python",
        "--dir", str(tmp_path),
    ])
    assert code == 0
    target = tmp_path / "demo"
    assert (target / "pyproject.toml").exists()
    assert (target / "src" / "demo" / "__main__.py").exists()
    assert (target / "tests" / "test_smoke.py").exists()


def test_project_new_next(tmp_path):
    assert main([
        "project", "new", "web", "--stack", "next",
        "--dir", str(tmp_path),
    ]) == 0
    assert (tmp_path / "web" / "package.json").exists()
    assert (tmp_path / "web" / "app" / "page.tsx").exists()


def test_project_new_existing(tmp_path, capsys):
    target = tmp_path / "demo"
    target.mkdir()
    (target / "keep.txt").write_text("x", encoding="utf-8")
    assert main([
        "project", "new", "demo", "--dir", str(tmp_path),
    ]) == 2
    assert "not empty" in capsys.readouterr().err


def test_disk_scan_json(tmp_path, capsys):
    (tmp_path / "a.txt").write_text("hello", encoding="utf-8")
    (tmp_path / "b.bin").write_bytes(b"x" * 2048)
    code = main(["disk", "scan", str(tmp_path), "--json"])
    assert code == 0
    data = json.loads(capsys.readouterr().out)
    assert data["file_count"] == 2
    assert data["total_size"] == 5 + 2048


def test_persona_stub(capsys):
    code = main([
        "test", "persona", "--url", "https://example.com",
        "--persona", "急躁的用户",
    ])
    assert code == 2
    assert "M3" in capsys.readouterr().err


def test_auth_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(auth, "_keyring", lambda: None)
    monkeypatch.setattr(auth, "_cred_file", lambda: tmp_path / "cred.json")

    where = auth.save_key("sk-test-123456")
    assert where.endswith("cred.json")
    assert auth.load_key() == "sk-test-123456"
    assert auth.mask("sk-test-123456") == "sk-t***56"

    auth.clear_key()
    assert auth.load_key() == ""
