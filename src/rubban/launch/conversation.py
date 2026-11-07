"""Start, resume, branch and stop conversations: one module for the CLI and the board (002 R5).

A conversation is Rubban's durable line of work with one member or the lead; each launch is one
real ``claude`` process working in it (research R1). Every entry point goes through ``_launch``:

* one policy check for board-originated launches (``board.start_conversations``, R18);
* one capability check against the installed Claude Code (FR-083);
* the launch record, the conversation link and the folder claim land in one transaction, so two
  starts in the same folder can never both win (FR-012, SC-006), and only then is tmux touched;
* a lifecycle event records who did what and how it ended (FR-017).

Rubban chooses the Claude session id of every new conversation (``--session-id``), resumes with
``--resume`` and branches with ``--resume … --fork-session --session-id`` (measured S1). It never
answers a prompt, never passes a mode other than plan, never writes into a member (II, IV).
"""

from __future__ import annotations

import functools
import json
import logging
import os
import sqlite3
import uuid
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Concatenate, cast

from rubban import paths, versioncheck
from rubban.config import brief
from rubban.config import models as cfg
from rubban.discovery import inheritance as inh
from rubban.launch import argv as argv_mod
from rubban.launch import lead as lead_mod
from rubban.launch import lock, settings, tmux
from rubban.store import repo
from rubban.store import tickets as tk

LEAD = argv_mod.LEAD_NAME
LAUNCH_ENV = "RUBBAN_LAUNCH"  # a launched session's own launch id (011 R6)
TOKEN_ENV = "RUBBAN_LAUNCH_TOKEN"  # noqa: S105 - the variable's name; its value is the secret
log = logging.getLogger("rubban.launch")


class LaunchRefusedError(RuntimeError):
    """A start that was refused before anything ran; ``code`` is a stable catalogue suffix."""

    def __init__(self, code: str, **params: object) -> None:
        super().__init__(code)
        self.code = code
        self.params = params


@dataclass(frozen=True)
class Started:
    conversation_id: str
    launch_id: str
    outcome: str  # "started", or "running" when the conversation was already running


def _claude_version() -> tuple[int, ...] | None:
    return versioncheck.check_tool("claude").found


# Overridable in tests; the real check runs `claude --version`.
claude_version: Callable[[], tuple[int, ...] | None] = _claude_version


# One `claude --version` per operation, not one per capability check and member (review W10):
# an operation (start, resume, branch, a lead plan with its members) reads it once, here.
_UNREAD = object()
_this_operation: ContextVar[object] = ContextVar("claude_version", default=_UNREAD)


@contextmanager
def _one_version_read() -> Generator[None]:
    if _this_operation.get() is not _UNREAD:
        yield  # an outer operation already read it
        return
    token = _this_operation.set(claude_version())
    try:
        yield
    finally:
        _this_operation.reset(token)


def _reads_version_once[**P, R](operation: Callable[P, R]) -> Callable[P, R]:
    @functools.wraps(operation)
    def run(*args: P.args, **kwargs: P.kwargs) -> R:
        with _one_version_read():
            return operation(*args, **kwargs)

    return run


def _version() -> tuple[int, ...] | None:
    known = _this_operation.get()
    return claude_version() if known is _UNREAD else cast(tuple[int, ...] | None, known)


def _require(*capabilities: str) -> None:
    found = _version()
    for cap in capabilities:
        if not versioncheck.supports(cap, found):
            raise LaunchRefusedError("unsupported", capability=cap)


lead_dir = lead_mod.lead_dir


def _folder(locs: paths.Locations, ws: cfg.Workspace, member: str | None) -> Path:
    """Where the session runs: the member's folder; for the lead, the folder the owner chose
    (``[lead] folder``, 012 FR-035) or Rubban's own lead folder."""
    if member is None:
        return ws.lead.folder if ws.lead.folder is not None else lead_dir(locs, ws.name)
    m = ws.member(member)
    if m is None:
        raise LaunchRefusedError("unknown_member", member=member)
    return m.path


def _excludes(member: cfg.Member) -> list[Path]:
    return inh.excludes_for(inh.scan(member.path), set(member.inherit))


def _real(folder: Path) -> str:
    return repo.canonical_folder(str(folder))  # the spelling folder claims use (G010-2)


def _own_lead_folder(locs: paths.Locations, ws: cfg.Workspace, folder: Path) -> bool:
    """``folder`` is Rubban's own lead folder (not one the owner chose)."""
    return _real(folder) == _real(lead_dir(locs, ws.name))


def _lead_excludes(ws: cfg.Workspace, folder: Path) -> list[Path]:
    """A lead in a chosen folder inherits only the files the owner kept (``[lead] inherit``,
    FR-036a); Rubban's own lead folder inherits nothing to exclude."""
    return inh.excludes_for(inh.scan(folder), set(ws.lead.inherit))


def _new_session_id() -> str:
    return str(uuid.uuid7())


type _LaunchFn[**P] = Callable[
    Concatenate[paths.Locations, sqlite3.Connection, cfg.Workspace, P], Started
]
# The brief a launch is given, decided from the project as it is at launch time (012 review
# ERROR-1): a value already decided under the launch guard, or a function of the fresh project.
type _BriefFor = Callable[[cfg.Workspace], brief.Given | None]


# --- the launch guard (012 plan design note 3, research R9, FR-015) ------------------------------


@contextmanager
def launch_guard(locs: paths.Locations, project: str, name: str) -> Generator[None]:
    """What every launch holds, in research R9's order: the reset barrier (shared), then the
    session's ``lock.launching`` (``name``: a member, ``LEAD``, or a partner shell's lock). A
    reset under way refuses it (``resetting``); another start of the same session past the
    wait raises ``lock.WorkspaceLockedError`` as before. Inside it, call ``fresh_workspace``."""
    try:
        with lock.reset_barrier(locs, "shared"), lock.launching(locs, project, name):
            yield
    except (lock.ResettingError, lock.BarrierBusyError) as exc:
        raise LaunchRefusedError("resetting") from exc


def require_active(ws: cfg.Workspace, member: str | None) -> None:
    """FR-015, FR-021: nothing starts in an archived project, nor for an archived agent or one
    no longer in the project (``member`` None: the lead)."""
    if ws.archived_at is not None:
        raise LaunchRefusedError("project_archived")
    if member is None:
        return
    m = ws.member(member)
    if m is None:
        raise LaunchRefusedError("agent_removed", member=member)
    if m.archived_at is not None:
        raise LaunchRefusedError("agent_archived", member=member)


def fresh_workspace(locs: paths.Locations, ws: cfg.Workspace, member: str | None) -> cfg.Workspace:
    """The project file as it is now, read inside the launch guard, with ``require_active``
    run on it: a ``Workspace`` loaded before an archive or removal can never launch (R9). A
    project file gone meanwhile is ``not_found``; one that no longer loads refuses with its
    code (never a launch from a definition Rubban cannot read)."""
    try:
        current = cfg.load_workspace(locs.workspaces / f"{ws.name}.toml", locs)
    except cfg.ConfigError as exc:
        if exc.code == "config_not_found":
            raise LaunchRefusedError("not_found") from exc
        raise LaunchRefusedError("config_invalid", reason=exc.code, detail=exc.detail) from exc
    except OSError as exc:
        raise LaunchRefusedError("config_invalid", reason=type(exc).__name__) from exc
    require_active(current, member)
    return current


def _folders_of(locs: paths.Locations, ws: cfg.Workspace) -> set[str]:
    """Every folder a project's threads run in, resolved: its members' and its lead's."""
    lead = ws.lead.folder if ws.lead.folder is not None else lead_dir(locs, ws.name)
    return {_real(p) for p in (*(m.path for m in ws.members), lead)}


def effective_folder_limit(
    locs: paths.Locations, folder: Path | str, *, current: cfg.Workspace
) -> int:
    """FR-018a: the lowest ``[tickets] folder_limit`` among the projects using the resolved
    ``folder`` (a member's or a lead's folder), archived projects left out. ``current`` (the
    launching project, freshly loaded) always counts, and stands for its own file. A project
    file that cannot be read is left out: its folders are not known."""
    target = _real(Path(folder))
    limit = current.tickets.folder_limit
    for name in cfg.list_workspaces(locs):  # archived projects left out (FR-021)
        if name == current.name:
            continue
        try:
            other = cfg.load_workspace(locs.workspaces / f"{name}.toml")
        except cfg.ConfigError, OSError:
            continue
        if target in _folders_of(locs, other):
            limit = min(limit, other.tickets.folder_limit)
    return limit


