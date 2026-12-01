"""最小项目脚手架：python / next。"""

from __future__ import annotations

import re
from pathlib import Path

STACKS = ("python", "next")
_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")
_RESERVED = {
    "con", "prn", "aux", "nul",
    *{f"com{i}" for i in range(1, 10)},
    *{f"lpt{i}" for i in range(1, 10)},
}


def _python_files(name: str) -> dict[str, str]:
    package = name.replace("-", "_")
    return {
        "pyproject.toml": (
            f'[project]\nname = "{name}"\nversion = "0.1.0"\n'
            f'requires-python = ">=3.11"\n\n[project.scripts]\n'
            f'{name} = "{package}.__main__:main"\n\n'
            f'[tool.setuptools]\npackage-dir = {{"" = "src"}}\n\n'
            f'[tool.setuptools.packages.find]\nwhere = ["src"]\n'
            f'include = ["{package}*"]\n'
        ),
        "README.md": f"# {name}\n\nAiglade 生成的项目。\n",
        f"src/{package}/__init__.py": "",
        f"src/{package}/__main__.py": (
            'def main() -> None:\n    print("hello, %s")\n\n\n'
            'if __name__ == "__main__":\n    main()\n' % name
        ),
        "tests/test_smoke.py": (
            f"def test_placeholder():\n    assert '{name}'\n"
        ),
        ".gitignore": "__pycache__/\n*.pyc\n.venv/\ndist/\nbuild/\n",
    }


def _next_files(name: str) -> dict[str, str]:
    return {
        "package.json": (
            "{\n"
            '  "name": "%s",\n'
            '  "private": true,\n'
            '  "scripts": {"dev": "next dev", "build": "next build"},\n'
            '  "dependencies": {"next": "15", "react": "19", "react-dom": "19"}\n'
            "}\n" % name
        ),
        "tsconfig.json": (
            "{\n"
            '  "compilerOptions": {"target": "ES2020", "lib": ["dom", "es2020"],'
            ' "jsx": "preserve", "module": "esnext", "moduleResolution": "bundler",'
            ' "strict": true, "noEmit": true},\n'
            '  "include": ["next-env.d.ts", "**/*.ts", "**/*.tsx"]\n'
            "}\n"
        ),
        "app/layout.tsx": (
            "export const metadata = {title: '%s'};\n\n"
            "export default function RootLayout({children}: {children: React.ReactNode}) {\n"
            "  return (<html lang=\"zh-CN\"><body>{children}</body></html>);\n"
            "}\n" % name
        ),
        "app/page.tsx": (
            "export default function Page() {\n"
            "  return <main><h1>%s</h1><p>Aiglade 生成的项目</p></main>;\n"
            "}\n" % name
        ),
        "README.md": f"# {name}\n\n```bash\nnpm install\nnpm run dev\n```\n",
        ".gitignore": "node_modules/\n.next/\n.env*\n",
    }


_TEMPLATES = {"python": _python_files, "next": _next_files}


def create_project(
    root: Path,
    name: str,
    stack: str = "python",
    force: bool = False,
) -> Path:
    """在 root/name 下生成项目，返回项目目录。"""
    if stack not in _TEMPLATES:
        raise ValueError(f"unknown stack: {stack} (choose {', '.join(STACKS)})")
    if not _NAME_RE.fullmatch(name) or name.lower() in _RESERVED:
        raise ValueError(
            "invalid project name: use letters, digits, '-' or '_'; "
            "reserved device names are not allowed",
        )

    target = Path(root) / name
    if target.is_file():
        raise ValueError(f"target is a file: {target}")
    if target.exists() and any(target.iterdir()):
        if not force:
            raise FileExistsError(f"directory not empty: {target}")
    target.mkdir(parents=True, exist_ok=True)

    for rel, content in _TEMPLATES[stack](name).items():
        path = target / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return target
