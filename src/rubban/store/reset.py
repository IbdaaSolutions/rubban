"""Deleting removed records and resetting Rubban (012 FR-031 to FR-034, research R10, R11).

Both delete only inside Rubban's own folders, through descriptors of them (``paths.dir_at``,
``rmtree`` with ``dir_fd``: never through a link). No member folder and no chosen lead folder is
ever opened (Principle II); no Claude Code file is read (Principle I).

**Purge** (:func:`purge`): ``repo.purge_removed`` in one transaction, then the files of what it
deleted (plan copies and images per conversation, a removed project's state folder).

**Reset** (:func:`run`), research R11:

1. ``<state>/reset.json`` (``phase: stopping``) is written first. It is the crash record and the
   "reset pending" marker: every shared barrier attempt made after it is refused
   (``lock.reset_barrier``), so new work cannot slip in while the reset waits for the work
   already under way (``flock`` has no writer preference).
2. The barrier is taken exclusively (waiting for that work), then every project is stopped and
   every Rubban-tagged tmux session verified gone. One left (or tmux unreadable): the marker is
   removed, nothing is deleted, :class:`ResetBlockedError` names it (SC-008).
3. ``phase: deleting``: every row of every table in one transaction (schema and version kept),
   then Rubban's files and its project and launch locks. ``rubban.toml`` (host settings) is kept.
4. The marker goes. At service start :func:`finish_interrupted` finishes a ``deleting`` reset
   and reports (and clears) an interrupted ``stopping`` one, which deleted nothing.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import shutil
import sqlite3
import stat
import time
from collections.abc import Callable, Generator, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

from rubban import paths
from rubban.launch import lock, tmux
from rubban.store import repo

RESET_FILE = lock.RESET_MARKER  # in the state folder (data-model.md "Files")
DRAIN_TIMEOUT = 60.0  # seconds the reset waits for work under way to finish

# What a reset deletes, relative to Rubban's folders (R11 step 3). The service's own files
# (database, pid, addresses, log, locks, the barrier) stay: the database keeps its schema.
_CONFIG_FOLDERS = ("workspaces", "briefs")
_CONFIG_FILES = ("spaces.toml",)
_STATE_FOLDERS = ("workspaces", "plans", "spool", "attachments", "running", "briefs", "tmp")
# In ``<state>/locks``: the project holds, launch and project-file locks go; these stay (the
# service's lock and the reset's own; the barrier is ``<state>/reset.lock``, outside it).
_KEPT_LOCKS = ("service.lock", "reset-run.lock")
# Listed as kept (FR-032): the host settings and the private-data denylist (read by the
# repository's own check, never by Rubban) are never deleted.
KEPT = ("rubban.toml", "private-denylist.txt")

type Phase = Literal["stopping", "deleting"]


class ResetBlockedError(RuntimeError):
    """A session did not stop (or tmux could not be read): nothing was deleted (SC-008)."""

    def __init__(self, sessions: list[str], *, unknown: bool = False) -> None:
        super().__init__(", ".join(sessions) or "unknown")
        self.sessions = sessions
        self.unknown = unknown


class ResetBusyError(RuntimeError):
    """A reset already runs, or work under way did not finish in time: nothing was done."""


# --- files ---------------------------------------------------------------------------------------


def _remove(root: Path, parent: tuple[str, ...], name: str) -> None:
    """``root/parent…/name`` gone, file or folder, never through a link; missing is fine."""
    with (
        contextlib.suppress(FileNotFoundError, NotADirectoryError, paths.UnsafeLocationError),
        paths.dir_at(root, *parent) as fd,
    ):
        st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if stat.S_ISDIR(st.st_mode):
            shutil.rmtree(name, dir_fd=fd)  # never follows a link
        else:
            os.unlink(name, dir_fd=fd)


def purge_files(locs: paths.Locations, purged: repo.Purged) -> None:
    """After ``purge_removed`` committed: each purged conversation's plan copies and images, and
    each purged project's state folder and brief (Rubban's folders only)."""
    for cid in purged.conversations or []:
        _remove(locs.state, ("plans", "versions"), cid)
        _remove(locs.state, ("attachments",), cid)
    for ws in purged.workspaces or []:
        _remove(locs.state, ("workspaces",), ws)
        _remove(locs.state, ("briefs",), ws)
        _remove(locs.config, ("briefs",), ws)


def purge(
    conn: sqlite3.Connection,
    locs: paths.Locations,
    *,
    workspace: str | None = None,
    agent: str | None = None,
    project: str | None = None,
) -> repo.Purged:
    """Delete removed records (every removed agent and project, or just the one named): rows in
    one transaction, then their files."""
    purged = repo.purge_removed(conn, workspace=workspace, agent=agent, project=project)
    purge_files(locs, purged)
    return purged


# --- the reset marker ----------------------------------------------------------------------------


def status(locs: paths.Locations) -> dict[str, Any] | None:
    """The reset under way (``{started_at, phase, by}``), or None. An unreadable marker still
    means a reset is under way (``phase: stopping``): never "none" (Principle V)."""
    try:
        raw = (locs.state / RESET_FILE).read_bytes()
    except FileNotFoundError:
        return None
    except OSError:
        return {"started_at": None, "phase": "stopping", "by": None}
    try:
        data = json.loads(raw)
    except ValueError:
        return {"started_at": None, "phase": "stopping", "by": None}
    if not isinstance(data, dict) or cast(dict[str, Any], data).get("phase") not in (
            "stopping", "deleting"):  # fmt: skip
        return {"started_at": None, "phase": "stopping", "by": None}
    return cast(dict[str, Any], data)


def in_progress(locs: paths.Locations) -> bool:
    return (locs.state / RESET_FILE).exists()


def _write_marker(locs: paths.Locations, phase: Phase, started_at: str, by: str | None) -> None:
    data = json.dumps({"started_at": started_at, "phase": phase, "by": by}).encode()
    tmp = locs.state / f".{RESET_FILE}.tmp"
    paths.write_private_file(tmp, data)
    os.replace(tmp, locs.state / RESET_FILE)  # owner-only (0600), replaced atomically


def _clear_marker(locs: paths.Locations) -> None:
    with contextlib.suppress(FileNotFoundError):
        (locs.state / RESET_FILE).unlink()


# --- stopping ------------------------------------------------------------------------------------


def live_sessions() -> list[str]:
    """Every Rubban-tagged tmux session (main, partner and rub console servers). No tmux binary
    means no session can exist (``[]``); any other TmuxError propagates: not knowing is never
    "none" (Principle V)."""
    try:
        found = [s.name for s in tmux.list_sessions() if s.workspace]
        with tmux.partner_server():
            found += [s.name for s in tmux.list_sessions() if s.workspace]
        found += tmux.console_sessions()
    except tmux.TmuxError as exc:
        if exc.code == "tmux_missing":
            return []
        raise
    return sorted(set(found))


def stop_everything(conn: sqlite3.Connection, locs: paths.Locations, origin: str) -> None:
    """Every project stopped, as ``rub down --all`` does, by name: running records, tagged
    sessions and launches still open. Failures are left to the verification that follows."""
    from rubban.launch import project as project_mod  # here: it reaches the launch layer

    names = set(lock.running(locs))
    with contextlib.suppress(tmux.TmuxError):
        names |= {s.workspace for s in tmux.list_sessions() if s.workspace}
    names |= {
        str(r["workspace"])
        for r in conn.execute("SELECT DISTINCT workspace FROM launch_record WHERE ended_at IS NULL")
    }
    for name in sorted(names):
        with (
            contextlib.suppress(lock.WorkspaceLockedError, tmux.TmuxError, OSError),
            lock.hold(locs, name, release=True),
        ):
            project_mod.stop_project(conn, name, origin, locs)
    # Every rub console too (FR-032a), as the service ends them at its start: the program, then
    # its session on the consoles' server. A console the service still tracks is forgotten at
    # its next tick (its pane is gone).
    from rubban.service import console as console_mod  # here: the service's own stop path

    console_mod.kill_leftovers()


# --- deleting ------------------------------------------------------------------------------------


def _tables(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        " AND name NOT LIKE 'record_fts%'"
    ).fetchall()
    return [str(r[0]) for r in rows]


def delete_rows(conn: sqlite3.Connection) -> None:
    """Every row of every table, in one transaction (schema and ``user_version`` kept). The
    foreign keys are checked at commit, when nothing is left to point at anything."""
    with repo.transaction(conn):
        conn.execute("PRAGMA defer_foreign_keys = ON")
        for table in _tables(conn):
            conn.execute(f'DELETE FROM "{table}"')  # noqa: S608 - names from sqlite_master
        conn.execute("INSERT INTO record_fts (record_fts) VALUES ('delete-all')")
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # gone from every file


def delete_files(locs: paths.Locations) -> None:
    """Rubban's own files of R11 step 3; ``rubban.toml`` stays."""
    for name in _CONFIG_FOLDERS + _CONFIG_FILES:
        _remove(locs.config, (), name)
    for name in _STATE_FOLDERS:
        _remove(locs.state, (), name)
    with contextlib.suppress(OSError):
        for entry in os.listdir(locs.state):
            if entry.startswith("rename-") and entry.endswith(".json"):
                _remove(locs.state, (), entry)
    with contextlib.suppress(OSError):
        for entry in os.listdir(locs.state / "locks"):
            if entry.endswith(".lock") and entry not in _KEPT_LOCKS:
                _remove(locs.state, ("locks",), entry)


