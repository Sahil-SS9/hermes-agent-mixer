"""Shared Hermes session storage; CLI harness storage remains independent."""
from __future__ import annotations

from pathlib import Path

from ..core.store import FileStore


def state_store(data_dir: Path) -> FileStore:
    """The session records under the serving profile's plugin data folder."""
    return FileStore(Path(data_dir) / "sessions", strict=True)