def _one_at_a_time[**P](launch: _LaunchFn[P]) -> _LaunchFn[P]:
    """One launch at a time per member session (CLI and service alike), under the launch guard,
    with the launch's own typed keywords: a misspelt one is a type error, never a TypeError
    inside the lock (W12)."""

    @functools.wraps(launch)
    def run(
        locs: paths.Locations, conn: sqlite3.Connection, ws: cfg.Workspace, /,
        *args: P.args, **kwargs: P.kwargs,
    ) -> Started:  # fmt: skip
        member = kwargs.get("member")
        try:
            with launch_guard(locs, ws.name, member if isinstance(member, str) else LEAD):
                return launch(locs, conn, ws, *args, **kwargs)
        except lock.WorkspaceLockedError as exc:
            raise LaunchRefusedError("launch_busy") from exc

    return run


def _launch_locked(
    locs: paths.Locations,
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    *,
    conversation: str | Callable[[cfg.Workspace], str],
    member: str | None,
    mode: str,
    origin: str,
    user_id: str | None,
    launch_mode: str,
    session_args: dict[str, object],
    event: str,
    folder: Path | None = None,
    model: str | None = None,
    side_windows: bool = True,
    plan_members: Sequence[str] = (),
    brief_given: brief.Given | _BriefFor | None = None,
    worktree: str | None = None,
    remote_control: bool | str | None = None,
    restarting: bool = False,
) -> Started:
    """``folder`` (resume, branch) is the conversation's recorded folder, never re-derived from
    today's config (FR-014). ``conversation`` is an existing id, or a factory that creates the
    conversation (from the project as it is now) inside the same transaction as the launch, so
    a refused start leaves nothing behind. ``mode`` is the conversation's start mode: plan mode
    is passed only to a new launch (a resume restores it, research F3), and a lead in plan mode
    writes its plans inside its own folder (S3). ``worktree`` (a member's opt-in only) runs it
    in Claude Code's own copy: the session starts in the member's folder with ``--worktree``, in
    window ``wt-<slug>``, and the folder claim is on the copy, so the member's own folder stays
    free (FR-073).
    ``remote_control`` is a one-off choice for this launch; None follows the member's (or the
    lead's) setting, then the project's (D-27). A string turns it on with that session title.
    ``restarting``: the relaunch of a Restart (006 R5), whose failure is the launch's, not the
    conversation's: it stays resumable, so it is never marked or logged "resume failed".

    Called only under ``launch_guard`` (``_launch``, or a caller holding it): the project file
    is read again here and ``require_active`` run on it (012 FR-015), and the folder's limit is
    the lowest of every project using it (FR-018a). Everything after that reads the project
    as it is now, never the caller's copy (012 review ERROR-1): the member's folder, settings,
    brief tick, model and Remote Control, the board switch and a separate copy's opt-in
    (Constitution II v1.5.0). ``brief_given`` may be a function of that fresh project."""
    name = member or LEAD
    ws = fresh_workspace(locs, ws, member)  # looked up at call time (tests widen its window)
    _policy(ws, origin)
    if worktree is not None:
        _copy_allowed(ws, member, worktree)  # the opt-in as recorded now, not as the caller saw
    try:
        argv_mod.claude_executable()  # before anything is recorded
    except argv_mod.ClaudeMissingError as exc:
        raise LaunchRefusedError("claude_missing") from exc
    # Everything that can refuse is decided before anything is recorded, so a refusal never
    # leaves a launch, a claim or "running" behind (Codex final-1): e.g. resuming the
    # conversation of a member since removed from the project.
    member_cfg = _member(ws, member) if member is not None else None
    if brief_given is not None and not isinstance(brief_given, brief.Given):
        brief_given = brief_given(ws)
    folder = folder or _folder(locs, ws, member)
    own_lead = member is None and _own_lead_folder(locs, ws, folder)
    if own_lead:
        # Rubban's own lead folder must exist; stale files in it are removed only once this
        # launch holds the folder, so a refused second lead never touches a running lead's
        # folder (Codex final-2).
        paths.ensure_private_dir(lead_mod.lead_dir(locs, ws.name))
    if member is None and not own_lead:
        # A chosen lead folder (012 FR-039): missing or unreadable refuses the start; Rubban
        # never creates it.
        if not folder.is_dir() or not os.access(folder, os.R_OK | os.X_OK):
            raise LaunchRefusedError("lead_folder_missing", path=str(folder))
    elif not folder.is_dir():
        raise LaunchRefusedError("missing_path", member=name)
    session = tmux.session_name(ws.name, name)
    existing = tmux.find(session)
    if existing is not None and not existing.owned:
        raise LaunchRefusedError("name_clash", session=session)
    claim = _real(folder) if worktree is None else str(copy_folder(Path(_real(folder)), worktree))
    # 011: every thread has its own window (named by its thread id); a new conversation's is
    # known only once it exists, and is new, so only a resume can find its window still there.
    if isinstance(conversation, str):
        _clear_window(conn, ws, session, existing, _window(conn, ws, conversation, worktree),
                      claim, member)  # fmt: skip
    # A separate copy is one conversation's; a member's or a lead's own folder takes the lowest
    # limit of the projects using it (FR-018a).
    limit = 1 if worktree is not None else effective_folder_limit(locs, claim, current=ws)
    token = settings.new_token()
    # Plan documents only where Rubban owns the folder: the lead's own (research F7, S3). A lead
    # in a chosen folder gets no ``plansDirectory`` (012 research R3, host test H2 failed).
    plans = own_lead and mode == "plan"
    lid = conversation_id = window = address = ""
    try:
        with repo.transaction(conn):
            conversation_id = conversation if isinstance(conversation, str) else conversation(ws)
            window = _window(conn, ws, conversation_id, worktree)
            address = _address(conn, ws, conversation_id, name, worktree)
            lid = repo.record_launch(
                conn, workspace=ws.name, member=member,
                kind="lead_session" if member is None else "member_session",
                tmux_session=session, tmux_window=window, argv=[], settings_path=None,
                cwd=str(folder), hook_token_hash=settings.token_hash(token),
                launch_mode=launch_mode, board_origin=origin == "board",
                brief_revision=brief_given.revision if brief_given else None,
                session_name=address,
                roster_hash=lead_mod.roster_hash(ws) if member is None else None,
            )  # fmt: skip
            sid = session_args.get("session_id") or session_args.get("resume")
            repo.link_launch(conn, lid, conversation_id, sid if isinstance(sid, str) else None)
            repo.claim_folder(conn, folder=claim, conversation_id=conversation_id,
                              launch_id=lid, limit=limit)  # fmt: skip
            repo.mark_running(conn, conversation_id)
    except repo.FolderHeld as exc:
        raise LaunchRefusedError(
            "folder_held",
            conversation=exc.holder,
            folder=exc.folder,
            holders=exc.holders,
            member=member,  # whose start it was (None: the lead), so the board names it right
        ) from exc
    except repo.AlreadyInTicket as exc:
        raise LaunchRefusedError("already_in_ticket", conversation=exc.holder) from exc
    except repo.ConversationError as exc:  # e.g. prefix_taken, raised creating its ticket
        raise LaunchRefusedError(exc.code) from exc
    try:
        if member_cfg is not None:
            excludes = _excludes(member_cfg)
        else:
            excludes = [] if own_lead else _lead_excludes(ws, folder)
        rc = ws.remote_control_for(member)[0] if remote_control is None else remote_control
        status_line = _owner_status_line(folder, worktree)
        settings_file = settings.write(
            locs, workspace=ws.name, member=name, excludes=excludes, token=token, launch=lid,
            plans_directory=settings.plans_directory(lid) if plans else None,
            remote_control=bool(rc), status_line=status_line,
        )  # fmt: skip
        # This launch's own copy of the brief, written from the verified bytes (Codex G008-5).
        delivered = brief.deliver(locs, ws.name, lid, brief_given) if brief_given else None
        if own_lead:
            lead_mod.clear_folder(locs, ws)  # files earlier versions wrote there (R2)
        # 011: the conversation's own section, with the brief a member is given, in one file
        # (only the last --append-system-prompt-file applies, MEASURED). 012 (research R2): a
        # lead's roster, with the brief inlined, goes in the same file, never in its folder.
        prompt = _ticket_prompt(conn, ws, conversation_id, address)
        appended = delivered.instructions if delivered and member is not None else None
        if member is None:
            lead_text = lead_mod.roster(ws, plan_members, delivered)
            appended = lead_mod.write_prompt(locs, ws.name, lid, prompt, None, lead_text)
        elif prompt is not None:
            member_brief = delivered.text if delivered else None
            appended = lead_mod.write_prompt(locs, ws.name, lid, prompt, member_brief)
        model = model or (ws.lead.model if member_cfg is None else member_cfg.model)
        argv = argv_mod.build(
            name=address,  # its messaging address (011 research R4)
            settings_file=settings_file, model=model, worktree=worktree,
            plan=mode == "plan" and launch_mode == "new",
            # The brief (FR-051): a member gets the instructions appended to its system prompt
            # (S4); the lead has them inlined in its roster (012 R2). Both may read the documents.
            # 011: with its ticket section, in the one appended file.
            brief_file=appended,
            brief_docs=delivered.docs if delivered else None,
            remote_control=rc,
            **session_args,  # pyright: ignore[reportArgumentType]
        )  # fmt: skip
        conn.execute(
            "UPDATE launch_record SET argv = ?, settings_path = ?, statusline = ? WHERE id = ?",
            (json.dumps(argv), str(settings_file), settings.statusline_state(status_line), lid),
        )
        created = tmux.find(session) is None
        # 011 research R6: the lead's own launch id and secret, so a `rub` it runs can prove it
        # is that lead (`rub ticket request-agent`, `roster`). Members never get them: nothing
        # they or their repositories' scripts run needs them (least privilege).
        env = {LAUNCH_ENV: lid, TOKEN_ENV: token} if member is None else None
        if created:
            tmux.create_session(name=session, workspace=ws.name, member=name, cwd=folder,
                                window=window, argv=argv, env=env)  # fmt: skip
        else:
            tmux.add_window_argv(session=session, window=window, cwd=folder, argv=argv, env=env)
    except (
        tmux.TmuxError, OSError, argv_mod.ClaudeMissingError, brief.BriefError,
        paths.UnsafeLocationError,
    ) as exc:  # fmt: skip
        # Nothing runs: the claim and the conversation's "running" are undone at once.
        coded = isinstance(exc, tmux.TmuxError | brief.BriefError)
        code = exc.code if coded else type(exc).__name__
        repo.end_launch(conn, lid)
        repo.mark_stopped(conn, conversation_id)
        repo.add_lifecycle_event(conn, conversation_id, "start_refused", origin, user_id=user_id,
                                 detail={"code": code})  # fmt: skip
        if launch_mode == "resume" and not restarting:  # shown as failed; not offered (FR-013)
            repo.set_resume_failed(conn, conversation_id, "launch_failed")
            repo.add_lifecycle_event(
                conn, conversation_id, "resume_failed", origin, user_id=user_id,
                detail={"reason": "launch_failed"},
            )  # fmt: skip
        if isinstance(exc, brief.BriefError | paths.UnsafeLocationError):
            # The brief could not be delivered: refused, never started without it.
            raise LaunchRefusedError("brief_invalid", reason="delivery") from exc
        raise LaunchRefusedError("tmux_failed") from exc
    lock.mark_running(locs, ws.name)
    if created and member_cfg is not None and side_windows:
        # Side windows are not the conversation: a failure here never undoes the running
        # claude or its claim (Codex review G002-5); the window simply shows as missing.
        try:
            add_side_windows(conn, ws, member_cfg, session)
        except tmux.TmuxError:
            log.warning("side windows of %s could not all start", session)
    repo.add_lifecycle_event(
        conn, conversation_id, event, origin, user_id=user_id, detail={"mode": mode}
    )
    return Started(conversation_id, lid, "started")