def _delete(conn: sqlite3.Connection, locs: paths.Locations) -> None:
    delete_rows(conn)
    delete_files(locs)


# --- the reset -----------------------------------------------------------------------------------


@contextlib.contextmanager
def _running(locs: paths.Locations) -> Generator[None]:
    """Held for a whole reset, so a service starting meanwhile never takes the live reset's
    marker for one a crash left (``finish_interrupted``). ResetBusyError when held."""
    paths.ensure_private_dir(locs.state / "locks")
    fd = os.open(locs.state / "locks" / "reset-run.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
                 paths.FILE_MODE)  # fmt: skip
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ResetBusyError("a reset is under way") from exc
        yield
    finally:
        os.close(fd)


@dataclass(frozen=True)
class Done:
    kept: tuple[str, ...] = KEPT


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@contextlib.contextmanager
def _exclusive(locs: paths.Locations, timeout: float) -> Generator[None]:
    """The barrier, exclusively: waits (up to ``timeout``) for work under way; new work is
    already refused by the marker."""
    deadline = time.monotonic() + timeout
    with contextlib.ExitStack() as stack:
        while True:
            try:
                stack.enter_context(lock.reset_barrier(locs, "exclusive"))
                break
            except lock.BarrierBusyError:
                if time.monotonic() >= deadline:
                    raise ResetBusyError("work under way did not finish") from None
                time.sleep(0.05)
        yield


