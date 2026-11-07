"""Start and stop a whole project (workspace): every member's conversation and the lead.

Shared by ``rub up``/``rub down`` and the board's project start/stop (002 US3, FR-024), so both
behave alike. Each member's conversation goes through the shared launch module; side windows
are added for every member that has a session.
"""

from __future__ import annotations

import contextlib
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from rubban import paths
from rubban.config import models as cfg
from rubban.launch import conversation as conv
from rubban.launch import lead as lead_mod
from rubban.launch import lock, resumable, tmux
from rubban.store import repo


@dataclass(frozen=True)
class MemberStart:
    """One member's outcome key (``cli:up.member.*``) and, for a refusal that names something,
    what it names: for ``folder_held`` the holding conversation and its project."""

    outcome: str
    detail: dict[str, object] = field(default_factory=dict[str, object])


def _holder(conn: sqlite3.Connection, exc: conv.LaunchRefusedError) -> dict[str, object]:
    holder = exc.params.get("conversation")
    if exc.code != "folder_held" or not isinstance(holder, str):
        return {}
    c = repo.get_conversation(conn, holder)
    return {"conversation": holder, "project": c.workspace if c is not None else None}


def start_member(
    locs: paths.Locations,
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    member: cfg.Member,
    origin: str = "cli",
    resume: str | None = None,
) -> MemberStart:
    """Start (or keep) one member's conversation and its side windows.

    002: a member's session is a conversation started through the shared launch module (the
    board uses the same one), so `rub up` and "New conversation" behave alike (research R5).
    With ``resume`` (a conversation id, see ``last_resumable``) that conversation is resumed
    instead ("resumed")."""
    if not member.path.is_dir():
        return MemberStart("missing_path")
    if conv.running_in_window(conn, ws, member.name) is not None:
        outcome = "running"
    else:
        try:
            if resume is not None:
                conv.resume(locs, conn, ws, resume, origin=origin)
            else:
                conv.start(locs, conn, ws, member=member.name, origin=origin)
        except conv.LaunchRefusedError as exc:
            return MemberStart(refusal_outcome(exc.code), _holder(conn, exc))
        outcome = "resumed" if resume is not None else "started"
    # Side windows are a launch too (012 FR-015): under the launch guard, for the member as
    # the project file says now, never for one archived or removed meanwhile.
    try:
        with conv.launch_guard(locs, ws.name, member.name):
            current = conv.fresh_workspace(locs, ws, member.name).member(member.name)
            assert current is not None  # require_active found it
            conv.add_side_windows(conn, ws, current, tmux.session_name(ws.name, member.name))
    except conv.LaunchRefusedError as exc:
        return MemberStart(refusal_outcome(exc.code))
    except lock.WorkspaceLockedError:
        return MemberStart(refusal_outcome("launch_busy"))
    return MemberStart(outcome)


# Launch refusals with their own `rub up` outcome key (cli:up.member.*); any other refusal is
# "failed:<code>" with its real code (contracts/service-api.md), never a guessed tmux failure.
_UP_REFUSALS = {
    "missing_path": "missing_path",
    "name_clash": "clash",
    "folder_held": "folder_held",
    "tmux_failed": "tmux_failed",
    "brief_invalid": "brief_invalid",
}
FAILED = "failed"  # outcome "failed:<code>": the catalogue key is cli:up.member.failed
# Every outcome key a member start can report (the catalogue test reads this list).
MEMBER_OUTCOMES = ("started", "running", "resumed", "started_new", "clash", "missing_path",
                   "folder_held", "tmux_failed", "brief_invalid", FAILED)  # fmt: skip


def refusal_outcome(code: str) -> str:
    return _UP_REFUSALS.get(code, f"{FAILED}:{code}")


@dataclass
class ProjectStart:
    members: dict[str, str] = field(default_factory=dict[str, str])  # name -> outcome key
    lead: str | None = None  # outcome key, None when the lead was not asked for
    # name -> what a refusal names (folder_held: {"conversation", "project"}); refusals only
    detail: dict[str, dict[str, object]] = field(default_factory=dict[str, dict[str, object]])


def start_project(
    locs: paths.Locations,
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    *,
    origin: str = "cli",
    no_lead: bool = False,
    only: list[str] | None = None,
    resume_last: bool = False,
    all_members: bool = False,
) -> ProjectStart:
    """Start (or keep) the lead, and the members named in ``only`` or, with ``all_members``,
    every member (011 FR-015: otherwise a member starts when a conversation calls it); the
    caller holds the project's lock. A board start honours ``board.start_conversations``
    (FR-018). With ``resume_last`` each one resumes its most recent resumable conversation, or
    starts a new one when there is none ("started_new")."""
    if origin == "board" and not ws.board.start_conversations:
        raise conv.LaunchRefusedError("board_start_disabled")
    conv.require_active(ws, None)  # FR-021 (each launch checks the file again, FR-015)
    version = conv.claude_version() if resume_last else None
    result = ProjectStart()
    # 011 FR-015: members start when a conversation calls them; a project with no lead has
    # nothing to call them, so its start starts them (as before 011).
    all_members = all_members or not ws.lead.enabled
    for m in ws.members:
        if not all_members and not (only and m.name in only):
            continue
        if m.archived_at is not None and not (only and m.name in only):
            continue  # FR-015: an archived agent is not started (named, it is refused)
        cid = last_resumable(conn, ws, m.name, version) if resume_last else None
        try:
            started = start_member(locs, conn, ws, m, origin, resume=cid)
        except tmux.TmuxError as exc:
            started = MemberStart("clash" if exc.code == "name_clash" else "tmux_failed")
        result.members[m.name] = resume_outcome(started.outcome, resume_last, cid)
        if started.detail:
            result.detail[m.name] = started.detail
    if ws.lead.enabled and not no_lead and not only:
        cid = last_resumable(conn, ws, None, version) if resume_last else None
        lead = lead_mod.start(locs, conn, ws, origin=origin, resume=cid, bootstrap=True)
        result.lead = resume_outcome(lead.outcome, resume_last, cid)
        if lead.detail:
            result.detail[lead_mod.LEAD] = lead.detail
    return result


