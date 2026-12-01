"""扩展商店 zip 打包测试"""

from __future__ import annotations

import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_pack_extension(tmp_path):
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "pack_extension.py"),
         str(tmp_path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    assert result.returncode == 0, result.stderr
    target = Path(result.stdout.strip().splitlines()[-1])
    assert target.exists()

    names = zipfile.ZipFile(target).namelist()
    assert "manifest.json" in names
    assert "background.js" in names
    assert "sidepanel.html" in names
    assert "icons/icon128.png" in names
    assert not any(name.endswith(".md") for name in names)
    assert "test_persona_core.js" not in names
