"""Aiglade CLI 入口。

    aiglade project new demo --stack python
    aiglade disk scan .
    aiglade test persona --url https://x --persona 急躁的用户
    aiglade login / whoami
    aiglade room ...
"""

from __future__ import annotations

import argparse
import getpass
import json
import sys
import webbrowser
from pathlib import Path

from . import __version__
from .auth import clear_key, load_key, mask, save_key
from .disk import format_report, scan_tree
from .project import STACKS, create_project

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

GATEWAY = "https://alli.website/v1"
CONSOLE = "https://alli.website/console/"

HELP = """Aiglade CLI — 项目新建 / 磁盘整理 / 拟人测试 / 多 agent Room

用法:
  aiglade login                 登录并保存网关 key
  aiglade whoami                查看当前登录状态
  aiglade logout                清除本机 key
  aiglade project new <name> --stack python|next
  aiglade disk scan [path] [--json]
  aiglade disk tidy [path] --dry-run      (M2)
  aiglade test persona --url ... --persona ...  (M3)
  aiglade serve                 启动扩展用的本机 daemon (M2)
  aiglade room ...              原有 Room 子命令
"""


def _legacy(argv: list[str]) -> int:
    sys.argv = ["aiglade", *argv]
    import aiglade as legacy  # 根目录 aiglade.py，兼容旧命令

    result = legacy.main()
    return int(result or 0)


def _project(rest: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="aiglade project")
    sub = parser.add_subparsers(dest="sub", required=True)
    new = sub.add_parser("new", help="生成项目骨架")
    new.add_argument("name")
    new.add_argument("--stack", choices=STACKS, default="python")
    new.add_argument("--dir", default=".")
    new.add_argument("--force", action="store_true")
    args = parser.parse_args(rest)

    if args.sub == "new":
        try:
            target = create_project(
                Path(args.dir), args.name, args.stack, args.force,
            )
        except (ValueError, FileExistsError) as exc:
            print(f"错误: {exc}", file=sys.stderr)
            return 2
        print(f"✓ 已创建 {target}")
        return 0
    return 2


def _disk(rest: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="aiglade disk")
    sub = parser.add_subparsers(dest="sub", required=True)

    scan = sub.add_parser("scan", help="只读扫描磁盘占用")
    scan.add_argument("path", nargs="?", default=".")
    scan.add_argument("--json", action="store_true")
    scan.add_argument("--top", type=int, default=10)

    tidy = sub.add_parser("tidy", help="清理（M2）")
    tidy.add_argument("path", nargs="?", default=".")
    tidy.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(rest)

    if args.sub == "scan":
        try:
            data = scan_tree(Path(args.path), top=args.top)
        except FileNotFoundError as exc:
            print(f"错误: 路径不存在 {exc}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(data, ensure_ascii=False))
        else:
            print(format_report(data))
        return 0

    if args.sub == "tidy":
        print(
            "tidy 将在 M2 实现；现在先运行 `aiglade disk scan` 看报告。",
            file=sys.stderr,
        )
        return 2
    return 2


def _test(rest: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="aiglade test")
    sub = parser.add_subparsers(dest="sub", required=True)
    persona = sub.add_parser("persona", help="拟人测试（M3）")
    persona.add_argument("--url", required=True)
    persona.add_argument("--persona", required=True)
    persona.add_argument("--max-steps", type=int, default=10)
    args = parser.parse_args(rest)

    if args.sub == "persona":
        print(
            "拟人测试引擎将在 M3 接入（Chrome/Edge extension + 本机 daemon）。",
            file=sys.stderr,
        )
        return 2
    return 2


def _login(rest: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="aiglade login")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(rest)

    if not args.no_browser:
        try:
            webbrowser.open(CONSOLE)
        except Exception:
            pass
    print(f"网关: {GATEWAY}")
    print("在控制台登录/注册，购买 token 后复制 API key。")
    try:
        key = getpass.getpass("粘贴 key（不回显）: ").strip()
    except (EOFError, KeyboardInterrupt):
        print("\n已取消", file=sys.stderr)
        return 2
    try:
        where = save_key(key)
    except ValueError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2
    print(f"✓ 已保存到 {where}")
    return 0


def _whoami() -> int:
    key = load_key()
    print(f"网关: {GATEWAY}")
    print(f"key:  {mask(key)}")
    if not key:
        print("未登录，运行 `aiglade login`")
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help", "help"):
        print(HELP)
        return 0
    if args[0] in ("-V", "--version", "version"):
        print(f"Aiglade CLI v{__version__}")
        return 0

    cmd, rest = args[0], args[1:]
    if cmd == "project":
        return _project(rest)
    if cmd == "disk":
        return _disk(rest)
    if cmd == "test":
        return _test(rest)
    if cmd == "login":
        return _login(rest)
    if cmd == "whoami":
        return _whoami()
    if cmd == "logout":
        clear_key()
        print("已清除本机 key")
        return 0
    if cmd == "serve":
        print("本机 daemon 将在 M2 实现。", file=sys.stderr)
        return 2
    if cmd in ("room", "task", "install", "start", "hermes", "web", "config"):
        return _legacy([cmd, *rest])

    print(f"未知命令: {cmd}\n\n{HELP}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
