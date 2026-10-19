"""Host-wide active-workspace lock: one workspace runs at a time in the MVP (spec edge case).

``<state>/active.lock`` records which workspace holds it. The OS lock (``flock``) is held by
whichever process is doing the start, so two concurrent ``rub up`` runs cannot both win; the
recorded name then tells later commands which workspace is active.
"""

from __future__ import annotations

import fcntl
import os
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from rubban import paths


class WorkspaceLockedError(RuntimeError):
    def __init__(self, holder: str) -> None:
        super().__init__(holder)
        self.holder = holder


def _lock_path(locs: paths.Locations) -> Path:
    return locs.state / "active.lock"


def holder(locs: paths.Locations) -> str | None:
    p = _lock_path(locs)
    if not p.exists():
        return None
    name = p.read_text(encoding="utf-8").strip()
    return name or None


@contextmanager
def _flock(locs: paths.Locations) -> Generator[int]:
    paths.ensure_private_dir(locs.state)
    fd = os.open(_lock_path(locs), os.O_RDWR | os.O_CREAT, paths.FILE_MODE)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise WorkspaceLockedError(holder(locs) or "?") from exc
        yield fd
    finally:
        os.close(fd)


@contextmanager
def hold(locs: paths.Locations, workspace: str, *, release: bool = False) -> Generator[None]:
    """Hold the host-wide lock for the whole of a start/stop operation.

    A concurrent operation — for this or any other workspace — is refused while it runs, and a
    different workspace is refused while one is recorded as active.
    """
    with _flock(locs) as fd:
        current = os.pread(fd, 256, 0).decode("utf-8").strip()
        if current and current != workspace:
            raise WorkspaceLockedError(current)
        os.ftruncate(fd, 0)
        os.pwrite(fd, workspace.encode("utf-8"), 0)
        yield
        if release:  # clear the active record in the same lock acquisition (stop operations)
            os.ftruncate(fd, 0)


def acquire(locs: paths.Locations, workspace: str) -> None:
    """Record ``workspace`` as active (a short operation)."""
    with hold(locs, workspace):
        pass


def release(locs: paths.Locations, workspace: str) -> None:
    with _flock(locs) as fd:
        current = os.pread(fd, 256, 0).decode("utf-8").strip()
        if current == workspace:
            os.ftruncate(fd, 0)