def run(
    conn: sqlite3.Connection,
    locs: paths.Locations,
    *,
    by: str | None,
    origin: str = "cli",
    on_phase: Callable[[str], None] | None = None,
    stop: Callable[[], None] | None = None,
    alive: Callable[[], Iterable[str]] | None = None,
    drain_timeout: float = DRAIN_TIMEOUT,
) -> Done:
    """Reset Rubban (R11). Raises ResetBusyError (one runs already, or work did not drain) or
    ResetBlockedError (a session left: nothing deleted), with the marker removed either way."""
    paths.ensure_private_dir(locs.state)
    with _running(locs):
        return _run(conn, locs, by=by, origin=origin, on_phase=on_phase, stop=stop, alive=alive,
                    drain_timeout=drain_timeout)  # fmt: skip


def _run(
    conn: sqlite3.Connection,
    locs: paths.Locations,
    *,
    by: str | None,
    origin: str,
    on_phase: Callable[[str], None] | None,
    stop: Callable[[], None] | None,
    alive: Callable[[], Iterable[str]] | None,
    drain_timeout: float,
) -> Done:
    started = _now()
    try:
        fd = os.open(locs.state / RESET_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     paths.FILE_MODE)  # fmt: skip
    except FileExistsError as exc:
        raise ResetBusyError("a reset is under way") from exc
    os.close(fd)
    deleting = False
    try:
        _write_marker(locs, "stopping", started, by)  # the "reset pending" marker
        if on_phase:
            on_phase("stopping")
        with _exclusive(locs, drain_timeout):
            (stop or (lambda: stop_everything(conn, locs, origin)))()
            try:
                left = list((alive or live_sessions)())
            except tmux.TmuxError as exc:
                raise ResetBlockedError([], unknown=True) from exc
            if left:
                raise ResetBlockedError(left)
            _write_marker(locs, "deleting", started, by)
            deleting = True
            if on_phase:
                on_phase("deleting")
            _delete(conn, locs)
    finally:
        if not deleting:
            _clear_marker(locs)
    _clear_marker(locs)
    return Done()


def finish_interrupted(conn: sqlite3.Connection, locs: paths.Locations) -> str | None:
    """At service start (R11): a reset cut while ``deleting`` is finished (``"finished"``); one
    cut while ``stopping`` deleted nothing, its marker goes and it is reported
    (``"interrupted"``). None when no reset was left."""
    if status(locs) is None:
        return None
    try:
        with _running(locs):  # held: the reset is live in another process, not cut short
            found = status(locs)
            if found is None:
                return None
            if found.get("phase") == "deleting":
                _delete(conn, locs)
                _clear_marker(locs)
                return "finished"
            _clear_marker(locs)
            return "interrupted"
    except ResetBusyError:
        return None
