"""room launcher 单测 — 不依赖 PG / 不真正拉起进程

运行：pytest tests/test_room_launcher.py -v
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from aiglade_core.agent.room import launcher
from aiglade_core.agent.room.models import AgentType


@pytest.fixture(autouse=True)
def _isolate_user_config(monkeypatch):
    """测试不读 ~/.aiglade/config.toml，避免本机覆盖影响断言。"""
    monkeypatch.setattr(launcher, "_load_config_toml", lambda: {})


# ─── 实例名校验 ────────────────────────────────────────────────────


class TestValidateInstance:
    @pytest.mark.parametrize("name", ["hermes1", "cli-2", "agent_3", "A.b"])
    def test_accepts_safe_names(self, name):
        launcher.validate_instance_name(name)

    @pytest.mark.parametrize("name", ["", "../x", "a/b", "a b", ".hidden", "名字"])
    def test_rejects_unsafe_names(self, name):
        with pytest.raises(ValueError):
            launcher.validate_instance_name(name)

    def test_limit(self):
        with pytest.raises(ValueError):
            launcher.validate_cli_instances(["a1", "a2", "a3"], max_instances=2)

    def test_duplicate(self):
        with pytest.raises(ValueError):
            launcher.validate_cli_instances(["a1", "a1"], max_instances=3)

    def test_ok(self):
        launcher.validate_cli_instances(["hermes1", "hermes2"], max_instances=3)


# ─── agent 解析 ────────────────────────────────────────────────────


class TestResolveAgent:
    @pytest.mark.parametrize("name,expected", [
        ("hermes", "hermes"),
        ("hermes1", "hermes"),
        ("hermes-2", "hermes"),
        ("echo", "echo"),
        ("unknown", "unknown"),
        ("foo9", "foo9"),
    ])
    def test_base(self, name, expected):
        assert launcher.resolve_base_agent(name) == expected

    def test_builtin_cli(self):
        agent = launcher.resolve_agent_definition("hermes", "cli")
        assert agent.agent_type == AgentType.CLI
        assert agent.launch["host"] == "room-runner"

    def test_unknown_cli_gets_generic(self):
        agent = launcher.resolve_agent_definition("custom1", "cli")
        assert agent.id == "custom1"
        assert agent.agent_type == AgentType.CLI

    def test_unknown_skill(self):
        agent = launcher.resolve_agent_definition("crawler", "skill")
        assert agent.agent_type == AgentType.SKILL

    def test_skill_cannot_be_cli(self):
        with pytest.raises(ValueError, match="cannot use as cli"):
            launcher.resolve_agent_definition("echo", "cli")

    def test_cli_cannot_be_skill(self):
        with pytest.raises(ValueError, match="cannot use as skill"):
            launcher.resolve_agent_definition("hermes", "skill")


# ─── 路径 / 命令 ───────────────────────────────────────────────────


class TestPaths:
    def test_workspace_template(self, tmp_path):
        ws = launcher.workspace_dir(
            "room-1", "hermes1", template=str(tmp_path / "{room_id}" / "{instance}")
        )
        assert ws == (tmp_path / "room-1" / "hermes1").resolve()

    def test_runner_command(self):
        room_id, role_id = uuid4(), uuid4()
        cmd = launcher.build_runner_command(room_id, role_id, "hermes1", "hermes")
        assert cmd[1].endswith("runner.py")
        assert "--room" in cmd and str(room_id) in cmd
        assert "--role" in cmd and str(role_id) in cmd
        assert "--name" in cmd and "hermes1" in cmd


# ─── pid 文件 ──────────────────────────────────────────────────────


class TestPidFiles:
    def test_roundtrip_and_cleanup(self, tmp_path, monkeypatch):
        monkeypatch.setattr(launcher, "room_runtime_dir", lambda rid: tmp_path)

        room_id = uuid4()
        launcher.write_pid_file(room_id, "hermes1", {
            "pid": 0, "instance": "hermes1", "room_id": str(room_id),
        })
        records = launcher.read_pid_files(room_id)
        assert len(records) == 1
        assert records[0]["instance"] == "hermes1"

        # pid=0 视为不存在，只做文件清理
        assert launcher.stop_room_processes(room_id) == []
        assert launcher.read_pid_files(room_id) == []

    def test_worker_cmdline_match(self, monkeypatch):
        monkeypatch.setattr(
            launcher, "_pid_cmdline",
            lambda pid: "python C:/x/aiglade_core/agent/room/skill_worker.py --room r1",
        )
        assert launcher._looks_like_worker(1, "r1")
        assert not launcher._looks_like_worker(1, "other")

        monkeypatch.setattr(
            launcher, "_pid_cmdline",
            lambda pid: "python C:/x/aiglade_core/agent/room/runner.py --room r1",
        )
        assert launcher._looks_like_worker(1, "r1")

    def test_stop_skips_other_room(self, tmp_path, monkeypatch):
        monkeypatch.setattr(launcher, "room_runtime_dir", lambda rid: tmp_path)
        monkeypatch.setattr(launcher, "_pid_alive", lambda pid: True)
        killed: list[int] = []
        monkeypatch.setattr(
            launcher, "terminate_pid",
            lambda pid, timeout=5.0: killed.append(pid) or True,
        )
        room_id = uuid4()
        launcher.write_pid_file(room_id, "hermes1", {
            "pid": 123, "room_id": "another-room", "instance": "hermes1",
        })
        assert launcher.stop_room_processes(room_id) == []
        assert killed == []