copy_folder = argv_mod.copy_folder


def _thread(
    conn: sqlite3.Connection, conversation_id: str
) -> tuple[repo.Conversation, repo.Ticket | None]:
    c = repo.get_conversation(conn, conversation_id)
    if c is None:
        raise LaunchRefusedError("not_found")
    return c, repo.get_ticket(conn, c.ticket_id) if c.ticket_id else None


def _window(
    conn: sqlite3.Connection, ws: cfg.Workspace, conversation_id: str, worktree: str | None
) -> str:
    """The tmux window a conversation runs in: its separate copy's, else its thread id (011),
    else (a conversation from before tickets) the member's one ``claude`` window."""
    if worktree is not None:
        return copy_window(worktree)
    c, t = _thread(conn, conversation_id)
    if t is None:
        return tmux.CLAUDE_WINDOW
    return tk.thread_id(ws.ticket_prefix, t.number, c.thread_ref)


def _address(
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    conversation_id: str,
    name: str,
    worktree: str | None,
) -> str:
    """The session's ``--name``, its messaging address (011 research R4): the ticket reference
    for the ticket's first thread, else the reference and the agent; before tickets, the
    member's name. A separate copy adds its name."""
    c, t = _thread(conn, conversation_id)
    if t is None:
        return name if worktree is None else f"{name}-{worktree}"
    agent = c.member or tk.LEAD_AGENT
    return tk.address(ws.ticket_prefix, t.number, agent, first=c.thread_ref == "",
                      worktree=worktree)  # fmt: skip


def _ticket_prompt(
    conn: sqlite3.Connection, ws: cfg.Workspace, conversation_id: str, address: str
) -> lead_mod.TicketPrompt | None:
    """What a ticketed launch is told about its conversation (011 R7); None before tickets."""
    c, t = _thread(conn, conversation_id)
    if t is None:
        return None
    ref = tk.format_ref(ws.ticket_prefix, t.number)
    lead = c.member is None
    others: list[tuple[str, str]] = []
    for e in repo.roster(conn, t.id) if lead else ():
        if e.agent != tk.LEAD_AGENT:
            first = e.agent == t.started_agent
            others.append(
                (
                    tk.address(ws.ticket_prefix, t.number, e.agent, first=first, worktree=None),
                    e.agent,
                )
            )
    return lead_mod.TicketPrompt(ref=ref, address=address, starting=c.thread_ref == "",
                                 lead=lead, roster=others,
                                 rub=lead_mod.rub_command() if lead else "")  # fmt: skip


def _clear_window(
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    session: str,
    existing: tmux.Session | None,
    window: str,
    claim: str,
    member: str | None,
) -> None:
    """Before a conversation starts again in its own window: refuse while a live claude still
    runs there, else make room, closing any launch still recorded for the window (its process
    is gone, 001 behaviour) so nothing old carries over and its folder claim goes."""
    if existing is not None and window in {w.name for w in tmux.windows(session)}:
        if not tmux.claude_dead(session, window):
            holder = repo.folder_holder(conn, claim) or running_in_window(conn, ws, member)
            raise LaunchRefusedError("folder_held", conversation=holder, folder=claim)
        tmux.kill_window(session, window, ws.name)  # its claude exited: make room for this one
    for old in repo.active_launches(conn, ws.name):
        if old.tmux_session == session and old.tmux_window == window and not old.side:
            current = repo.current_session(conn, old.id)
            repo.end_launch(conn, old.id)
            if current is not None and repo.mark_stopped(conn, current[0]):
                repo.add_lifecycle_event(conn, current[0], "ended", "tmux")


def _owner_status_line(folder: Path, worktree: str | None) -> settings.OwnerStatusLine | None:
    """The owner's status line for the folder this session really starts in (008 research U2,
    C8): the member's own folder, its separate copy, or the lead's Rubban-owned folder, read
    with the Claude Code config folder this session uses. None: the Claude Code in use is too
    old (or unknown) for Rubban's status line, so none is added."""
    from rubban.launch import resumable  # where Claude Code's config folder is (one rule)

    if not versioncheck.supports("statusline_usage", _version()):
        return None
    if worktree is None:
        return settings.owner_status_line(folder, resumable.claude_home())
    member = Path(_real(folder))
    copy = copy_folder(member, worktree)
    if copy.is_dir():
        return settings.owner_status_line(copy, resumable.claude_home())
    # Not created yet (Claude Code makes it as it starts): its committed settings are the
    # member's, and the member's local layer is not the copy's (research U9).
    return settings.owner_status_line(member, resumable.claude_home(), local=False)


