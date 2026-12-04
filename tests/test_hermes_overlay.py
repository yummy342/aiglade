"""FreeModel 插件覆盖到 $HERMES_HOME 的单测。"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

import aiglade


def test_hermes_home_env(monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    assert aiglade.hermes_home() == tmp_path


def test_install_plugin(monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))

    target = aiglade.install_freemodel_plugin()
    assert target == tmp_path / "plugins" / "model-providers" / "freemodel"
    assert (target / "__init__.py").exists()
    assert (target / "plugin.yaml").exists()

    before = (target / "__init__.py").read_bytes()
    aiglade.install_freemodel_plugin()
    assert (target / "__init__.py").read_bytes() == before


def test_install_plugin_missing_overlay(monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.setattr(aiglade, "HERMES_PLUGIN_OVERLAY", tmp_path / "missing")
    assert aiglade.install_freemodel_plugin() is None


def test_install_plugin_registers_provider(monkeypatch, tmp_path):
    """复制不算装好：overlay 必须在 hermes 里真的 import 并注册成 provider。"""
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    target = aiglade.install_freemodel_plugin()
    assert target is not None and target.is_dir()

    hermes_root = aiglade.PROJECT_DIR / "agents" / "hermes"
    if not (hermes_root / "providers" / "__init__.py").exists():
        pytest.skip("agents/hermes submodule not initialized")
    code = (
        "from providers import get_provider_profile; "
        "p = get_provider_profile('freemodel'); "
        "assert p is not None and p.name == 'freemodel'; "
        "print(p.name)"
    )
    env = dict(os.environ)
    env["HERMES_HOME"] = str(tmp_path)
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(hermes_root),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    assert "freemodel" in proc.stdout

