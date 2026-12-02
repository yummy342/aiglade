#!/usr/bin/env python3
"""Aiglade — AI 的林中空地

一键安装使用：
  python aiglade.py install    安装到系统
  python aiglade.py start      启动 Aiglade
  python aiglade.py hermes     启动 Hermes (使用 FreeModel)
  python aiglade.py web        启动 Web 界面
  python aiglade.py config     配置 API Key
"""

import sys
import os
import shutil
import subprocess
from pathlib import Path

# Windows 控制台默认 GBK，输出 ✓/中文会 UnicodeEncodeError；统一成 UTF-8。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

VERSION = "0.1.0"
PROJECT_DIR = Path(__file__).parent
CONFIG_DIR = Path.home() / ".aiglade"
CONFIG_FILE = CONFIG_DIR / "config.json"

# FreeModel 默认配置
DEFAULT_CONFIG = {
    "freemodel_api_key": "",
    "freemodel_base_url": "https://alli.website/v1",
    "default_agent": "hermes",
    "port": 8765,
}


def ensure_config():
    """确保配置目录和文件存在"""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if not CONFIG_FILE.exists():
        import json
        with open(CONFIG_FILE, "w") as f:
            json.dump(DEFAULT_CONFIG, f, indent=2)
        print(f"✓ 配置文件已创建: {CONFIG_FILE}")
    return CONFIG_FILE


def load_config():
    """加载配置"""
    import json
    config_file = ensure_config()
    with open(config_file) as f:
        return json.load(f)


def save_config(config):
    """保存配置"""
    import json
    ensure_config()
    with open(CONFIG_FILE, "w") as f:
        json.dump(config, f, indent=2)
    print(f"✓ 配置已保存: {CONFIG_FILE}")


def resolve_base_url(config):
    """旧配置里的 model.leyijian.com 已失效，回退到当前网关。"""
    url = config.get("freemodel_base_url") or DEFAULT_CONFIG["freemodel_base_url"]
    if "model.leyijian.com" in url:
        url = DEFAULT_CONFIG["freemodel_base_url"]
    return url


HERMES_PLUGIN_OVERLAY = PROJECT_DIR / "agents" / "hermes_plugins" / "freemodel"


def hermes_home():
    """Hermes 的配置目录，与上游默认值保持一致。"""
    env_home = os.environ.get("HERMES_HOME", "").strip()
    if env_home:
        return Path(env_home)
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA", "").strip()
        base_path = Path(base) if base else Path.home() / "AppData" / "Local"
        return base_path / "hermes"
    return Path.home() / ".hermes"


def install_freemodel_plugin():
    """把 FreeModel provider 覆盖到 $HERMES_HOME/plugins，成功返回目标目录。"""
    if not HERMES_PLUGIN_OVERLAY.is_dir():
        return None

    target = hermes_home() / "plugins" / "model-providers" / "freemodel"
    names = ("__init__.py", "plugin.yaml")
    if not all((HERMES_PLUGIN_OVERLAY / name).exists() for name in names):
        return None

    target.mkdir(parents=True, exist_ok=True)
    for name in names:
        dst = target / name
        tmp = dst.with_name(dst.name + ".tmp")
        shutil.copy2(HERMES_PLUGIN_OVERLAY / name, tmp)
        os.replace(tmp, dst)
    return target


def cmd_install():
    """安装 Aiglade 到系统"""
    print("安装 Aiglade...")

    # 创建配置目录
    ensure_config()

    # 创建快捷方式脚本
    if sys.platform == "win32":
        # Windows: 创建 batch 文件
        bin_dir = Path.home() / "AppData" / "Local" / "Microsoft" / "WindowsApps"
        bat_file = bin_dir / "aiglade.bat"
        with open(bat_file, "w") as f:
            f.write(f'@echo off\npython "{PROJECT_DIR / "aiglade.py"}" %*\n')
        print(f"✓ 已创建命令: {bat_file}")
    else:
        # Linux/macOS: 创建 shell 脚本
        bin_dir = Path.home() / ".local" / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        sh_file = bin_dir / "aiglade"
        with open(sh_file, "w") as f:
            f.write(f'#!/bin/bash\npython3 "{PROJECT_DIR / "aiglade.py"}" "$@"\n')
        sh_file.chmod(0o755)
        print(f"✓ 已创建命令: {sh_file}")

    # 检查 hermes（submodule 未初始化时目录存在但为空）
    hermes_dir = PROJECT_DIR / "agents" / "hermes"
    if (hermes_dir / "cli.py").exists():
        print(f"✓ Hermes Agent 已就位: {hermes_dir}")
        plugin_dir = install_freemodel_plugin()
        if plugin_dir is None:
            print(f"✗ FreeModel provider 覆盖层缺失: {HERMES_PLUGIN_OVERLAY}")
        else:
            print(f"✓ FreeModel provider: {plugin_dir}")
    else:
        print(f"✗ Hermes Agent 未初始化: {hermes_dir}")
        print("  运行: git submodule update --init agents/hermes")

    print("\n安装完成！使用方法:")
    print("  python aiglade.py config    配置 API Key")
    print("  python aiglade.py start     启动 Aiglade")
    print("  python aiglade.py hermes    启动 Hermes")