_launch = _one_at_a_time(_launch_locked)


def copy_window(slug: str) -> str:
    return f"{cfg.COPY_WINDOW_PREFIX}{slug}"


def _copy_allowed(ws: cfg.Workspace, member: str | None, slug: str) -> None:
    """A copy only for a member whose opt-in is on, with a plain slug (US8, FR-070)."""
    if member is None or not _member(ws, member).worktrees:
        raise LaunchRefusedError("worktrees_not_enabled", member=member or LEAD)
    if not cfg.SLUG_RE.fullmatch(slug):
        raise LaunchRefusedError("bad_worktree", worktree=slug)
    _require("worktree")


def _member(ws: cfg.Workspace, name: str) -> cfg.Member:
    m = ws.member(name)
    if m is None:
        raise LaunchRefusedError("unknown_member", member=name)
    return m


def add_side_windows(
    conn: sqlite3.Connection, ws: cfg.Workspace, member: cfg.Member, session: str
) -> None:
    """The member's start commands, each in its own window of ``session``, unless already there."""
    present = {w.name for w in tmux.windows(session)}
    for cmd in member.start_commands:
        if cmd.name not in present:
            tmux.add_window(session=session, window=cmd.name, cwd=member.path, command=cmd.command)
            repo.record_launch(
                conn, workspace=ws.name, member=member.name, kind="aux_window",
                tmux_session=session, tmux_window=cmd.name, argv=[cmd.command], settings_path=None,
            )  # fmt: skip


def _brief(
    locs: paths.Locations,
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    member: str | None,
    preset_brief: bool = False,
) -> brief.Given | None:
    """The brief this launch is given (FR-051): always for the lead; for a member when it is
    ticked, or for the launch a preset with ``brief = true`` starts (Codex G006-5). Unticked:
    nothing at all."""
    if member is not None and not (_member(ws, member).brief or preset_brief):
        return None
    try:
        return brief.for_launch(locs, conn, ws.name)
    except brief.BriefError as exc:
        raise LaunchRefusedError("brief_invalid", reason=exc.code) from exc


def _resumed_brief(
    locs: paths.Locations, conn: sqlite3.Connection, ws: cfg.Workspace, c: repo.Conversation
) -> brief.Given | None:
    """A resume or branch gets the current brief when the member is ticked today, or when the
    conversation itself started with a brief (a preset, or a tick since removed): that was the
    conversation's own choice, so it survives (maintainer decision W4). A member no longer in
    the project gets none. The conversation keeps the revision it started with (FR-052); each
    launch records the one it was given."""
    if c.member is not None and ws.member(c.member) is None:
        return None
    return _brief(locs, conn, ws, c.member, c.brief_revision_started is not None)


def _policy(ws: cfg.Workspace, origin: str) -> None:
    if origin == "board" and not ws.board.start_conversations:
        raise LaunchRefusedError("board_start_disabled")  # FR-018, one check for every entry


@_reads_version_once
def start(
    locs: paths.Locations,
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    *,
    member: str | None,
    mode: str = "normal",
    origin: str = "cli",
    user_id: str | None = None,
    related_to: str | None = None,
    preset: str | None = None,
    plan_of: str | None = None,
    plan_members: Sequence[str] = (),
    under_lock: bool = False,
    worktree: str | None = None,
    remote_control: bool | str | None = None,
    ticket: str | None = None,
    added_how: str = "choice",
    bootstrap: bool = False,
    alongside: bool = False,
) -> Started:
    """A new conversation with ``member`` (None: the lead). A ``preset`` (FR-019) supplies the
    mode, model and whether side windows start; it can never carry a permission setting.
    ``plan_of`` links a member plan conversation to its lead plan conversation (origin
    ``plan_member``); ``plan_members`` names them in a lead plan conversation's roster.
    ``under_lock``: the caller already holds this member's launch lock.

    011: ``ticket`` is the ticket the conversation joins as the agent's next thread (the agent
    joins its roster, ``added_how``); without one (and without ``plan_of``, which joins the
    plan's ticket) it starts a new ticket, created in the same transaction as the launch, so a
    refused start leaves no ticket behind. ``bootstrap``: the lead ``rub up`` starts (R9).
    ``alongside``: the user chose to run a member that works for other tickets beside them in
    its folder (FR-020); without it such a start is refused ``busy_elsewhere``."""
    _policy(ws, origin)
    chosen = next((p for p in ws.presets if p.name == preset), None) if preset else None
    if preset and chosen is None:
        raise LaunchRefusedError("unknown_preset", preset=preset)
    if chosen is not None:
        mode = chosen.mode
    if mode == "plan":
        _require("plan_mode")
    if worktree is not None:
        _copy_allowed(ws, member, worktree)
    _folder(locs, ws, member)  # an unknown member refuses before anything else is read
    preset_brief = chosen.brief if chosen else False
    given: brief.Given | None = None

    def brief_for(now: cfg.Workspace) -> brief.Given | None:
        nonlocal given  # the conversation records the revision it started with
        given = _brief(locs, conn, now, member, preset_brief)
        return given

    # Rubban chooses the session id when the CLI can take it; an older CLI (still enough for
    # `rub up`) is bound from the first verified SessionStart instead (001 behaviour, R1).
    sid = _new_session_id() if versioncheck.supports("session_id_flag", _version()) else None

    joins = ticket
    if joins is None and plan_of is not None:
        plan = repo.get_conversation(conn, plan_of)
        joins = plan.ticket_id if plan is not None else None
    if not alongside and worktree is None:
        busy_check(conn, ws, member, joins)

    def create(now: cfg.Workspace) -> str:
        # A new ticket: empty ones go first, so it takes the number they leave (never when it
        # links to another conversation, which may be one of them).
        if joins is None and related_to is None:
            repo.drop_empty_tickets(conn, now.name, grace_seconds=0)
        tid, ref = _place(conn, now, member, joins, origin=origin, user_id=user_id,
                          added_how=added_how, bootstrap=bootstrap)  # fmt: skip
        return repo.create_conversation(
            conn, workspace=now.name, member=member, folder=_real(_folder(locs, now, member)),
            origin="plan_member" if plan_of else "related" if related_to else "new",
            origin_id=plan_of or related_to, start_mode=mode, worktree=worktree,
            state="stopped", claude_session_id=sid, bound_source="launch_flag" if sid else None,
            brief_revision_started=given.revision if given else None, ticket_id=tid,
            thread_ref=ref,
        )  # fmt: skip

    launch = _launch_locked if under_lock else _launch
    return launch(
        locs, conn, ws, conversation=create, member=member, mode=mode, origin=origin,
        user_id=user_id, launch_mode="new", session_args={"session_id": sid} if sid else {},
        event="started", model=chosen.model if chosen else None,
        side_windows=chosen.side_windows if chosen else True, plan_members=plan_members,
        brief_given=brief_for, worktree=worktree, remote_control=remote_control,
    )  # fmt: skip


def busy_check(
    conn: sqlite3.Connection, ws: cfg.Workspace, member: str | None, ticket: str | None
) -> None:
    """011 FR-020: a member running for other tickets is not started for this one unless the
    user chose to switch it (stop those first) or run it alongside. The lead is never "busy":
    several lead conversations at once is the point (004 US2, D-30)."""
    if member is None:
        return
    # A conversation in a separate copy works in its own folder (FR-073): it never makes the
    # member busy in its own one.
    # A new ticket (``ticket`` None) has no thread of its own yet: every running one is
    # elsewhere, a conversation with no ticket included.
    others = [c.id for c in repo.running_threads(conn, ws.name, member)
              if (ticket is None or c.ticket_id != ticket) and c.worktree is None]  # fmt: skip
    if others:
        raise LaunchRefusedError("busy_elsewhere", conversation=others[0], holders=others,
                                 member=member)  # fmt: skip


