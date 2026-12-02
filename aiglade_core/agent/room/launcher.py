"""Room CLI 进程启动 / 停止 / 工作区隔离

设计依据：docs/design/2026-08-05-room-mvp-design.md §四 [room.cli] + §九 Day 3-4。

职责：
    1) 解析 room 配置（max_instances / workspace 模板）
    2) 每个 CLI 实例一个独立 workspace 目录
    3) subprocess.Popen 启动 room runner，写 pid 文件
    4) room close 时按 pid 文件回收进程

不依赖 asyncpg，纯进程/文件操作，便于单测。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from .models import Agent, AgentType

PROJECT_ROOT = Path(__file__).resolve().parents[3]
RUNNER_PATH = PROJECT_ROOT / "aiglade_core" / "agent" / "room" / "runner.py"
SKILL_WORKER_PATH = PROJECT_ROOT / "aiglade_core" / "agent" / "room" / "skill_worker.py"
ECHO_SKILL_PATH = PROJECT_ROOT / "agents" / "skills" / "echo" / "echo_skill.py"
OCR_SKILL_PATH = PROJECT_ROOT / "agents" / "skills" / "ocr_card" / "ocr_card_skill.py"
WEB_FETCH_SKILL_PATH = (
    PROJECT_ROOT / "agents" / "skills" / "web_fetch" / "web_fetch_skill.py"
)

DEFAULT_MAX_INSTANCES = 3
DEFAULT_WORKSPACE_TEMPLATE = "~/.aiglade/rooms/{room_id}/{instance}"

_INSTANCE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


# ─── 配置 ──────────────────────────────────────────────────────────


def _load_config_toml() -> dict:
    """读取 ~/.aiglade/config.toml，回退项目根 config.toml。"""
    try:
        import tomllib  # Python 3.11+
    except ImportError:  # pragma: no cover
        import tomli as tomllib  # type: ignore

    for path in (Path.home() / ".aiglade" / "config.toml", PROJECT_ROOT / "config.toml"):
        if path.exists():
            try:
                with open(path, "rb") as f:
                    return tomllib.load(f)
            except (OSError, ValueError):
                continue
    return {}


def room_cli_settings() -> dict:
    """返回 {"max_instances": int, "workspace_template": str}。"""
    room_cfg = _load_config_toml().get("room", {})
    cli_cfg = room_cfg.get("cli", {})
    return {
        "max_instances": int(cli_cfg.get("max_instances", DEFAULT_MAX_INSTANCES)),
        "workspace_template": cli_cfg.get(
            "default_workspace_dir", DEFAULT_WORKSPACE_TEMPLATE
        ),
    }


# ─── Agent 定义 ────────────────────────────────────────────────────


def resolve_base_agent(name: str) -> str:
    """hermes1 / hermes-1 → hermes；未知名字原样返回。"""
    if name in BUILTIN_AGENTS:
        return name
    m = re.fullmatch(r"(.+?)[-_]?\d+", name)
    if m and m.group(1) in BUILTIN_AGENTS:
        return m.group(1)
    return name


def _agent_overrides() -> dict:
    """[room.cli.agents.<id>] 覆盖内置 launch（切换 runner 后端用）。"""
    cfg = _load_config_toml().get("room", {}).get("cli", {}).get("agents", {})
    return cfg if isinstance(cfg, dict) else {}


def resolve_agent_definition(agent_id: str, role_type: str) -> Agent:
    """内置 agent 优先；未知名字按角色类型生成通用定义。

    config.toml 的 [room.cli.agents.<id>] 会浅合并进 launch，
    例如把 hermes 从 room-runner 切到 sub-cli。
    """
    if agent_id in BUILTIN_AGENTS:
        definition = BUILTIN_AGENTS[agent_id].model_copy(deep=True)
    elif role_type == "skill":
        definition = Agent(
            id=agent_id, name=agent_id, agent_type=AgentType.SKILL,
            launch={"kind": "skill", "host": "unbound"},
            description="未绑定的 skill agent",
        )
    else:
        definition = Agent(
            id=agent_id, name=agent_id, agent_type=AgentType.CLI,
            launch={"kind": "cli", "host": "room-runner", "agent": agent_id},
            description="通用 room CLI agent",
        )

    override = _agent_overrides().get(agent_id)
    if isinstance(override, dict):
        definition.launch = {**definition.launch, **override}

    expected = AgentType.SKILL if role_type == "skill" else AgentType.CLI
    if definition.agent_type != expected:
        raise ValueError(
            f"agent {agent_id!r} is {definition.agent_type.value}, "
            f"cannot use as {role_type}"
        )
    return definition


BUILTIN_AGENTS: dict[str, Agent] = {
    "hermes": Agent(
        id="hermes",
        name="Hermes Agent",
        agent_type=AgentType.CLI,
        launch={"kind": "cli", "host": "room-runner", "agent": "hermes"},
        description="Room 内由 aiglade runtime 驱动的 CLI 角色",
    ),
    "echo": Agent(
        id="echo",
        name="Echo",
        agent_type=AgentType.SKILL,
        launch={
            "kind": "skill",
            "host": "sub-cli",
            "cmd": sys.executable,
            "args": [str(ECHO_SKILL_PATH)],
            "input": "json",
        },
        description="原样回显输入文本的示例 skill",
    ),
    "ocr_card": Agent(
        id="ocr_card",
        name="名片 OCR",
        agent_type=AgentType.SKILL,
        launch={
            "kind": "skill",
            "host": "sub-cli",
            "cmd": sys.executable,
            "args": [str(OCR_SKILL_PATH)],
            "input": "json",
            "timeout": 60,
        },
        description="腾讯云 OCR：识别名片/图片文字并解析字段",
    ),
    "web_fetch": Agent(
        id="web_fetch",
        name="网页抓取",
        agent_type=AgentType.SKILL,
        launch={
            "kind": "skill",
            "host": "sub-cli",
            "cmd": sys.executable,
            "args": [str(WEB_FETCH_SKILL_PATH)],
            "input": "json",
            "timeout": 45,
        },
        description="抓取 http/https 网页并提取标题与正文",
    ),
}


# ─── 路径 / 文件 ───────────────────────────────────────────────────


def validate_instance_name(name: str) -> None:
    """实例名会拼进文件名，必须限制字符集，防路径穿越。"""
    if not _INSTANCE_RE.fullmatch(name or ""):
        raise ValueError(f"invalid CLI instance name: {name!r}")


def validate_cli_instances(names: list[str], max_instances: int) -> None:
    if len(names) > max_instances:
        raise ValueError(
            f"too many CLI instances: {len(names)} > max_instances={max_instances}"
        )
    seen: set[str] = set()
    for name in names:
        validate_instance_name(name)
        if name in seen:
            raise ValueError(f"duplicate CLI instance: {name}")
        seen.add(name)


def room_runtime_dir(room_id: UUID | str) -> Path:
    """pid / 日志固定存放目录，与 workspace 模板解耦。"""
    return Path.home() / ".aiglade" / "rooms" / str(room_id)


def workspace_dir(
    room_id: UUID | str,
    instance: str,
    template: str | None = None,
) -> Path:
    tpl = template or room_cli_settings()["workspace_template"]
    raw = tpl.format(room_id=str(room_id), instance=instance)
    return Path(os.path.expanduser(raw)).resolve()


def _pid_file(room_id: UUID | str, instance: str) -> Path:
    return room_runtime_dir(room_id) / f"{instance}.pid.json"


def write_pid_file(room_id: UUID | str, instance: str, info: dict) -> Path:
    path = _pid_file(room_id, instance)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def read_pid_files(room_id: UUID | str) -> list[dict]:
    runtime = room_runtime_dir(room_id)
    if not runtime.exists():
        return []
    records = []
    for path in sorted(runtime.glob("*.pid.json")):
        try:
            records.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return records


# ─── 进程 ──────────────────────────────────────────────────────────


def build_worker_command(
    worker_path: Path,
    room_id: UUID | str,
    role_id: UUID | str,
    instance: str,
    agent_id: str,
) -> list[str]:
    return [
        sys.executable, str(worker_path),
        "--room", str(room_id),
        "--role", str(role_id),
        "--name", instance,
        "--agent", agent_id,
    ]


def build_runner_command(
    room_id: UUID | str,
    role_id: UUID | str,
    instance: str,
    agent_id: str,
) -> list[str]:
    return build_worker_command(RUNNER_PATH, room_id, role_id, instance, agent_id)


def build_skill_command(
    room_id: UUID | str,
    role_id: UUID | str,
    instance: str,
    agent_id: str,
) -> list[str]:
    return build_worker_command(
        SKILL_WORKER_PATH, room_id, role_id, instance, agent_id,
    )


def _launch_worker(
    worker_path: Path,
    room_id: UUID | str,
    role_id: UUID | str,
    instance: str,
    agent_id: str,
) -> dict:
    """启动一个独立 worker 进程，返回 pid 信息。"""
    validate_instance_name(instance)
    workspace = workspace_dir(room_id, instance)
    workspace.mkdir(parents=True, exist_ok=True)

    runtime = room_runtime_dir(room_id)
    runtime.mkdir(parents=True, exist_ok=True)
    log_path = runtime / f"{instance}.log"

    env = os.environ.copy()
    env["AIGLADE_ROOM_ID"] = str(room_id)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(PROJECT_ROOT), env.get("PYTHONPATH", "")])
    )

    kwargs: dict = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = (
            subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
        )
    else:
        kwargs["start_new_session"] = True

    with open(log_path, "ab") as log_f:
        proc = subprocess.Popen(
            build_worker_command(
                worker_path, room_id, role_id, instance, agent_id,
            ),
            cwd=str(workspace),
            stdin=subprocess.DEVNULL,
            stdout=log_f,
            stderr=subprocess.STDOUT,
            env=env,
            **kwargs,
        )

    info = {
        "pid": proc.pid,
        "room_id": str(room_id),
        "role_id": str(role_id),
        "instance": instance,
        "agent": agent_id,
        "workspace": str(workspace),
        "log": str(log_path),
        "started_at": datetime.now(timezone.utc).isoformat(),
    }
    write_pid_file(room_id, instance, info)
    return info


def launch_room_cli(
    room_id: UUID | str,
    role_id: UUID | str,
    instance: str,
    agent_id: str,
) -> dict:
    return _launch_worker(RUNNER_PATH, room_id, role_id, instance, agent_id)


def launch_room_skill(
    room_id: UUID | str,
    role_id: UUID | str,
    skill_name: str,
    agent_id: str,
) -> dict:
    return _launch_worker(
        SKILL_WORKER_PATH, room_id, role_id, skill_name, agent_id,
    )


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            out = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                capture_output=True, text=True, timeout=5,
            ).stdout
            return str(pid) in out
        except (OSError, subprocess.TimeoutExpired):
            return False
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True  # 进程存在，只是无权发信号
    except OSError:
        return False


def _pid_cmdline(pid: int) -> str:
    """尽量取进程命令行，用于确认 pid 仍是本 Room 的 runner。"""
    if pid <= 0:
        return ""
    if sys.platform == "win32":
        try:
            out = subprocess.run(
                [
                    "powershell", "-NoProfile", "-Command",
                    f"(Get-CimInstance Win32_Process -Filter "
                    f"'ProcessId={pid}').CommandLine",
                ],
                capture_output=True, text=True, timeout=10,
            ).stdout
            return (out or "").strip()
        except (OSError, subprocess.TimeoutExpired):
            return ""
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        return raw.replace(b"\0", b" ").decode("utf-8", "replace").strip()
    except OSError:
        return ""


def _looks_like_worker(pid: int, room_id: UUID | str) -> bool:
    """查不到命令行时按 pid 文件信任；查到则必须是本 Room 的 runner/skill worker。"""
    cmdline = _pid_cmdline(pid)
    if not cmdline:
        return True
    is_worker = "runner.py" in cmdline or "skill_worker.py" in cmdline
    return is_worker and str(room_id) in cmdline


def terminate_pid(pid: int, timeout: float = 5.0) -> bool:
    """终止进程及其子进程，返回是否原本存活。"""
    if not _pid_alive(pid):
        return False
    if sys.platform == "win32":
        try:
            result = subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True, timeout=timeout,
            )
            return result.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    import signal
    import time

    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return False
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.1)
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass
    return True


def stop_room_processes(room_id: UUID | str, timeout: float = 5.0) -> list[int]:
    """回收本 Room 的 runner 进程，并删除对应 pid 文件。

    pid 文件可能过期/被篡改：只 kill room_id 匹配且命令行确认为 runner.py 的进程；
    删除时直接用 glob 得到的真实路径，不做路径重建。
    """
    stopped: list[int] = []
    runtime = room_runtime_dir(room_id)
    if not runtime.exists():
        return stopped

    for path in sorted(runtime.glob("*.pid.json")):
        info: dict = {}
        try:
            info = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        pid = int(info.get("pid", 0) or 0)
        same_room = str(info.get("room_id")) == str(room_id)
        if (pid and same_room and _pid_alive(pid)
                and _looks_like_worker(pid, room_id)):
            if terminate_pid(pid, timeout=timeout):
                stopped.append(pid)
        try:
            path.unlink()
        except OSError:
            pass
    return stopped
