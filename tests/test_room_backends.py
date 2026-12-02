"""room backend 单测 — runtime / sub-cli 切换

运行：pytest tests/test_room_backends.py -v
"""

from __future__ import annotations

import sys

import pytest

from aiglade_core.agent.room import launcher
from aiglade_core.agent.room.backends import (
    RuntimeBackend, SubCliBackend, make_backend,
)
from aiglade_core.agent.room.models import Agent, AgentType


def _agent(launch: dict) -> Agent:
    return Agent(
        id="hermes", name="Hermes Agent", agent_type=AgentType.CLI, launch=launch,
    )


# ─── 工厂 ──────────────────────────────────────────────────────────


class TestFactory:
    def test_default_is_runtime(self):
        assert isinstance(
            make_backend(_agent({"kind": "cli", "host": "room-runner"})),
            RuntimeBackend,
        )

    def test_explicit_runtime(self):
        assert isinstance(
            make_backend(_agent({"kind": "cli", "host": "runtime"})),
            RuntimeBackend,
        )

    def test_sub_cli(self):
        backend = make_backend(_agent({
            "kind": "cli", "host": "sub-cli",
            "cmd": sys.executable, "args": [],
        }))
        assert isinstance(backend, SubCliBackend)


# ─── sub-cli ───────────────────────────────────────────────────────


class TestSubCli:
    def test_stdin_mode(self):
        backend = SubCliBackend("echo", {
            "cmd": sys.executable,
            "args": ["-c", "import sys;sys.stdout.write(sys.stdin.read().upper())"],
            "input": "stdin",
        })
        assert backend.respond("hello") == "HELLO"

    def test_argv_mode(self):
        backend = SubCliBackend("echo", {
            "cmd": sys.executable,
            "args": ["-c", "import sys;print(sys.argv[1])"],
            "input": "argv",
        })
        assert backend.respond("hello") == "hello"

    def test_json_mode_builtin_echo(self):
        backend = SubCliBackend("echo", {
            "cmd": sys.executable,
            "args": [str(launcher.ECHO_SKILL_PATH)],
            "input": "json",
        })
        assert "echo: hi" in backend.respond("hi")

    def test_nonzero_exit_raises(self):
        backend = SubCliBackend("bad", {
            "cmd": sys.executable,
            "args": ["-c", "import sys;sys.stderr.write('boom');sys.exit(3)"],
        })
        with pytest.raises(RuntimeError, match="exited 3"):
            backend.respond("x")

    def test_project_placeholder_expanded(self):
        backend = SubCliBackend("probe", {
            "cmd": sys.executable,
            "args": ["-c", "print(r'{project}')"],
        })
        out = backend.respond("")
        assert out.endswith("aiglade")

    def test_missing_cmd(self):
        with pytest.raises(ValueError, match="missing launch.cmd"):
            SubCliBackend("bad", {"args": []})

    def test_invalid_input_mode(self):
        with pytest.raises(ValueError, match="invalid input mode"):
            SubCliBackend("bad", {
                "cmd": sys.executable, "args": [], "input": "socket",
            })


# ─── config 覆盖 ───────────────────────────────────────────────────


class TestConfigOverride:
    def test_override_switches_hermes_to_subcli(self, monkeypatch):
        monkeypatch.setattr(launcher, "_load_config_toml", lambda: {
            "room": {"cli": {"agents": {"hermes": {
                "host": "sub-cli",
                "cmd": sys.executable,
                "args": ["-c", "print('ok')"],
                "input": "argv",
            }}}},
        })
        agent = launcher.resolve_agent_definition("hermes", "cli")
        assert agent.launch["host"] == "sub-cli"
        assert agent.launch["input"] == "argv"

    def test_override_does_not_mutate_builtin(self, monkeypatch):
        monkeypatch.setattr(launcher, "_load_config_toml", lambda: {
            "room": {"cli": {"agents": {"hermes": {"host": "sub-cli"}}}},
        })
        launcher.resolve_agent_definition("hermes", "cli")
        assert launcher.BUILTIN_AGENTS["hermes"].launch["host"] == "room-runner"