def switch_away(
    locs: paths.Locations,
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    member: str | None,
    keep_ticket: str | None,
    *,
    origin: str,
    user_id: str | None,
) -> list[str]:
    """The user's "switch here" (011 FR-020): stop a member's running threads outside
    ``keep_ticket`` (all of them for a new ticket), records kept, so it can start in this one.
    The member's own threads only; separate copies stay. Returns the conversations stopped."""
    if member is None:
        return []
    stopped: list[str] = []
    for c in repo.running_threads(conn, ws.name, member):
        elsewhere = c.worktree is None and (keep_ticket is None or c.ticket_id != keep_ticket)
        if elsewhere and stop(conn, ws, c.id, origin=origin, user_id=user_id, locs=locs):
            stopped.append(c.id)
    return stopped


def event_source(origin: str) -> str:
    """A ticket event's source for a launch's origin (the board, else the CLI)."""
    return "board" if origin == "board" else "cli"


def _place(
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    member: str | None,
    ticket: str | None,
    *,
    origin: str,
    user_id: str | None,
    added_how: str,
    bootstrap: bool = False,
) -> tuple[str, str]:
    """The ticket a new conversation belongs to and its thread suffix (011 data-model.md): a new
    ticket it starts, or the agent's next thread in ``ticket`` (an open ticket of this project),
    which it joins the roster of. Inside the launch transaction."""
    agent = member or tk.LEAD_AGENT
    source = event_source(origin)
    if ticket is None:
        t = repo.create_ticket(conn, workspace=ws.name, prefix=ws.ticket_prefix,
                               started_agent=agent, user_id=user_id, source=source,
                               bootstrap=bootstrap)  # fmt: skip
        return t.id, ""
    t = repo.get_ticket(conn, ticket)
    if t is None or t.workspace != ws.name:
        raise repo.ConversationError("not_found", ticket)
    if t.state != "open":
        raise repo.ConversationError("ticket_closed", ticket)
    ref = tk.next_thread_ref(repo.thread_refs(conn, t.id), agent, first_agent=t.started_agent)
    repo.add_to_roster(conn, t.id, agent, added_by="lead" if added_how == "lead_request" else
                       "user", added_how=added_how, source=source, user_id=user_id)  # fmt: skip
    repo.touch_ticket(conn, t.id)
    return t.id, ref


def join(
    locs: paths.Locations,
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    ticket: str,
    member: str,
    *,
    origin: str = "cli",
    user_id: str | None = None,
    alongside: bool = False,
    added_how: str = "choice",
) -> Started:
    """Bring ``member`` into a ticket and have its thread running (011 FR-012, FR-013): its
    newest thread there resumes when it can, else a new thread starts. The member joins (or
    rejoins) the roster either way. Refusals as for ``start``: ``running`` when its thread
    already runs, ``busy_elsewhere`` without ``alongside``, the folder limit, a closed ticket."""
    t = repo.get_ticket(conn, ticket)
    if t is None or t.workspace != ws.name:
        raise LaunchRefusedError("not_found")
    if t.state != "open":
        raise LaunchRefusedError("ticket_closed")
    _member(ws, member)
    latest = repo.latest_thread(conn, t.id, member)
    if latest is not None and repo.is_live(conn, latest.id):
        raise LaunchRefusedError("running", conversation=latest.id)
    if latest is not None and latest.state != "archived":
        try:
            started = resume(locs, conn, ws, latest.id, origin=origin, user_id=user_id,
                             alongside=alongside)  # fmt: skip
        except LaunchRefusedError as exc:
            if exc.code != "not_resumable":
                raise
        else:
            repo.add_to_roster(conn, t.id, member, added_by="lead" if added_how ==
                               "lead_request" else "user", added_how=added_how,
                               source=event_source(origin), user_id=user_id)  # fmt: skip
            return started
    return start(locs, conn, ws, member=member, origin=origin, user_id=user_id, ticket=t.id,
                 added_how=added_how, alongside=alongside)  # fmt: skip


def decide_request(
    locs: paths.Locations,
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    request_id: str,
    *,
    approve: bool,
    choice: str = "start",
    origin: str = "cli",
    user_id: str | None = None,
) -> repo.AgentRequest:
    """Approve a lead's pending request for a member (011 FR-014), starting it as ``choice``
    says (``start``; ``switch``: its threads in other tickets stop first; ``alongside``), or
    decline it. The member starts before the request is marked approved, so a refused start
    leaves it pending to be decided again; ``request_not_pending`` once it was decided."""
    req = repo.get_agent_request(conn, request_id)
    t = repo.get_ticket(conn, req.ticket_id) if req is not None else None
    if req is None or req.state != "pending" or t is None or t.workspace != ws.name:
        raise repo.ConversationError("request_not_pending", request_id)
    if approve:
        if choice == "switch":
            for cid in switch_away(locs, conn, ws, req.agent, req.ticket_id, origin=origin,
                                   user_id=user_id):  # fmt: skip
                other = repo.get_conversation(conn, cid)
                came_from = other.ticket_id if other is not None else None
                repo.add_ticket_event(conn, t.id, "switched", event_source(origin),
                                      agent=req.agent, user_id=user_id,
                                      detail={"from_ticket": came_from})  # fmt: skip
        join(locs, conn, ws, req.ticket_id, req.agent, origin=origin, user_id=user_id,
             alongside=choice == "alongside", added_how="lead_request")  # fmt: skip
    return repo.decide_agent_request(conn, request_id, approve=approve,
                                     choice=choice if approve else None, user_id=user_id,
                                     source=event_source(origin))  # fmt: skip


def close_ticket(
    locs: paths.Locations,
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    ticket: str,
    *,
    origin: str = "cli",
    user_id: str | None = None,
    outcome: str | None = None,
    note: str | None = None,
    replaced_by: str | None = None,
    suggested: bool = False,
) -> list[str]:
    """Close a ticket (011 FR-040): its running threads stop (records kept), then it is closed.
    Returns the conversations stopped. A stop that fails leaves the ticket open. 013: with
    ``outcome`` (and its note and replacing ticket), checked before any thread stops, it is
    recorded as how the ticket ended; without one the ticket reads ``not_recorded``.
    ``suggested``: the user confirmed the Lead's suggestion."""
    t = repo.get_ticket(conn, ticket)
    if t is None or t.workspace != ws.name:
        raise LaunchRefusedError("not_found")
    source = event_source(origin)
    if outcome is not None:
        repo.check_outcome(conn, t, outcome, note=note or None, replaced_by=replaced_by,
                           source=source)  # fmt: skip
    elif note is not None or replaced_by is not None:
        raise repo.ConversationError("bad_outcome", t.id)
    # Only a suggestion that is current and says the same is recorded as confirmed (Principle V).
    suggested = (suggested and t.suggested_outcome is not None and t.suggested_outcome == outcome
                 and (t.suggested_ticket or None) == (replaced_by or None))  # fmt: skip
    stopped: list[str] = []
    for c in repo.ticket_conversations(conn, t.id):
        if repo.is_live(conn, c.id) and stop(conn, ws, c.id, origin=origin, user_id=user_id,
                                             locs=locs):  # fmt: skip
            stopped.append(c.id)
    with repo.transaction(conn):
        if t.state == "open":
            repo.set_ticket_state(conn, t.id, "closed", source=source, user_id=user_id,
                                  outcome_follows=outcome is not None,
                                  suggestion_taken=suggested)  # fmt: skip
        if outcome is not None:
            repo.set_outcome(conn, t.id, outcome, note=note, replaced_by=replaced_by,
                             source=source, user_id=user_id, suggested=suggested)  # fmt: skip
    return stopped


def resolve_ticket(conn: sqlite3.Connection, ws: cfg.Workspace, text: str) -> str:
    """The project's ticket a typed id or reference (``RB-9``, ``9``, a thread's, an old
    prefix's) names; the text itself when none does, which the outcome rules then refuse."""
    t = repo.get_ticket(conn, text)
    if t is not None and t.workspace == ws.name:
        return t.id
    q = tk.parse_ref(text)
    if q is None:
        return text
    old_prefix = q.prefix is not None and q.prefix != ws.ticket_prefix
    if old_prefix and repo.prefix_owner(conn, str(q.prefix)) != ws.name:
        return text
    t = repo.ticket_by_number(conn, ws.name, q.number)
    return t.id if t is not None else text


