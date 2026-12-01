"""打包 Chrome/Edge 扩展：manifest.json 必须在 zip 根目录。"""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXT = ROOT / "extension"
SKIP_NAMES = {"README.md", "test_persona_core.js", ".DS_Store"}


def pack(out_dir: Path) -> Path:
    manifest_path = EXT / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    version = manifest.get("version", "0.0.0")

    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"aiglade-extension-{version}.zip"

    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(EXT.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(EXT)
            if rel.name in SKIP_NAMES or rel.suffix == ".md":
                continue
            archive.write(path, rel.as_posix())

    names = zipfile.ZipFile(target).namelist()
    if "manifest.json" not in names:
        raise RuntimeError("manifest.json must be at zip root")
    return target


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist"
    print(pack(out))
