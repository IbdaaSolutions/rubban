"""Per-project start/stop locks and the record of running projects (002 research R4, D-26).

Several projects may run at once. ``<state>/locks/<ws>.lock`` is held (``flock``) for the whole
of one project's start or stop, so two concurrent ``rub up``/``rub down`` of the *same* project
cannot interleave, while different projects never wait on each other. ``<state>/running/<ws>``
records that a project was started and not yet stopped. Which folder a conversation may use is
a separate, atomic claim in the state database (``folder_claim``), not a file lock.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from rubban import paths


class WorkspaceLockedError(RuntimeError):
    """Another command is starting or stopping this same project right now."""

    def __init__(self, holder: str) -> None:
        super().__init__(holder)
        self.holder = holder


def _lock_path(locs: paths.Locations, workspace: str) -> Path:
    return locs.state / "locks" / f"{workspace}.lock"


def _marker(locs: paths.Locations, workspace: str) -> Path:
    return locs.state / "running" / workspace


def running(locs: paths.Locations) -> list[str]:
    """Projects recorded as started, oldest first."""
    _adopt_legacy(locs)
    folder = locs.state / "running"
    if not folder.is_dir():
        return []
    markers = [p for p in folder.iterdir() if p.is_file()]
    return [p.name for p in sorted(markers, key=lambda p: (p.stat().st_mtime, p.name))]


def _adopt_legacy(locs: paths.Locations) -> None:
    """001 recorded its one active workspace in ``<state>/active.lock``: a project started before
    the upgrade stays running (and on the board) instead of silently disappearing."""
    legacy = locs.state / "active.lock"
    with contextlib.suppress(OSError):
        name = legacy.read_text(encoding="utf-8").strip()
        if name:
            _mark(locs, name)
        legacy.unlink()


def holder(locs: paths.Locations) -> str | None:
    """The oldest running project: what a board built for one workspace shows (001 API alias)."""
    names = running(locs)
    return names[0] if names else None


@contextmanager
def _flock(locs: paths.Locations, workspace: str) -> Generator[None]:
    paths.ensure_private_dir(locs.state)
    paths.ensure_private_dir(locs.state / "locks")
    fd = os.open(_lock_path(locs, workspace), os.O_RDWR | os.O_CREAT, paths.FILE_MODE)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise WorkspaceLockedError(workspace) from exc
        yield
    finally:
        os.close(fd)


@contextmanager
def hold(
    locs: paths.Locations, workspace: str, *, release: bool = False, mark: bool = True
) -> Generator[None]:
    """Hold this project's lock for a whole start (``release=False``) or stop operation.

    A start records the project as running on entry (``mark=False``: only once something
    started, through ``mark_running``, so a refused launch records nothing); a stop clears the
    record before leaving, still under the lock. A stop that raises keeps the record: it did not
    stop everything."""
    with _flock(locs, workspace):
        if not release and mark:
            _mark(locs, workspace)
        yield
        if release:
            with contextlib.suppress(FileNotFoundError):
                _marker(locs, workspace).unlink()


def mark_running(locs: paths.Locations, workspace: str) -> None:
    """A conversation started in ``workspace`` (from the board or ``rub conv``): the project
    runs, so the shared service is kept and ``down --all`` finds it (Codex G005-2). No lock:
    it only records what is already true."""
    _mark(locs, workspace)


def _mark(locs: paths.Locations, workspace: str) -> None:
    paths.ensure_private_dir(locs.state / "running")
    marker = _marker(locs, workspace)
    if not marker.exists():
        paths.write_private_file(marker, b"")


LAUNCH_WAIT = 15.0  # seconds a start waits for another start of the same session to finish


@contextmanager
def launching(
    locs: paths.Locations, workspace: str, name: str, *, wait: float = LAUNCH_WAIT
) -> Generator[None]:
    """Serialise every launch into one member's (or the lead's) tmux session, across processes
    (CLI and service). Without it a second start could judge the first one's just-recorded
    launch abandoned before its window existed (Codex review G002-1). Raises
    WorkspaceLockedError if another start holds it for longer than ``wait`` seconds (``0``: one
    attempt, as ``service.manage`` does: a start in progress is a refusal, never a wait)."""
    paths.ensure_private_dir(locs.state)
    paths.ensure_private_dir(locs.state / "locks")
    path = locs.state / "locks" / f"launch-{workspace}-{name}.lock"
    fd = os.open(path, os.O_RDWR | os.O_CREAT, paths.FILE_MODE)
    try:
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError as exc:
                if time.monotonic() >= deadline:
                    raise WorkspaceLockedError(workspace) from exc
                time.sleep(0.05)
        yield
    finally:
        os.close(fd)


@contextmanager
def config(locs: paths.Locations, workspace: str) -> Generator[None]:
    """One writer at a time for a project's definition (board settings, `rub project set`,
    `rub member set`): read-change-save never loses another change (Codex G006-3)."""
    paths.ensure_private_dir(locs.state)
    paths.ensure_private_dir(locs.state / "locks")
    fd = os.open(
        locs.state / "locks" / f"config-{workspace}.lock", os.O_RDWR | os.O_CREAT, paths.FILE_MODE
    )
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)  # brief: a read, a change and an atomic write
        yield
    finally:
        os.close(fd)


class ResettingError(RuntimeError):
    """A reset holds the barrier (012 research R11): new work is refused (503 ``resetting``)."""


class BarrierBusyError(RuntimeError):
    """Work still holds the barrier: a reset that would not wait cannot begin."""


type BarrierMode = Literal["shared", "exclusive"]
RESET_MARKER = "reset.json"  # store.reset.RESET_FILE: a reset is pending or under way


def _barrier_path(locs: paths.Locations) -> Path:
    return locs.state / "reset.lock"


@contextmanager
def reset_barrier(
    locs: paths.Locations, mode: BarrierMode = "shared", *, wait: bool = False
) -> Generator[None]:
    """The reset barrier on ``<state>/reset.lock`` (012 research R11). Every launch, project-file
    write, scan and setup-link issue holds it ``shared`` for its duration; a reset holds it
    ``exclusive``, so it waits for work under way and blocks new work.

    ``wait=False`` (the default) makes one attempt: a shared attempt during a reset raises
    ResettingError (the service answers 503 ``resetting``); an exclusive attempt while work runs
    raises BarrierBusyError. ``wait=True`` blocks until the lock is free.

    A shared attempt is also refused while the reset marker (``<state>/reset.json``) exists,
    checked once the lock is held: a reset writes it before it waits for the exclusive lock, so
    work arriving while it waits cannot keep it out (``flock`` has no writer preference)."""
    paths.ensure_private_dir(locs.state)
    fd = os.open(_barrier_path(locs), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, paths.FILE_MODE)
    try:
        op = fcntl.LOCK_SH if mode == "shared" else fcntl.LOCK_EX
        try:
            fcntl.flock(fd, op if wait else op | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            if mode == "shared":
                raise ResettingError(str(_barrier_path(locs))) from exc
            raise BarrierBusyError(str(_barrier_path(locs))) from exc
        if mode == "shared" and (locs.state / RESET_MARKER).exists():
            raise ResettingError(str(locs.state / RESET_MARKER))
        yield
    finally:
        os.close(fd)


@contextmanager
def service(locs: paths.Locations) -> Generator[None]:
    """Host-wide: deciding whether the one shared service starts or stops (D-26) happens under
    this lock, so a project starting never loses the service to another project's stop."""
    paths.ensure_private_dir(locs.state)
    paths.ensure_private_dir(locs.state / "locks")
    fd = os.open(locs.state / "locks" / "service.lock", os.O_RDWR | os.O_CREAT, paths.FILE_MODE)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)  # short critical sections only: waiting is fine
        yield
    finally:
        os.close(fd)


def launch_in_progress(locs: paths.Locations, workspace: str, name: str) -> bool:
    """True while some process holds this session's launch lock (a start is mid-way)."""
    path = locs.state / "locks" / f"launch-{workspace}-{name}.lock"
    try:
        fd = os.open(path, os.O_RDWR)
    except OSError:
        return False  # never locked: nothing is starting
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    else:
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


def acquire(locs: paths.Locations, workspace: str) -> None:
    """Record ``workspace`` as running (a short operation)."""
    with hold(locs, workspace):
        pass


def release(locs: paths.Locations, workspace: str) -> None:
    with hold(locs, workspace, release=True):
        pass