def outcome_view(conn: sqlite3.Connection, t: repo.Ticket, prefix: str) -> dict[str, object]:
    """013 (plan.md "API", the board's ``TicketItem`` and ``rub ticket --json``): how the ticket
    ended (None while open), the tickets it replaces, and the Lead's current suggestion (None
    when there is none). A replacing ticket that is gone reads None; the outcome stays."""

    def link(ticket_id: str | None) -> dict[str, object] | None:
        other = repo.get_ticket(conn, ticket_id) if ticket_id else None
        if other is None:
            return None
        return {"id": other.id, "ref": tk.format_ref(prefix, other.number), "title": other.title}

    outcome = None if t.outcome is None else {
        "value": t.outcome, "note": t.outcome_note, "replaced_by": link(t.outcome_ticket),
        "days": t.outcome_days, "source": t.outcome_source, "suggested": t.outcome_suggested,
        "at": t.outcome_at,
    }  # fmt: skip
    # A suggestion to mark it replaced by a ticket that is gone can't be taken: none (FR-013).
    gone = t.suggested_outcome == "replaced" and t.suggested_ticket is None
    suggestion = None if t.suggested_outcome is None or gone else {
        "outcome": t.suggested_outcome, "note": t.suggested_note,
        "replaced_by": link(t.suggested_ticket), "at": t.suggested_at,
    }  # fmt: skip
    return {"outcome": outcome, "replaces": [link(r.id) for r in repo.replacing(conn, t.id)],
            "suggestion": suggestion}  # fmt: skip


def auto_close(conn: sqlite3.Connection, ws: cfg.Workspace, *, at: str | None = None) -> list[str]:
    """013 FR-021: with the project's ``auto_close_days`` set, close each open ticket idle that
    long with nothing running, unknown, stale or waiting in it, as ``inactive`` with the period
    and the source ``rubban``. Nothing is stopped: such a ticket has no live thread. Chosen and
    closed in one transaction, so a start in between keeps its ticket open. Returns the ids."""
    days = ws.tickets.auto_close_days
    if days is None:
        return []
    with repo.transaction(conn):
        closed = repo.auto_close_candidates(conn, ws.name, days, at)
        for tid in closed:
            repo.set_ticket_state(conn, tid, "closed", source="rubban", user_id=None,
                                  outcome_follows=True)  # fmt: skip
            repo.set_outcome(conn, tid, "inactive", days=days, source="rubban")
    return closed


@dataclass(frozen=True)
class ThreadOutcome:
    agent: str
    conversation: str | None
    outcome: str  # "resumed" | "running" | "not_resumable" | a launch refusal code
    params: Mapping[str, object] = field(default_factory=dict[str, object])


def reopen_ticket(
    locs: paths.Locations,
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    ticket: str,
    *,
    resume_threads: bool = False,
    origin: str = "cli",
    user_id: str | None = None,
) -> list[ThreadOutcome]:
    """Reopen a closed (or archived) ticket; it starts nothing (FR-017). With
    ``resume_threads`` each roster agent's newest thread is resumed under 002's rules, each
    with its own outcome; older threads stay as they are (FR-040)."""
    t = repo.get_ticket(conn, ticket)
    if t is None or t.workspace != ws.name:
        raise LaunchRefusedError("not_found")
    source = event_source(origin)
    if t.state == "archived":
        for c in repo.ticket_conversations(conn, t.id):
            repo.unarchive_conversation(conn, c.id)
    if t.state != "open":
        repo.set_ticket_state(conn, t.id, "open", source=source, user_id=user_id)
    out: list[ThreadOutcome] = []
    for e in repo.roster(conn, t.id) if resume_threads else ():
        latest = repo.latest_thread(conn, t.id, e.agent)
        if latest is None:
            continue
        if repo.is_live(conn, latest.id):
            out.append(ThreadOutcome(e.agent, latest.id, "running"))
            continue
        try:
            resume(locs, conn, ws, latest.id, origin=origin, user_id=user_id)
        except LaunchRefusedError as exc:
            out.append(ThreadOutcome(e.agent, latest.id, exc.code, exc.params))
        else:
            out.append(ThreadOutcome(e.agent, latest.id, "resumed"))
    return out


def archive_ticket(
    conn: sqlite3.Connection, ws: cfg.Workspace, ticket: str, *, origin: str, user_id: str | None
) -> None:
    """A closed ticket, and each of its threads, archived (002's archive, one level up). An open
    one is closed first by the caller; a running thread refuses (``conversation_running``)."""
    t = repo.get_ticket(conn, ticket)
    if t is None or t.workspace != ws.name:
        raise LaunchRefusedError("not_found")
    with repo.transaction(conn):
        for c in repo.ticket_conversations(conn, t.id):
            repo.archive_conversation(conn, c.id)
        if t.state != "archived":
            if t.state == "open":
                repo.set_ticket_state(conn, t.id, "closed", source=event_source(origin),
                                      user_id=user_id)  # fmt: skip
            repo.set_ticket_state(conn, t.id, "archived", source=event_source(origin),
                                  user_id=user_id)  # fmt: skip


@dataclass(frozen=True)
class MemberOutcome:
    member: str
    outcome: str  # "started" | "start_failed" | "stop_failed"
    conversation: str | None = None
    code: str | None = None
    params: Mapping[str, object] = field(default_factory=dict[str, object])


@_reads_version_once
def start_lead_plan(
    locs: paths.Locations,
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    members: Sequence[str],
    *,
    origin: str = "cli",
    user_id: str | None = None,
) -> tuple[Started, list[MemberOutcome]]:
    """A lead plan conversation and, for each named member, a plan conversation linked to it
    (FR-041). Every name is checked before anything starts; then each member reports its own
    outcome, so one held folder never stops the others."""
    names = list(dict.fromkeys(members))
    for name in names:
        _member(ws, name)
    lead = start(
        locs, conn, ws, member=None, mode="plan", origin=origin, user_id=user_id,
        plan_members=names,
    )  # fmt: skip
    results: list[MemberOutcome] = []
    for name in names:
        try:
            s = start(locs, conn, ws, member=name, mode="plan", origin=origin, user_id=user_id,
                      plan_of=lead.conversation_id)  # fmt: skip
        except LaunchRefusedError as exc:
            results.append(MemberOutcome(name, "start_failed", code=exc.code, params=exc.params))
        else:
            results.append(MemberOutcome(name, "started", conversation=s.conversation_id))
    return lead, results


def holding(conn: sqlite3.Connection, ws: cfg.Workspace, member: str) -> repo.Conversation | None:
    """The conversation holding a member's own folder now, if any (R4). 011: a folder may
    hold several; the member's plan conversation is the one a plan's implementation replaces,
    so it is named first, else the member's own oldest, else the folder's oldest."""
    m = _member(ws, member)
    held = [
        c
        for c in (
            repo.get_conversation(conn, cid) for cid in repo.folder_holders(conn, _real(m.path))
        )
        if c is not None
    ]
    mine = [c for c in held if c.member == member]
    best = next((c for c in mine if c.start_mode == "plan"), None) or next(iter(mine), None)
    if best is not None or held:
        return best or held[0]
    cid = running_in_window(conn, ws, member)
    return repo.get_conversation(conn, cid) if cid else None


@_reads_version_once
def implement(
    locs: paths.Locations,
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    conversation_id: str,
    holders: Mapping[str, str | None],
    *,
    origin: str = "cli",
    user_id: str | None = None,
) -> list[MemberOutcome]:
    """From a reviewed plan to normal conversations (FR-044, research R19). ``holders`` maps
    each chosen member to the conversation the user saw holding its folder (None: free), so
    only what the user confirmed is ever stopped: a holder that changed is refused
    (``holder_changed``), before anything stops and again under each member's launch lock, which
    is held from the check through the stop to the start. A stopped plan conversation keeps its
    record, plans and reviews; it is never switched to normal mode (IV, F3). Each member
    reports its own outcome; nothing is retried."""
    plan = repo.get_conversation(conn, conversation_id)
    if plan is None or plan.workspace != ws.name:
        raise LaunchRefusedError("not_found")
    _policy(ws, origin)  # before anything is stopped
    for name in holders:
        _member(ws, name)
    for name, expected in holders.items():
        if _holder_id(conn, ws, name) != expected:
            raise LaunchRefusedError("holder_changed", member=name)
    return [
        _implement_one(locs, conn, ws, plan, name, expected, origin, user_id)
        for name, expected in holders.items()
    ]