def resume_outcome(outcome: str, resume_last: bool, cid: str | None) -> str:
    """A new conversation started because nothing could be resumed says so."""
    return "started_new" if resume_last and cid is None and outcome == "started" else outcome


def last_resumable(
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    member: str | None,
    claude_version: tuple[int, ...] | None,
) -> str | None:
    """The member's (None: the lead's) most recently active stopped conversation in its own
    folder, in an open ticket, that ``resumable.check`` reports as available; None when there
    is none. A closed or archived ticket's thread is never resumed by a start."""
    page = repo.list_conversations(
        conn, workspaces=[ws.name], member=member, lead_only=member is None, states=["stopped"]
    )
    items = list(page.items)
    while page.next_cursor is not None:
        page = repo.list_conversations(
            conn, workspaces=[ws.name], member=member, lead_only=member is None,
            states=["stopped"], cursor=page.next_cursor,
        )  # fmt: skip
        items += page.items
    for c in sorted(items, key=lambda c: (c.last_activity_at, c.id), reverse=True):
        t = repo.get_ticket(conn, c.ticket_id) if c.ticket_id else None
        if t is not None and t.state != "open":
            continue
        if c.worktree is None and resumable.check(c, claude_version).value == "available":
            return c.id
    return None


@dataclass
class ProjectStop:
    killed: list[str] = field(default_factory=list[str])  # tmux sessions ended
    # FR-072: conversations in separate copies this stop ended; each copy stays, the user's.
    copies: list[dict[str, object]] = field(default_factory=list[dict[str, object]])


def stop_sessions(
    conn: sqlite3.Connection,
    project: str,
    name: str,
    origin: str,
    locs: paths.Locations | None,
    result: ProjectStop,
) -> None:
    """End one member's (or the lead's) sessions under its launch lock: the tmux session, its
    launches and their conversations (stopped, with a lifecycle event)."""
    guard = lock.launching(locs, project, name) if locs else contextlib.nullcontext()
    with guard:
        session = tmux.session_name(project, name)
        if tmux.kill_session(session, project):
            result.killed.append(session)
        for launch in repo.active_launches(conn, project):
            if launch.name != name:
                continue
            current = repo.current_session(conn, launch.id)
            repo.end_launch(conn, launch.id, ended_by=repo.stop_source(origin))
            if current is not None and repo.mark_stopped(conn, current[0]):
                repo.add_lifecycle_event(conn, current[0], "stopped", origin)
                c = repo.get_conversation(conn, current[0])
                if c is not None and c.worktree and c.folder:
                    result.copies.append({
                        "conversation": c.id, "member": c.member, "worktree": c.worktree,
                        "copy_path": str(conv.copy_folder(Path(c.folder), c.worktree)),
                    })  # fmt: skip


def stop_project(
    conn: sqlite3.Connection,
    project: str,
    origin: str = "cli",
    locs: paths.Locations | None = None,
) -> ProjectStop:
    """End every session Rubban started for ``project``; conversations become stopped and
    their records stay. Returns the tmux sessions ended. The caller holds the project lock.

    Needs only the name: Rubban's ownership tags and the state database say what to stop, so
    a project whose definition was removed or broke while it ran can still be stopped. With
    ``locs``, each member's sessions end under that member's launch lock, so a conversation
    starting at the same moment either finishes first (and is stopped) or starts after
    (and is recorded as running) — never a live process recorded as stopped (Codex G005-1)."""
    result = ProjectStop()

    def stop_one(name: str) -> None:
        stop_sessions(conn, project, name, origin, locs, result)

    names = sorted(
        {s.member or "" for s in tmux.owned_sessions(project)}
        | {lch.name for lch in repo.active_launches(conn, project)}
    )
    for name in names:
        stop_one(name)
    # Anything left with the project's tag (e.g. a member started again while another was
    # being stopped) is stopped the same way, under that member's launch lock and with its
    # launches ended: a killed process never stays recorded as running (Codex final-3).
    for s in tmux.owned_sessions(project):
        stop_one(s.member or "")
    result.killed += tmux.kill_owned(project)  # sessions without a member tag
    return result
