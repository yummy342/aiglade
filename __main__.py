"""rd-cli — 研发编程助手 (统一入口)

用法:
  python rd-cli.pyz                 REPL 模式
  python rd-cli.pyz --web           启动 Web 客户端
  python rd-cli.pyz --web --port 80 指定端口
  python rd-cli.pyz -c "消息"       单次命令
  python rd-cli.pyz install         安装到 PATH
  python rd-cli.pyz --version       版本信息
  python rd-cli.pyz --help          帮助
"""

import sys
import os
from pathlib import Path

_PROJECT = Path(__file__).parent
if str(_PROJECT) not in sys.path:
    sys.path.insert(0, str(_PROJECT))

from aiglade_core.config.settings import settings

VERSION = "0.3.0"


def cmd_repl():
    from aiglade_core.__main__ import repl, print_banner
    print_banner()
    repl()


def cmd_web(port=8765):
    from aiglade_core.client.server import main as web_main
    sys.argv = [sys.argv[0], "--port", str(port)]
    web_main()


def cmd_single(message):
    from aiglade_core.__main__ import create_runtime
    runtime = create_runtime()
    response = runtime.process(message)
    print(response)


def cmd_install():
    """安装 rd-cli 到用户目录"""
    import shutil
    target = Path(os.environ.get("USERPROFILE", ".")) / ".rd-cli"
    target.mkdir(parents=True, exist_ok=True)

    src = _PROJECT
    dst = target / "rd-cli"
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns(
        "__pycache__", "*.pyc", ".git", "node_modules", "test-output",
    ))

    bat = target / "rd-cli.bat"
    python = sys.executable
    bat.write_text(
        f'@echo off\n'
        f'"{python}" "{dst}\\__main__.py" %*\n',
        encoding="utf-8",
    )
    web_bat = target / "rd-cli-web.bat"
    web_bat.write_text(
        f'@echo off\n'
        f'"{python}" "{dst}\\__main__.py" --web %*\n',
        encoding="utf-8",
    )

    print(f"rd-cli v{VERSION} 安装到 {dst}")
    print(f"  REPL:     {bat}")
    print(f"  Web:      {web_bat}")
    print(f"  PATH 添加: setx PATH \"%PATH%;{target}\"")


def main():
    import argparse
    parser = argparse.ArgumentParser(description="rd-cli", add_help=False)
    parser.add_argument("--help", "-h", action="store_true")
    parser.add_argument("--version", "-v", action="store_true")
    parser.add_argument("--web", action="store_true")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("-c", "--command", type=str)
    parser.add_argument("action", nargs="?", choices=["install"])

    try:
        args, _ = parser.parse_known_args()
    except SystemExit:
        args = parser.parse_args([])

    if args.help:
        parser.print_help()
    elif args.version:
        print(f"rd-cli v{VERSION}  Python {sys.version.split()[0]}")
    elif args.action == "install":
        cmd_install()
    elif args.web:
        cmd_web(args.port)
    elif args.command:
        cmd_single(args.command)
    else:
        cmd_repl()


if __name__ == "__main__":
    main()
