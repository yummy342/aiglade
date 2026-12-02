"""Aiglade CLI 骨架测试 — 不访问网络"""

from __future__ import annotations

import json

import pytest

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


def test_disk_tidy_dry_run(tmp_path, capsys):
    (tmp_path / "a.tmp").write_text("x", encoding="utf-8")
    cache = tmp_path / "__pycache__"
    cache.mkdir()
    (cache / "m.pyc").write_bytes(b"y")
    git = tmp_path / ".git"
    git.mkdir()
    (git / "keep.tmp").write_text("x", encoding="utf-8")

    assert main(["disk", "tidy", str(tmp_path), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    paths = {item["path"] for item in data["candidates"]}
    assert str(tmp_path / "a.tmp") in paths
    assert str(cache) in paths
    assert all(".git" not in path for path in paths)


def test_disk_tidy_apply_and_restore(tmp_path, capsys):
    target = tmp_path / "a.tmp"
    target.write_text("x", encoding="utf-8")

    assert main(["disk", "tidy", str(tmp_path), "--apply", "--yes"]) == 0
    capsys.readouterr()
    assert not target.exists()

    manifest = next((tmp_path / ".aiglade_trash").glob("*/manifest.json"))
    assert main(["disk", "restore", str(manifest)]) == 0
    assert target.exists()


def test_disk_scan_top_and_duplicates(tmp_path, capsys):
    for size in range(1, 6):
        (tmp_path / f"f{size}").write_bytes(b"x" * size)
    (tmp_path / "d1").write_bytes(b"y" * 6)
    (tmp_path / "d2").write_bytes(b"y" * 6)

    assert main(["disk", "scan", str(tmp_path), "--json", "--top", "2"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert len(data["top_files"]) == 2
    assert data["top_files"][0]["size"] == 6
    assert len(data["duplicates"]) == 1
    assert data["duplicates"][0]["count"] == 2


def test_disk_purge(tmp_path, capsys):
    target = tmp_path / "a.tmp"
    target.write_text("x", encoding="utf-8")
    assert main(["disk", "tidy", str(tmp_path), "--apply", "--yes"]) == 0
    capsys.readouterr()

    trash = next((tmp_path / ".aiglade_trash").iterdir())
    assert main(["disk", "purge", str(trash), "--yes"]) == 0
    assert not trash.exists()


def test_purge_rejects_plain_dir(tmp_path, capsys):
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "manifest.json").write_text("{}", encoding="utf-8")
    assert main(["disk", "purge", str(plain), "--yes"]) == 2
    assert "quarantine" in capsys.readouterr().err


def test_persona_help(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["test", "persona", "--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "--persona" in out
    assert "--max-steps" in out


def test_auth_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(auth, "_keyring", lambda: None)
    monkeypatch.setattr(auth, "_cred_file", lambda: tmp_path / "cred.json")

    where = auth.save_key("sk-test-123456")
    assert where.endswith("cred.json")
    assert auth.load_key() == "sk-test-123456"
    assert auth.mask("sk-test-123456") == "sk-t***56"

    auth.clear_key()
    assert auth.load_key() == ""
