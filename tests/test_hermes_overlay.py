"""FreeModel 插件覆盖到 $HERMES_HOME 的单测。"""

from __future__ import annotations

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