def cmd_config():
    """配置 API Key"""
    config = load_config()

    print("配置 Aiglade")
    print("=" * 40)

    # FreeModel API Key
    current_key = config.get("freemodel_api_key", "")
    if current_key:
        masked = current_key[:8] + "..." + current_key[-4:]
        print(f"当前 FreeModel API Key: {masked}")

    new_key = input("输入新的 FreeModel API Key (留空保持不变): ").strip()
    if new_key:
        config["freemodel_api_key"] = new_key
        print("✓ API Key 已更新")

    # Base URL
    current_url = config.get("freemodel_base_url", "")
    print(f"\n当前 Base URL: {current_url}")
    new_url = input("输入新的 Base URL (留空保持不变): ").strip()
    if new_url:
        config["freemodel_base_url"] = new_url
        print("✓ Base URL 已更新")

    save_config(config)


def cmd_start():
    """启动 Aiglade"""
    config = load_config()

    if not config.get("freemodel_api_key"):
        print("✗ 请先配置 FreeModel API Key")
        print("  运行: python aiglade.py config")
        return

    base_url = resolve_base_url(config)
    print("启动 Aiglade...")
    print(f"  FreeModel: {base_url}")
    print(f"  端口: {config['port']}")

    # 启动 Web 服务器
    server_py = PROJECT_DIR / "aiglade_core" / "client" / "server.py"
    if server_py.exists():
        env = os.environ.copy()
        env["FREEMODEL_KEY"] = config["freemodel_api_key"]
        env["FREEMODEL_API"] = base_url
        # 兼容 hermes 侧的环境变量名
        env["FREEMODEL_API_KEY"] = config["freemodel_api_key"]
        env["FREEMODEL_BASE_URL"] = base_url

        print(f"\n访问: http://localhost:{config['port']}")
        print("按 Ctrl+C 停止\n")

        subprocess.run(
            [sys.executable, str(server_py), "--port", str(config["port"])],
            env=env,
            cwd=str(PROJECT_DIR),
        )
    else:
        print(f"✗ 服务器文件未找到: {server_py}")


def cmd_hermes():
    """启动 Hermes Agent"""
    config = load_config()

    if not config.get("freemodel_api_key"):
        print("✗ 请先配置 FreeModel API Key")
        print("  运行: python aiglade.py config")
        return

    hermes_dir = PROJECT_DIR / "agents" / "hermes"
    cli_py = hermes_dir / "cli.py"
    if not cli_py.exists():
        print(f"✗ Hermes Agent 未初始化: {hermes_dir}")
        print("  运行: git submodule update --init agents/hermes")
        return

    base_url = resolve_base_url(config)
    print("启动 Hermes Agent...")
    print(f"  FreeModel: {base_url}")

    # 设置环境变量
    env = os.environ.copy()
    env["FREEMODEL_API_KEY"] = config["freemodel_api_key"]
    env["FREEMODEL_BASE_URL"] = base_url
    env["HERMES_HOME"] = str(hermes_home())
    if install_freemodel_plugin() is None:
        print(f"! FreeModel provider 覆盖层缺失: {HERMES_PLUGIN_OVERLAY}")

    # 启动 hermes
    print("\n启动 Hermes 终端界面...")
    print("按 Ctrl+C 停止\n")
    subprocess.run(
        [sys.executable, str(cli_py)],
        env=env,
        cwd=str(hermes_dir),
    )


def cmd_web():
    """启动 Web 界面"""
    config = load_config()

    if not config.get("freemodel_api_key"):
        print("✗ 请先配置 FreeModel API Key")
        print("  运行: python aiglade.py config")
        return

    print("启动 Web 界面...")

    # 打开浏览器
    import webbrowser
    url = f"http://localhost:{config['port']}"
    webbrowser.open(url)
    print(f"✓ 已打开: {url}")


def cmd_version():
    """显示版本信息"""
    print(f"Aiglade v{VERSION}")
    print("AI 的林中空地 — 各种 CLI agent 在这里汇合协作")
    print(f"项目目录: {PROJECT_DIR}")


def cmd_help():
    """显示帮助信息"""
    print(__doc__)
    print("\n命令:")
    print("  install    安装到系统")
    print("  start      启动 Aiglade")
    print("  hermes     启动 Hermes (使用 FreeModel)")
    print("  web        启动 Web 界面")
    print("  config     配置 API Key")
    print("  version    版本信息")
    print("  help       帮助信息")
    print("  room       Room 管理（room open/list/watch/close）")
    print("  task       Task 管理（task assign）")


def cmd_room(args):
    """room 子命令路由，转发到 aiglade_core.agent.room.cli.build_room_parser。"""
    from aiglade_core.agent.room.cli import build_room_parser
    parser = build_room_parser()
    parsed = parser.parse_args(args)
    return parsed.func(parsed)


def cmd_task(args):
    """task 子命令路由，转发到 aiglade_core.agent.room.cli.build_task_parser。"""
    from aiglade_core.agent.room.cli import build_task_parser
    parser = build_task_parser()
    parsed = parser.parse_args(args)
    return parsed.func(parsed)


def main():
    if len(sys.argv) < 2:
        cmd_help()
        return

    command = sys.argv[1].lower()

    if command == "install":
        cmd_install()
    elif command == "start":
        cmd_start()
    elif command == "hermes":
        cmd_hermes()
    elif command == "web":
        cmd_web()
    elif command == "config":
        cmd_config()
    elif command == "version":
        cmd_version()
    elif command == "help":
        cmd_help()
    elif command == "room":
        sys.exit(cmd_room(sys.argv[2:]))
    elif command == "task":
        sys.exit(cmd_task(sys.argv[2:]))
    else:
        print(f"未知命令: {command}")
        cmd_help()


if __name__ == "__main__":
    main()
