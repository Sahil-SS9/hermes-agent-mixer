"""Shared test fixtures for Agent Mixer tests."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

if os.environ.get("HERMES_SRC"):  # a hermes-agent checkout (v1.1.0+) for hermes_sdk
    sys.path.insert(0, os.environ["HERMES_SRC"])

ROOT = Path(__file__).resolve().parents[1]


class _PlainRepoRoot:
    """The repo root holds the Hermes entry point ``__init__.py``; it is not a test package."""

    def pytest_collect_directory(self, path, parent):
        if path == ROOT:
            return pytest.Dir.from_parent(parent, path=path)
        return None


def pytest_configure(config):
    # Registered as a plugin: pytest asks the parent folder's hooks, not this file's, how to collect a folder.
    config.pluginmanager.register(_PlainRepoRoot(), "plain-repo-root")

SHIM = Path(__file__).resolve().parent / "upstream_shim"
SHIM_PACKAGES = ("gateway", "tools", "agent")


class FakeCtx:
    """Minimal stand-in for the Hermes PluginContext.

    Records every registration and supports plugin-relative get/set_config
    the way the host does (a flat mapping of knob key -> value).
    """

    def __init__(self, settings: dict | None = None):
        self.hooks: dict[str, list] = {}
        self.commands: dict[str, dict] = {}
        self.unload_callbacks: list = []
        self._settings: dict = dict(settings or {})

    def register_hook(self, hook_name, callback):
        self.hooks.setdefault(hook_name, []).append(callback)

    def register_command(self, name, handler, description="", args_hint="", **kwargs):
        if name in self.commands:
            raise ValueError("conflict")
        self.commands[name] = {
            "handler": handler,
            "description": description,
            "args_hint": args_hint,
            **kwargs,
        }

    def get_config(self, key, default=None):
        return self._settings.get(key, default)

    def set_config(self, key, value):
        self._settings[key] = value

    def on_unload(self, callback):
        self.unload_callbacks.append(callback)


@pytest.fixture(autouse=True)
def hermetic_environment(monkeypatch, tmp_path):
    """No test may inherit a host workspace or session from the shell that runs pytest."""
    for var in ("TERMINAL_CWD", "HERMES_SESSION_ID", "HERMES_SESSION_KEY", "AGENT_MIXER_HOME"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes-home"))


@pytest.fixture
def fake_ctx():
    return FakeCtx()


def _purge_shim_modules() -> None:
    for name in list(sys.modules):
        if name.split(".")[0] in SHIM_PACKAGES:
            del sys.modules[name]


@pytest.fixture
def host_shim(monkeypatch):
    """Verbatim upstream Hermes host modules (tests/upstream_shim) on sys.path for one test."""
    _purge_shim_modules()
    monkeypatch.syspath_prepend(str(SHIM))
    yield SHIM
    _purge_shim_modules()


@pytest.fixture(autouse=True)
def no_call_left_behind():
    """Calls wired for one test never serve the next."""
    yield
    module = sys.modules.get("hermes_agent_mixer.hermes.plugin")
    if module is not None:
        module._CALL.set(None)


@pytest.fixture
def fresh_plugin():
    """Wires the Hermes adapter on a new FakeCtx and returns ``new(settings) -> ctx``."""
    from hermes_agent_mixer.hermes import plugin
    from tests.surfaces import wire

    def new(settings: dict | None = None) -> FakeCtx:
        plugin.reset_mixer()
        return wire(FakeCtx(settings))

    yield new
    plugin.reset_mixer()


@pytest.fixture
def rig(tmp_path):
    """A throwaway home, config, state and project for driving the agent-mixer CLI and hooks."""
    from tests.cli_driver import Rig

    return Rig(tmp_path)