def _open_ticket(conn: sqlite3.Connection, ticket: str | None) -> str | None:
    """``ticket`` when it is open; None (a new ticket) for none or one closed since."""
    t = repo.get_ticket(conn, ticket) if ticket else None
    return t.id if t is not None and t.state == "open" else None


def _holder_id(conn: sqlite3.Connection, ws: cfg.Workspace, member: str) -> str | None:
    held = holding(conn, ws, member)
    return held.id if held is not None else None


def _implement_one(
    locs: paths.Locations,
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    plan: repo.Conversation,
    name: str,
    expected: str | None,
    origin: str,
    user_id: str | None,
) -> MemberOutcome:
    plan_id = plan.id
    held = repo.get_conversation(conn, expected) if expected else None
    stopping = held is not None and held.start_mode == "plan"
    try:
        with launch_guard(locs, ws.name, name):
            # FR-015: an agent archived or removed since the plan was reviewed is refused
            # before its folder's holder is stopped (the start re-checks it too).
            fresh = fresh_workspace(locs, ws, name)
            if _holder_id(conn, fresh, name) != expected:  # its folder as the file says now
                return MemberOutcome(name, "start_failed", code="holder_changed")
            if held is not None and stopping:
                try:
                    _stop(conn, ws, held.id, origin, user_id)
                except tmux.TmuxError as exc:
                    return MemberOutcome(name, "stop_failed", code=exc.code)
            try:
                # 011: the implementation is the same work, so it stays in the plan's ticket
                s = start(locs, conn, ws, member=name, origin=origin, user_id=user_id,
                          under_lock=True, ticket=_open_ticket(conn, plan.ticket_id))  # fmt: skip
            except LaunchRefusedError as exc:
                return MemberOutcome(name, "start_failed", code=exc.code, params=exc.params)
    except lock.WorkspaceLockedError:
        return MemberOutcome(name, "stop_failed" if stopping else "start_failed",
                             code="launch_busy")  # fmt: skip
    except LaunchRefusedError as exc:  # resetting, agent_archived, agent_removed, …
        return MemberOutcome(name, "start_failed", code=exc.code, params=exc.params)
    repo.add_lifecycle_event(
        conn, plan_id, "implementation_started", origin, user_id=user_id,
        detail={"conversation": s.conversation_id},
    )  # fmt: skip
    return MemberOutcome(name, "started", conversation=s.conversation_id)


def resume_preflight(
    locs: paths.Locations,
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    conversation_id: str,
    *,
    origin: str,
    allow_unknown: bool,
    running_ok: bool = False,
) -> repo.Conversation:
    """Every refusal of a resume that is known before anything runs, in one place: Resume itself
    and Restart (006 R5, before it stops anything) both ask it, so the two never drift.
    ``running_ok``: the conversation is running now (Restart stops it next)."""
    _policy(ws, origin)
    try:
        argv_mod.claude_executable()  # a Restart never stops what it then cannot start
    except argv_mod.ClaudeMissingError as exc:
        raise LaunchRefusedError("claude_missing") from exc
    c = repo.get_conversation(conn, conversation_id)
    if c is None or c.workspace != ws.name:  # never another project's conversation
        raise LaunchRefusedError("not_found")
    if not running_ok and repo.is_live(conn, conversation_id):
        raise LaunchRefusedError("running")
    if c.state == "archived":
        raise LaunchRefusedError("archived")
    t = repo.get_ticket(conn, c.ticket_id) if c.ticket_id else None
    if t is not None and t.state != "open":  # a closed conversation is reopened first
        raise LaunchRefusedError("ticket_closed")
    _check_resumable(c, allow_unknown)
    if c.member is not None:  # the lead's folder is Rubban's own, made at launch
        member = _member(ws, c.member)
        folder = _recorded(c) or member.path
        if not folder.is_dir():
            raise LaunchRefusedError("missing_path", member=c.member)
    if c.start_mode == "plan":
        _require("plan_mode")
    if c.worktree is not None:  # never --worktree once the opt-in is off (Constitution II)
        _copy_allowed(ws, c.member, c.worktree)
    return c


def _resume_locked(
    locs: paths.Locations,
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    c: repo.Conversation,
    *,
    origin: str,
    user_id: str | None,
    remote_control: bool | str | None,
    brief_given: brief.Given | _BriefFor | None,
    under_lock: bool,
    model: str | None = None,
) -> Started:
    """``under_lock``: Restart's relaunch, inside the launch lock it already holds. ``model``:
    the stopped launch's own (Restart), else None follows the member's (or the lead's) config."""
    plan_members = [p.member for p in repo.plan_member_conversations(conn, c.id) if p.member]
    launch = _launch_locked if under_lock else _launch
    return launch(
        locs, conn, ws, conversation=c.id, member=c.member, mode=c.start_mode,
        origin=origin, user_id=user_id, launch_mode="resume",
        session_args={"resume": c.claude_session_id}, event="resumed", folder=_recorded(c),
        plan_members=plan_members if c.member is None else (),
        brief_given=brief_given, worktree=c.worktree, remote_control=remote_control,
        restarting=under_lock, model=model,
    )  # fmt: skip


@_reads_version_once
def resume(
    locs: paths.Locations,
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    conversation_id: str,
    *,
    origin: str = "cli",
    user_id: str | None = None,
    allow_unknown: bool = False,
    remote_control: bool | str | None = None,
    alongside: bool = False,
) -> Started:
    """``alongside``: as for ``start`` (011 FR-020), a member running for other tickets."""
    c = resume_preflight(
        locs, conn, ws, conversation_id, origin=origin, allow_unknown=allow_unknown
    )
    if not alongside and c.worktree is None:
        busy_check(conn, ws, c.member, c.ticket_id)
    started = _resume_locked(
        locs, conn, ws, c, origin=origin, user_id=user_id, remote_control=remote_control,
        brief_given=lambda now: _resumed_brief(locs, conn, now, c), under_lock=False,
    )  # fmt: skip
    return started  # mark_running cleared any earlier resume failure


def _remote_choice(launch: repo.Launch) -> bool | str:
    """The Remote Control choice a launch was started with (D-27): its session title, else on
    or off. One source: ``Launch.remote_control`` and ``Launch.remote_control_name``, read from
    its own command line."""
    return launch.remote_control_name or launch.remote_control


def _restart_failed(code: str) -> LaunchRefusedError:
    failed = LaunchRefusedError("restart_failed")
    failed.params = dict[str, object](code=code)  # its own ``code`` key
    return failed


@_reads_version_once
def restart(
    locs: paths.Locations,
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    conversation_id: str,
    *,
    origin: str = "cli",
    user_id: str | None = None,
    allow_unknown: bool = False,
) -> Started:
    """Stop a running conversation and resume it (006 R5), never one it cannot resume: refused
    ``waiting_on_me`` while a request is pending (FR-012), then every predictable resume refusal
    (``resume_preflight``) before the stop. The member's launch lock is held from the checks
    through the stop to the relaunch, so no other start slips in between. The relaunch keeps the
    conversation's start mode (a resume restores it, 002 F3) and the stopped launch's Remote
    Control choice and model (both read from its own command line, never today's config); it
    never adds a permission flag (FR-007). The pending request is looked at again right before
    the stop: one asked while the checks ran still refuses. A stop or a relaunch that fails is
    ``restart_failed`` with its code (``tmux_failed``, …); after a failed relaunch the
    conversation is stopped and still resumable (no "resume failed" is recorded). The service
    runs it under the composer's mutexes of the launch and the conversation (006 review)."""
    c = repo.get_conversation(conn, conversation_id)
    if c is None or c.workspace != ws.name:
        raise LaunchRefusedError("not_found")
    try:
        with launch_guard(locs, ws.name, c.member or LEAD):
            ws = fresh_workspace(locs, ws, c.member)  # FR-015: before anything is stopped
            current = _live_launch(conn, conversation_id)
            if current is None:
                raise LaunchRefusedError("not_running")
            if repo.pending_request(conn, current.id) is not None:
                raise LaunchRefusedError("waiting_on_me")
            c = resume_preflight(
                locs, conn, ws, conversation_id, origin=origin, allow_unknown=allow_unknown,
                running_ok=True,
            )  # fmt: skip
            given = _resumed_brief(locs, conn, ws, c)  # before the stop: it may refuse
            remote = _remote_choice(current)
            if repo.pending_request(conn, current.id) is not None:  # asked meanwhile
                raise LaunchRefusedError("waiting_on_me")
            try:
                if not _stop(conn, ws, conversation_id, origin, user_id):
                    raise LaunchRefusedError("not_running")
            except tmux.TmuxError as exc:
                raise _restart_failed("tmux_failed") from exc
            try:
                return _resume_locked(
                    locs, conn, ws, c, origin=origin, user_id=user_id, remote_control=remote,
                    brief_given=given, under_lock=True, model=current.model,
                )  # fmt: skip
            except LaunchRefusedError as exc:
                # The launch failed, not the conversation: Resume stays offered (R5).
                raise _restart_failed(exc.code) from exc
    except lock.WorkspaceLockedError as exc:
        raise LaunchRefusedError("launch_busy") from exc


