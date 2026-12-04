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
from .disk import (
    apply_candidates, find_candidates, format_report, human_size, purge, restore,
    scan_tree,
)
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
  aiglade disk tidy [path] [--apply] [--yes]
  aiglade disk restore <manifest>
  aiglade disk purge <trash_dir> --yes
  aiglade test persona --url ... --persona ...  (M3)
  aiglade serve                 启动扩展用的本机 daemon (M2)
  aiglade wiki ...              项目 wiki：pages/read/search/write/lint/inbox
  aiglade docs ...              文档登记册与资料完备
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
        except (OSError, ValueError, FileExistsError) as exc:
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

    tidy = sub.add_parser("tidy", help="清理临时文件与缓存")
    tidy.add_argument("path", nargs="?", default=".")
    tidy.add_argument("--apply", action="store_true", help="执行移动")
    tidy.add_argument("--dry-run", action="store_true",
                      help="只预览（默认行为）")
    tidy.add_argument("--yes", action="store_true", help="跳过确认")
    tidy.add_argument("--json", action="store_true")
    tidy.add_argument("--categories", default="temp,cache")

    restore_p = sub.add_parser("restore", help="按 manifest 恢复")
    restore_p.add_argument("manifest")

    purge_p = sub.add_parser("purge", help="永久删除隔离目录")
    purge_p.add_argument("trash_dir")
    purge_p.add_argument("--yes", action="store_true")
    purge_p.add_argument("--json", action="store_true")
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
        root = Path(args.path)
        if not root.exists():
            print(f"错误: 路径不存在 {root}", file=sys.stderr)
            return 2
        categories = tuple(
            c.strip() for c in args.categories.split(",") if c.strip()
        )
        candidates = find_candidates(root, categories)
        total = sum(item["size"] for item in candidates)

        if args.json and args.apply:
            print("错误: --json 不能和 --apply 一起用", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps({
                "candidates": candidates,
                "total_size": total,
            }, ensure_ascii=False))
            return 0
        if not candidates:
            print("没有可清理项。")
            return 0

        print(f"可清理 {len(candidates)} 项，共 {human_size(total)}：")
        for item in candidates[:20]:
            print(f"  {human_size(item['size']):>10}  [{item['category']}] "
                  f"{item['path']}")
        if len(candidates) > 20:
            print(f"  ... 其余 {len(candidates) - 20} 项")

        if not args.apply:
            print("\n这是 dry-run，未移动任何文件。确认后加 --apply 执行。")
            return 0
        if not args.yes:
            try:
                answer = input("移动到隔离区（可 restore）？[y/N] ").strip()
            except EOFError:
                return 2
            if answer.lower() not in ("y", "yes"):
                print("已取消")
                return 2

        result = apply_candidates(root, candidates)
        print(f"✓ 已移动 {len(result['moved'])} 项到隔离区"
              f"（{human_size(result['reclaimed'])}，未释放磁盘）")
        print(f"  隔离区: {result['trash']}")
        print(f"  恢复:   aiglade disk restore "
              f"\"{result['manifest']}\"")
        if result["errors"]:
            for err in result["errors"]:
                print(f"  ✗ {err['path']}: {err['error']}", file=sys.stderr)
            return 1
        return 0

    if args.sub == "restore":
        try:
            result = restore(Path(args.manifest))
        except (OSError, TypeError, ValueError) as exc:
            print(f"错误: {exc}", file=sys.stderr)
            return 2
        print(f"✓ 已恢复 {len(result['restored'])} 项")
        for item in result["skipped"]:
            print(f"  - 跳过 {item['path']}: {item['reason']}")
        return 0

    if args.sub == "purge":
        try:
            preview = purge(Path(args.trash_dir), dry_run=True)
        except (OSError, ValueError) as exc:
            print(f"错误: {exc}", file=sys.stderr)
            return 2
        if args.json and not args.yes:
            print(json.dumps(preview, ensure_ascii=False))
            return 0
        print(f"将永久删除 {preview['files']} 个文件，"
              f"{human_size(preview['size'])}")
        print(f"目录: {preview['purged']}")
        if not args.yes:
            try:
                answer = input("不可恢复，确认删除？[y/N] ").strip()
            except EOFError:
                return 2
            if answer.lower() not in ("y", "yes"):
                print("已取消")
                return 2
        try:
            result = purge(Path(args.trash_dir), dry_run=False)
        except (OSError, ValueError) as exc:
            print(f"错误: {exc}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(result, ensure_ascii=False))
        else:
            print(f"✓ 已删除 {result['files']} 个文件，"
                  f"释放 {human_size(result['size'])}")
        return 0
    return 2


def _test(rest: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="aiglade test")
    sub = parser.add_subparsers(dest="sub", required=True)
    persona = sub.add_parser("persona", help="headless 拟人测试")
    persona.add_argument("--url", required=True)
    persona.add_argument("--persona", required=True)
    persona.add_argument("--goal", default="完成页面上的主要任务")
    persona.add_argument("--max-steps", type=int, default=8)
    persona.add_argument("--headed", action="store_true")
    persona.add_argument("--model", default=None)
    persona.add_argument("--json", action="store_true")
    persona.add_argument("--screenshots", default=None,
                         help="每步截图输出目录")
    args = parser.parse_args(rest)

    if args.sub == "persona":
        from .persona.core import format_markdown
        from .persona.runner import run_persona

        try:
            result = run_persona(
                args.url, args.persona, args.goal,
                max_steps=args.max_steps,
                headless=not args.headed,
                model=args.model,
                screenshot_dir=args.screenshots,
            )
        except RuntimeError as exc:
            print(f"错误: {exc}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(result, ensure_ascii=False))
        else:
            print(format_markdown(result))
        return 0 if result["steps"] else 1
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


def _serve(rest: list[str]) -> int:
    from .daemon.server import DEFAULT_PORT, create_server

    parser = argparse.ArgumentParser(prog="aiglade serve")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--pair-code", default=None)
    args = parser.parse_args(rest)

    try:
        server, code = create_server(
            args.host, args.port, pair_code=args.pair_code,
        )
    except (OSError, ValueError) as exc:
        print(f"错误: 无法监听 {args.host}:{args.port} ({exc})",
              file=sys.stderr)
        return 2

    print(f"daemon: http://{args.host}:{args.port}")
    print(f"配对码: {code}")
    print("在 Chrome/Edge 扩展里输入配对码；Ctrl+C 停止。")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        server.server_close()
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
        return _serve(rest)
    if cmd == "wiki":
        from .wiki_cli import main as wiki_main
        return wiki_main(rest)
    if cmd == "docs":
        from .docs_cli import main as docs_main
        return docs_main(rest)
    if cmd in ("room", "task", "install", "start", "hermes", "web", "config"):
        return _legacy([cmd, *rest])

    print(f"未知命令: {cmd}\n\n{HELP}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
