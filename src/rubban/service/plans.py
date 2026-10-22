"""Plan documents of lead plan conversations (FR-045; Constitution VI, the plan exception).

A lead plan launch writes its plans into ``<lead folder>/plans/<launch_id>/`` (``plansDirectory``).
Claude Code only honours a plans folder inside the session's project root (measured S3), and only
the lead's folder is Rubban's, so members' plan files are never captured: a member's plan is its
final reply. On each verified Stop and each board open, the newest ``*.md`` in that folder written
while the conversation owned the launch becomes the conversation's latest version, as an
owner-only copy in ``<state>/plans/versions/<conversation_id>/<sha256>.md``.

* The folder is reached one directory descriptor at a time from Rubban's state folder, never
  through a link, so a session that swaps a folder for a link cannot redirect a read or a delete.
* Work is bounded: at most ``MAX_ENTRIES`` names are looked at and ``MAX_BYTES + 1`` bytes read.
* A version's time is its source file's modified time, so retention judges the document itself:
  a file older than the project's age limit is never captured, and an expired version does not
  come back while its source sits unchanged.
* At most ``MAX_VERSIONS`` are kept; the clear action removes them and the source files the
  conversation owns, never a later conversation's (after ``/clear`` one launch serves several).

Nothing else a session writes is read or kept.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
import sqlite3
import stat
from collections.abc import Generator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from rubban import paths
from rubban.launch import lock, settings
from rubban.service import attachments
from rubban.store import repo

MAX_BYTES = 256 * 1024  # kept per version; a longer plan is cut and marked truncated
MAX_VERSIONS = 20
MAX_ENTRIES = 1000  # names looked at per scan; a folder with more is not read further
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


@dataclass(frozen=True)
class _Found:
    name: str
    sha256: str
    data: bytes  # at most MAX_BYTES, cut at a character boundary
    size: int
    truncated: bool
    written_at: str  # the source file's modified time


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).isoformat(timespec="microseconds")


@contextlib.contextmanager
def _folder(
    locs: paths.Locations, launch: repo.Launch, *, parent: bool = False
) -> Generator[int | None]:
    """A descriptor of ``<lead folder>/plans/<launch>`` (or of ``plans`` with ``parent``),
    opened component by component from the state folder without following any link; None for
    a member launch or when any step is missing or is not a real directory."""
    if launch.kind != "lead_session":
        yield None
        return
    parts = [*locs.lead_dir(launch.workspace).relative_to(locs.state).parts,
             settings.PLANS_FOLDER, launch.id]  # fmt: skip
    if parent:
        parts.pop()
    fds: list[int] = []
    try:
        fds.append(os.open(locs.state, _DIR))
        for part in parts:
            fds.append(os.open(part, _DIR, dir_fd=fds[-1]))
    except OSError:
        for fd in fds:
            os.close(fd)
        yield None
        return
    try:
        yield fds[-1]
    finally:
        for fd in fds:
            os.close(fd)


def _read(dir_fd: int, name: str, written_at: str) -> _Found | None:
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    except OSError:
        return None  # a link, or gone since it was listed
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None
        kept = bytearray()
        while len(kept) <= MAX_BYTES and (chunk := os.read(fd, MAX_BYTES + 1 - len(kept))):
            kept += chunk
    finally:
        os.close(fd)
    truncated = len(kept) > MAX_BYTES
    data = bytes(kept[:MAX_BYTES])
    if truncated:  # never end on half a character
        data = data.decode("utf-8", "ignore").encode("utf-8")
    size = max(st.st_size, len(kept))
    return _Found(name, hashlib.sha256(data).hexdigest(), data, size, truncated, written_at)


def _owned(sessions: list[tuple[str, str, str | None]], conversation_id: str, mtime: float) -> bool:
    """Written while ``conversation_id`` owned the launch: from its from_at up to its to_at."""
    return any(
        cid == conversation_id
        and datetime.fromisoformat(start).timestamp() <= mtime
        and (end is None or mtime < datetime.fromisoformat(end).timestamp())
        for cid, start, end in sessions
    )


def _entries(dir_fd: int) -> list[tuple[str, float]]:
    """(name, modified time) of the regular ``*.md`` files directly in the folder, bounded."""
    out: list[tuple[str, float]] = []
    with os.scandir(dir_fd) as it:
        for n, e in enumerate(it):
            if n >= MAX_ENTRIES:
                break
            if e.name.endswith(".md") and e.is_file(follow_symlinks=False):
                with contextlib.suppress(OSError):
                    out.append((e.name, e.stat(follow_symlinks=False).st_mtime))
    return out


_VERSIONS = ("plans", "versions")  # <state>/plans/versions/<conversation>/<sha256>.md


@contextlib.contextmanager
def _versions(
    locs: paths.Locations, conversation_id: str, *, create: bool = False
) -> Generator[int | None]:
    """The conversation's version folder, reached step by step from Rubban's state folder
    without following a link (Codex final-5); None when it does not exist."""
    stack = contextlib.ExitStack()
    try:
        fd: int | None = stack.enter_context(
            paths.dir_at(locs.state, *_VERSIONS, conversation_id, create=create)
        )
    except FileNotFoundError:
        fd = None
    with stack:
        yield fd


def _guarded(
    locs: paths.Locations, conversation_id: str
) -> contextlib.AbstractContextManager[None]:
    """One capture or clear of a conversation's plans at a time, across threads and processes:
    a capture that read a plan never lands after the record was cleared (Codex final-4)."""
    return lock.config(locs, f".plans-{conversation_id}")


def capture(
    conn: sqlite3.Connection,
    locs: paths.Locations,
    launch_id: str,
    conversation_id: str,
    max_age_days: int | None = None,
) -> repo.PlanVersion | None:
    """Make the launch's newest plan written while ``conversation_id`` owned it the latest
    version of that conversation; None when nothing changed. ``max_age_days`` (the project's
    limit; None when unknown) skips a document too old to keep."""
    with _guarded(locs, conversation_id):
        return _capture(conn, locs, launch_id, conversation_id, max_age_days)


def _capture(
    conn: sqlite3.Connection,
    locs: paths.Locations,
    launch_id: str,
    conversation_id: str,
    max_age_days: int | None,
) -> repo.PlanVersion | None:
    launch = repo.get_launch(conn, launch_id)
    if launch is None:
        return None
    sessions = repo.launch_sessions(conn, launch_id)
    cutoff = None
    if max_age_days is not None:
        cutoff = (datetime.now(UTC) - timedelta(days=max_age_days)).timestamp()
    with _folder(locs, launch) as dir_fd:
        if dir_fd is None:
            return None
        mine = [
            (mtime, name)
            for name, mtime in _entries(dir_fd)
            if _owned(sessions, conversation_id, mtime) and (cutoff is None or mtime >= cutoff)
        ]
        if not mine:
            return None
        mtime, name = max(mine)
        found = _read(dir_fd, name, _iso(mtime))
    if found is None:
        return None
    versions = repo.plan_versions(conn, conversation_id)
    if versions and versions[0].sha256 == found.sha256:
        return None  # already the latest
    if any(v.sha256 == found.sha256 for v in versions):
        # Back to earlier content (A -> B -> A): that version is the latest again.
        repo.touch_plan_version(conn, conversation_id, found.sha256, found.written_at)
        return repo.plan_versions(conn, conversation_id)[0]
    with _versions(locs, conversation_id, create=True) as fd:
        assert fd is not None
        paths.write_at(fd, f"{found.sha256}.md", found.data)
    repo.add_plan_version(
        conn, conversation_id, sha256=found.sha256, name=found.name, size=found.size,
        truncated=found.truncated, captured_at=found.written_at,
    )  # fmt: skip
    for old in repo.plan_versions(conn, conversation_id)[MAX_VERSIONS:]:
        _drop(conn, locs, old)
    return repo.plan_versions(conn, conversation_id)[0]


def capture_open(
    conn: sqlite3.Connection,
    locs: paths.Locations,
    conversation_id: str,
    max_age_days: int | None = None,
) -> None:
    """On board open: capture from the launch this conversation is running in now, if any."""
    for lid in repo.conversation_launches(conn, conversation_id):
        launch = repo.get_launch(conn, lid)
        current = repo.current_session(conn, lid) if launch is not None else None
        live = launch is not None and launch.ended_at is None
        if live and current is not None and current[0] == conversation_id:
            capture(conn, locs, lid, conversation_id, max_age_days)


def _drop(conn: sqlite3.Connection, locs: paths.Locations, v: repo.PlanVersion) -> None:
    repo.delete_plan_version(conn, v.conversation_id, v.sha256)
    with (
        contextlib.suppress(OSError, paths.UnsafeLocationError),
        _versions(locs, v.conversation_id) as fd,
    ):
        if fd is not None:
            os.unlink(f"{v.sha256}.md", dir_fd=fd)


def expire(
    conn: sqlite3.Connection, locs: paths.Locations, conversation_id: str, max_age_days: int
) -> int:
    """Remove versions whose document is older than the project's age limit; never adds
    anything to the record. The source stays old, so it is not captured again."""
    cutoff = datetime.now(UTC) - timedelta(days=max_age_days)
    gone = [
        v
        for v in repo.plan_versions(conn, conversation_id)
        if datetime.fromisoformat(v.captured_at) < cutoff
    ]
    for v in gone:
        _drop(conn, locs, v)
    return len(gone)


def latest(
    conn: sqlite3.Connection,
    locs: paths.Locations,
    conversation_id: str,
    max_age_days: int | None,
) -> tuple[repo.PlanVersion, str] | None:
    """The newest kept version and its text. Unknown limits (None) never delete."""
    if max_age_days is not None:
        expire(conn, locs, conversation_id, max_age_days)
    for v in repo.plan_versions(conn, conversation_id):
        text = read_text(locs, v)
        if text is not None:
            return v, text
    return None


def read_text(locs: paths.Locations, v: repo.PlanVersion) -> str | None:
    try:
        with _versions(locs, v.conversation_id) as fd:
            data = paths.read_at(fd, f"{v.sha256}.md", MAX_BYTES) if fd is not None else None
    except OSError, paths.UnsafeLocationError:
        return None
    return data[:MAX_BYTES].decode("utf-8", "replace") if data is not None else None


def clear(conn: sqlite3.Connection, locs: paths.Locations, conversation_id: str) -> None:
    """The clear action: every version and its copy, and the source documents this
    conversation owns. A launch folder goes whole only when no other conversation used the
    launch; otherwise only the files written while this one owned it."""
    with _guarded(locs, conversation_id):
        _clear(conn, locs, conversation_id)


def _clear(conn: sqlite3.Connection, locs: paths.Locations, conversation_id: str) -> None:
    repo.clear_plan_versions(conn, conversation_id)
    with (
        contextlib.suppress(OSError, paths.UnsafeLocationError),  # never through a link
        paths.dir_at(locs.state, *_VERSIONS) as fd,
    ):
        shutil.rmtree(conversation_id, dir_fd=fd)
    for lid in repo.conversation_launches(conn, conversation_id):
        launch = repo.get_launch(conn, lid)
        if launch is None:
            continue
        sessions = repo.launch_sessions(conn, lid)
        if all(cid == conversation_id for cid, _s, _e in sessions):
            with _folder(locs, launch, parent=True) as plans_fd:
                if plans_fd is not None:
                    with contextlib.suppress(OSError):
                        shutil.rmtree(lid, dir_fd=plans_fd)  # never follows a link
            continue
        with _folder(locs, launch) as dir_fd:
            if dir_fd is None:
                continue
            for name, mtime in _entries(dir_fd):
                if _owned(sessions, conversation_id, mtime):
                    with contextlib.suppress(OSError):
                        os.unlink(name, dir_fd=dir_fd)


def clear_record(
    conn: sqlite3.Connection,
    locs: paths.Locations,
    conversation_id: str,
    *,
    attachment_folder: bool = True,
) -> int:
    """The one clear action (FR-035), whatever asks for it (a conversation, its thread, the
    room, the CLI): the record and its search entries, its plan documents and their sources,
    the review marks that pointed at them (Codex final-8), every image attached to its
    messages, sent or not (006 R6), its usage readings (008 research U4; the account's plan
    windows stay), its file versions, notes and marks (007), and its past board locks (006; an
    open lock stays, so clearing never unlocks). Returns the messages removed.
    ``attachment_folder`` False leaves the images' folder to the caller
    (``attachments.remove_folder``: the service runs it off the event loop)."""
    removed = repo.clear_conversation(conn, conversation_id)
    attachments.delete_for_conversation(conn, locs, conversation_id, folder=attachment_folder)
    clear(conn, locs, conversation_id)
    repo.clear_reviews(conn, conversation_id)
    repo.clear_usage(conn, conversation_id)
    repo.clear_workbench(conn, conversation_id)  # 007: its file versions, notes and marks
    repo.clear_session_locks(conn, conversation_id)  # 006: its past locks (an open one stays)
    return removed