@_reads_version_once
def branch(
    locs: paths.Locations,
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    conversation_id: str,
    *,
    origin: str = "cli",
    user_id: str | None = None,
    allow_unknown: bool = False,
    remote_control: bool | str | None = None,
    alongside: bool = False,
) -> Started:
    """A new conversation forked from ``conversation_id`` (FR-015), which is left as it is. Any
    conversation may be branched, archived ones too (the branch is new; the origin stays
    archived). A running origin holds its folder (or its copy, which a branch of it also runs
    in), so its branch is refused with ``folder_held`` by the claim (review I6)."""
    _policy(ws, origin)
    c = repo.get_conversation(conn, conversation_id)
    if c is None or c.workspace != ws.name:  # never another project's conversation
        raise LaunchRefusedError("not_found")
    _check_resumable(c, allow_unknown)  # a fork needs the stored conversation too
    _require("fork_session")
    if not alongside and c.worktree is None:  # a branch is a new ticket (011 FR-020)
        busy_check(conn, ws, c.member, None)
    if c.worktree is not None:  # a fork of a copy conversation runs in that same copy (S5)
        _copy_allowed(ws, c.member, c.worktree)
    sid = _new_session_id()
    origin_sid = c.claude_session_id
    given: brief.Given | None = None

    def brief_for(now: cfg.Workspace) -> brief.Given | None:
        nonlocal given  # the branch records the revision it started with
        given = _resumed_brief(locs, conn, now, c)
        return given

    def create(now: cfg.Workspace) -> str:
        # The title is a suffix on the origin's (catalogue text is not stored); renaming works.
        # 011: a branch is a new line of work, so a new ticket, linked through origin_id.
        tid, ref = _place(conn, now, c.member, None, origin=origin, user_id=user_id,
                          added_how="started")  # fmt: skip
        if c.title:
            kept = "user" if c.title_source == "user" else "first_message"
            repo.set_ticket_title(conn, tid, c.title, kept)
        return repo.create_conversation(
            conn, workspace=now.name, member=c.member, folder=c.folder, origin="branch",
            origin_id=c.id, start_mode=c.start_mode, title=c.title,
            title_source=c.title_source, state="stopped", claude_session_id=sid,
            bound_source="launch_flag", brief_revision_started=given.revision if given else None,
            worktree=c.worktree, ticket_id=tid, thread_ref=ref,
        )  # fmt: skip

    started = _launch(
        locs, conn, ws, conversation=create, member=c.member, mode=c.start_mode, origin=origin,
        user_id=user_id, launch_mode="branch",
        session_args={"resume": origin_sid, "fork": True, "session_id": sid},
        event="branched", folder=_recorded(c), brief_given=brief_for, worktree=c.worktree,
        remote_control=remote_control,
    )  # fmt: skip
    return started


def stop(
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    conversation_id: str,
    *,
    origin: str = "cli",
    user_id: str | None = None,
    locs: paths.Locations | None = None,
) -> bool:
    """End the conversation's running session (its window only; side windows stay).

    With ``locs`` the lookup and the kill happen under the session's launch lock, so a stop
    never kills a conversation that replaced this one in the same window (Codex G004-1)."""
    if locs is None:
        return _stop(conn, ws, conversation_id, origin, user_id)
    c = repo.get_conversation(conn, conversation_id)
    name = (c.member if c is not None else None) or LEAD
    try:
        with lock.launching(locs, ws.name, name):
            return _stop(conn, ws, conversation_id, origin, user_id)
    except lock.WorkspaceLockedError as exc:
        raise LaunchRefusedError("launch_busy") from exc


def _stop(
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    conversation_id: str,
    origin: str,
    user_id: str | None,
) -> bool:
    current = _live_launch(conn, conversation_id)
    if current is None:
        return False
    tmux.kill_window(current.tmux_session, current.tmux_window, ws.name)
    repo.end_launch(conn, current.id, ended_by=repo.stop_source(origin))
    repo.mark_stopped(conn, conversation_id)
    repo.add_lifecycle_event(conn, conversation_id, "stopped", origin, user_id=user_id)
    return True


def _recorded(c: repo.Conversation) -> Path | None:
    return Path(c.folder) if c.folder else None


def _check_resumable(c: repo.Conversation, allow_unknown: bool) -> None:
    """The same rule the board shows (R6): refuse with the reason; "unknown" only when the
    user explicitly chose to try anyway."""
    from rubban.launch import resumable  # isolated: it reads Claude Code's documented layout

    r = resumable.check(c, _version())
    if r.value == "no":
        raise LaunchRefusedError("not_resumable", reason=r.reason)
    if r.value == "unknown" and not allow_unknown:
        raise LaunchRefusedError("not_resumable", reason="unknown")


@_reads_version_once
def related(
    locs: paths.Locations,
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    conversation_id: str,
    *,
    origin: str = "cli",
    user_id: str | None = None,
    mode: str = "normal",
    remote_control: bool | str | None = None,
    alongside: bool = False,
) -> Started:
    """A new conversation with the same member, linked to one that cannot be resumed
    (FR-013a). Nothing is carried over but the link: the mode is the one asked for (normal by
    default, as from the CLI), and it starts in the member's own folder, even for a
    conversation that ran in a separate copy (maintainer decisions W2, W8)."""
    c = repo.get_conversation(conn, conversation_id)
    if c is None or c.workspace != ws.name:
        raise LaunchRefusedError("not_found")
    return start(
        locs, conn, ws, member=c.member, mode=mode, origin=origin, user_id=user_id,
        related_to=c.id, remote_control=remote_control, alongside=alongside,
    )  # fmt: skip


def live_launch(conn: sqlite3.Connection, conversation_id: str) -> repo.Launch | None:
    """The launch a conversation is running in now, if any."""
    return _live_launch(conn, conversation_id)


def _live_launch(conn: sqlite3.Connection, conversation_id: str) -> repo.Launch | None:
    for lid in reversed(repo.conversation_launches(conn, conversation_id)):
        launch = repo.get_launch(conn, lid)
        current = repo.current_session(conn, lid) if launch is not None else None
        if (
            launch is not None
            and launch.ended_at is None
            and current is not None
            and current[0] == conversation_id
        ):
            return launch
    return None


def running_in_window(
    conn: sqlite3.Connection, ws: cfg.Workspace, member: str | None
) -> str | None:
    """The oldest conversation running in one of a member's (or the lead's) own-folder windows
    (011: one per thread; a separate copy's ``wt-`` window is not the member's own folder)."""
    session = tmux.session_name(ws.name, member or LEAD)
    found = tmux.find(session)
    if found is None or not found.owned:
        return None
    for launch in repo.active_launches(conn, ws.name):
        if (
            launch.member == member
            and not launch.side
            and not launch.tmux_window.startswith(cfg.COPY_WINDOW_PREFIX)
            and not tmux.claude_dead(session, launch.tmux_window)
        ):
            current = repo.current_session(conn, launch.id)
            if current is not None:
                return current[0]
    return None
