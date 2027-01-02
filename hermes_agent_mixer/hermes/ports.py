"""Hermes' answers to the engine's path questions (D3, D4).

The Python plugin SDK has no path resolver, so a relative path resolves against the directory the
task's last terminal command ended in (the file tools follow it), else the session's workspace.
"""
from __future__ import annotations

import os

from ..core.ports import Ports, env_workspace


class HermesPorts(Ports):
    def __init__(self, *, windows: bool | None = None, workspace: str | None = None, live_cwd: str | None = None):
        super().__init__(windows=windows)
        self._root = workspace
        self._live = live_cwd

    def _posix(self, text: str) -> str:
        return text.replace("\\", "/") if self.windows else text

    def base_dir(self, task_id: str | None = None) -> str:
        """Where relative file paths resolve from."""
        return self._normalise(self._live or self._root or env_workspace() or os.getcwd())

    def workspace_root(self, task_id: str | None = None) -> str:
        """Where relative scope globs anchor: the workspace, wherever a terminal has wandered."""
        return self._normalise(self._root or env_workspace() or os.getcwd())

    def resolve(self, path: str, task_id: str | None = None, base: str | None = None) -> str:
        return self._posix(super().resolve(path, task_id, base))
