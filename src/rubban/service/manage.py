"""The one writer for project files (012 plan design note 1), used by the board and the CLI alike.

Every change runs under the lock order of research R9: the reset barrier (shared), then the
project's ``lock.config``, then ``lock.launching`` for the agents concerned in sorted order. The
project file is loaded **inside** the locks, then: revision check (``stale``), validation (the
models' own rules, FR-012), lifecycle check (live or starting threads, side windows, pending
requests to bring the agent in, folder claims: ``agent_live`` / ``project_live``, FR-014, FR-022),
write, and one ``settings_change`` row per change with where it came from (FR-028).

A launch lock is tried once, never waited for: a start in progress is a refusal (``starting``),
and a launch, which holds its launch lock while it reads the brief under ``lock.config``, can
never wait on a writer that waits on it.

A rename follows research R1: journal ``<state>/rename-<ws>.json`` → database (rows and alias,
idempotent) → project file → drop the journal. A journal left by an interrupted rename is
finished by the next ``manage`` call on that project and by ``finish_interrupted_renames`` at
service start (SC-009).

Scan folders (host-wide, ``scan_folder``), browsing, scans and the inherited-files list are here
too (research R7), so the board's routes and ``rub folders`` share one set of rules; they hold
the reset barrier shared, as project-file writes do.

Refusals are ``ManageError`` with a stable, language-neutral ``code`` (contracts/api.md) and
``params``; ``status`` is the HTTP status a route answers and ``exit_code`` the CLI's
(contracts/cli.md). No user-visible text lives here (Constitution XI).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import sqlite3
from collections.abc import Callable, Generator, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

from pydantic import TypeAdapter

from rubban import paths
from rubban.config import models as cfg
from rubban.discovery import candidates as disc
from rubban.discovery import inheritance as inh
from rubban.discovery import observe as obs_mod
from rubban.discovery import overlaps
from rubban.launch import argv as argv_mod
from rubban.launch import lock, tmux
from rubban.store import db, repo, reset

type Source = Literal["board", "cli"]

LEAD = argv_mod.LEAD_NAME
log = logging.getLogger("rubban.manage")
PARTNER_SUFFIX = "_partner"  # launch.partner.SUFFIX: the partner shell's session and lock
# What ``edit_member`` may change. A name changes by ``rename_member``, a folder by
# ``relocate_member``, the archive state by archive/restore; ``id`` never changes (R1).
EDITABLE = frozenset({"role", "model", "start_commands", "inherit", "detected", "brief",
                      "worktrees", "remote_control", "bypass_permissions"})  # fmt: skip
LEAD_EDITABLE = frozenset({"enabled", "model", "folder", "inherit"})

# contracts/cli.md exit codes (cli.common.Exit), kept as numbers: the service never imports the CLI.
_USAGE, _PRECONDITION, _CONFLICT = 2, 3, 4
# code -> (HTTP status, CLI exit code). Anything else is a validation code of the models: 400 / 2.
_CODES: dict[str, tuple[int, int]] = {
    "not_found": (404, _USAGE),
    "unknown_member": (404, _USAGE),
    "bad_field": (400, _USAGE),
    "needs_files": (400, _USAGE),
    "path_missing": (400, _PRECONDITION),
    "path_taken": (409, _USAGE),
    "path_changed": (409, _PRECONDITION),
    "outside_scan_folders": (403, _PRECONDITION),
    "lead_folder_missing": (400, _PRECONDITION),
    "lead_folder_rubban": (400, _PRECONDITION),
    "unsafe_location": (409, _PRECONDITION),
    "no_agents": (409, _PRECONDITION),
    "stale": (409, _CONFLICT),
    "name_taken": (409, _CONFLICT),
    "prefix_taken": (409, _CONFLICT),
    "name_held": (409, _CONFLICT),
    "agent_live": (409, _CONFLICT),
    "project_live": (409, _CONFLICT),
    "liveness_unknown": (409, _CONFLICT),
    "rename_unfinished": (409, _CONFLICT),
    "resetting": (503, _PRECONDITION),
    # Scan folders and new projects (contracts/api.md "Scan folders and browsing", "Projects").
    "not_a_folder": (400, _PRECONDITION),
    "rubban_folder": (400, _PRECONDITION),
    "refused_by_system": (409, _PRECONDITION),
    "folder_unreadable": (409, _PRECONDITION),
    "scan_folder_unknown": (404, _USAGE),
    "overlap_unconfirmed": (409, _CONFLICT),
}


class ManageError(RuntimeError):
    """A refused change. ``code`` is a catalogue key suffix (``errors.<code>`` on the board,
    ``cli:manage.<code>`` in the CLI), ``params`` its JSON-safe parameters. ``current`` is the
    project as it is now, for ``stale`` (FR-016: the board shows it)."""

    def __init__(
        self, code: str, *, current: cfg.Workspace | None = None, **params: object
    ) -> None:
        super().__init__(code)
        self.code = code
        self.params = params
        self.current = current

    @property
    def status(self) -> int:
        return _CODES.get(self.code, (400, _USAGE))[0]

    @property
    def validation(self) -> bool:
        """A rule of the models refused it (FR-012: the CLI's and the board's alike)."""
        return self.code not in _CODES

    @property
    def exit_code(self) -> int:
        return _CODES.get(self.code, (400, _USAGE))[1]


@dataclass(frozen=True)
class Done:
    """What a change left: the project as written (None once removed), its new revision, the
    member's running threads that keep their earlier settings (``live``, FR-014: an edit applies
    to new threads only), after a relocation, the inherited files to decide again, and the
    overlaps between agents a new project has, which are only told (FR-018a)."""

    workspace: cfg.Workspace | None
    revision: str | None
    live: list[dict[str, object]] = field(default_factory=list[dict[str, object]])
    undecided: list[str] = field(default_factory=list[str])
    overlaps: list[dict[str, str]] = field(default_factory=list[dict[str, str]])
    deleted: dict[str, int] | None = None  # ``clear_records``: what the purge deleted (R10)


class _Unset:
    """A ``set_lead`` argument not given (``None`` is a value there: Rubban's own folder)."""


UNSET = _Unset()
_JSON: TypeAdapter[Any] = TypeAdapter(Any)


def _now() -> datetime:
    return datetime.now(UTC)


def _file(locs: paths.Locations, project: str) -> Path:
    return locs.workspaces / f"{project}.toml"


def revision_of(locs: paths.Locations, project: str) -> str | None:
    """The project file's revision for stale saves (FR-016): the SHA-256 of its bytes; None
    when there is no such file."""
    try:
        return hashlib.sha256(_file(locs, project).read_bytes()).hexdigest()
    except FileNotFoundError:
        return None


# --- locks and loading ---------------------------------------------------------------------------


def _slug(project: str) -> None:
    if not cfg.SLUG_RE.match(project):
        raise ManageError("not_found")  # never a path: "../x" names no project


def _prepare(locs: paths.Locations, roots: Iterable[Path]) -> None:
    """Rubban's folders checked against the project's root, members and lead folder before any
    lock file is created (Constitution II)."""
    try:
        paths.prepare(locs, roots)
    except paths.UnsafeLocationError as exc:
        raise ManageError("unsafe_location", reason=exc.code, path=str(exc.path)) from exc


def _roots(locs: paths.Locations, project: str) -> list[Path]:
    try:
        return cfg.load_workspace(_file(locs, project)).protected_roots()
    except cfg.ConfigError, OSError:
        return []


@contextlib.contextmanager
def _locked(
    locs: paths.Locations, project: str, agents: Sequence[str] = ()
) -> Generator[list[str]]:
    """R9's order: barrier (shared) → ``lock.config`` → ``lock.launching`` (sorted). Yields the
    launch locks another start holds now (one attempt each): the lifecycle check refuses them."""
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(lock.reset_barrier(locs, "shared"))
        except lock.ResettingError as exc:
            raise ManageError("resetting") from exc
        stack.enter_context(lock.config(locs, project))
        busy: list[str] = []
        for name in sorted(set(agents)):
            try:
                stack.enter_context(lock.launching(locs, project, name, wait=0))
            except lock.WorkspaceLockedError:
                busy.append(name)
        yield busy


def _load(locs: paths.Locations, project: str) -> tuple[cfg.Workspace, str]:
    """The project file as it is now (call it inside the locks) and its revision. Loaded
    without Rubban's locations, so a lead folder that became one of Rubban's can still be
    repaired; every write checks it again (``save_workspace``)."""
    path = _file(locs, project)
    try:
        data = path.read_bytes()
    except FileNotFoundError as exc:
        raise ManageError("not_found") from exc
    try:
        ws = cfg.load_workspace(path)
    except cfg.ConfigError as exc:
        raise ManageError(exc.code, detail=exc.detail) from exc
    return ws, hashlib.sha256(data).hexdigest()


def _check_revision(ws: cfg.Workspace, current: str, expected: str | None) -> None:
    if expected is not None and expected != current:
        raise ManageError("stale", current=ws, revision=current)


def _validate(locs: paths.Locations, data: object) -> cfg.Workspace:
    try:
        return cfg.validate_workspace(data, locs)
    except cfg.ConfigError as exc:
        refused = ManageError(exc.code, detail=exc.detail)
        refused.params.update(_where(exc.loc, data))
        raise refused from exc


def _where(loc: cfg.Loc | None, data: object) -> dict[str, str]:
    """Where a validation problem is, for the board to say (``loc``, the dotted field path,
    e.g. ``members.1.start_commands.0.command``; ``""`` for the project as a whole) and, under
    ``members``, ``member``: that agent's name as it was sent, when it is a string."""
    if loc is None:
        return {}
    where = {"loc": ".".join(str(p) for p in loc)}
    members = cast(dict[str, object], data).get("members") if isinstance(data, dict) else None
    if len(loc) >= 2 and loc[0] == "members" and isinstance(loc[1], int):
        listed = cast(list[object], members) if isinstance(members, list) else []
        entry = listed[loc[1]] if 0 <= loc[1] < len(listed) else None
        name = cast(dict[str, object], entry).get("name") if isinstance(entry, dict) else None
        if isinstance(name, str):
            where["member"] = name
    return where


def _write(locs: paths.Locations, ws: cfg.Workspace) -> tuple[cfg.Workspace, str]:
    """Save (every member given an id first, so the copy returned is the one on disk)."""
    ws = cfg.with_ids(ws)
    try:
        cfg.save_workspace(locs, ws)
    except paths.UnsafeLocationError as exc:
        raise ManageError("unsafe_location", reason=exc.code, path=str(exc.path)) from exc
    except cfg.ConfigError as exc:
        raise ManageError(exc.code, detail=exc.detail) from exc
    rev = revision_of(locs, ws.name)
    assert rev is not None
    return ws, rev


def _record(
    conn: sqlite3.Connection,
    project: str,
    changes: Iterable[tuple[str, object]],
    source: Source,
    user_id: str | None,
) -> None:
    with repo.transaction(conn):
        for key, value in changes:
            repo.add_settings_change(conn, project, key, value, user_id, source=source)


@contextlib.contextmanager
def _db(locs: paths.Locations) -> Generator[sqlite3.Connection]:
    conn = db.connect(locs.database)
    try:
        yield conn
    finally:
        conn.close()


def _member(ws: cfg.Workspace, name: str) -> cfg.Member:
    m = ws.member(name)
    if m is None:
        raise ManageError("unknown_member", name=name)
    return m


def _with_members(
    locs: paths.Locations, ws: cfg.Workspace, members: Iterable[cfg.Member]
) -> cfg.Workspace:
    data = ws.model_dump(mode="json", by_alias=True)
    data["members"] = [m.model_dump(mode="json") for m in members]
    return _validate(locs, data)


def _replace(
    locs: paths.Locations, ws: cfg.Workspace, member: cfg.Member, name: str
) -> cfg.Workspace:
    return _with_members(locs, ws, (member if m.name == name else m for m in ws.members))


def _member_from(data: Mapping[str, object]) -> cfg.Member:
    try:
        return cfg.Member.model_validate(_JSON.dump_python(dict(data), mode="json"))
    except ValueError as exc:  # pydantic's ValidationError is a ValueError
        code = _validation_code(exc)
        raise ManageError(code) from exc


def _validation_code(exc: ValueError) -> str:
    errors = getattr(exc, "errors", None)
    if callable(errors):
        found = cast(list[dict[str, object]], errors())
        if found:
            text = str(found[0].get("msg", ""))
            return (
                text.removeprefix("Value error, ")
                if text.startswith("Value error, ")
                else str(found[0].get("type", "invalid"))
            )
    return "invalid"


def _no_agents(ws: cfg.Workspace) -> None:
    """FR-012: a project keeps an active agent or the lead."""
    if not ws.lead.enabled and not any(m.archived_at is None for m in ws.members):
        raise ManageError("no_agents")


def _launch_names(names: Iterable[str]) -> list[str]:
    """The launch locks of these agents: each one's session and, for a member, its partner
    shell's (launch.partner)."""
    out: list[str] = []
    for n in names:
        out.append(n)
        if n != LEAD:
            out.append(n + PARTNER_SUFFIX)
    return out


# --- lifecycle (FR-014, FR-022) ------------------------------------------------------------------


@dataclass
class Activity:
    """What keeps an agent (or a project) from being archived, removed, renamed or moved."""

    threads: list[dict[str, object]] = field(default_factory=list[dict[str, object]])
    side_windows: list[str] = field(default_factory=list[str])
    requests: list[str] = field(default_factory=list[str])
    starting: bool = False

    @property
    def idle(self) -> bool:
        return not (self.threads or self.side_windows or self.requests or self.starting)

    def params(self) -> dict[str, object]:
        return {"threads": self.threads, "side_windows": self.side_windows,
                "requests": self.requests, "starting": self.starting}  # fmt: skip


def _tmux_windows(project: str, name: str) -> list[tmux.Window]:
    """The live windows of the agent's tmux session; none when tmux is not installed (no
    session can exist). Any other tmux failure is not "idle" (Principle V)."""
    try:
        return [w for w in tmux.windows(tmux.session_name(project, name)) if not w.dead]
    except tmux.TmuxError as exc:
        if exc.code == "tmux_missing":
            return []
        raise ManageError("liveness_unknown", name=name) from exc


def _partner_alive(project: str, name: str) -> bool:
    try:
        with tmux.partner_server():
            return tmux.find(tmux.session_name(project, name) + PARTNER_SUFFIX) is not None
    except tmux.TmuxError as exc:
        if exc.code == "tmux_missing":
            return False
        raise ManageError("liveness_unknown", name=name) from exc


def activity(
    conn: sqlite3.Connection, project: str, name: str, *, starting: bool = False
) -> Activity:
    """One agent's (``LEAD`` for the lead) live or starting work, from the state database
    (unended launches, folder claims, pending requests) and tmux (live windows)."""
    member = None if name == LEAD else name
    act = Activity(starting=starting)
    seen: set[str] = set()

    def thread(conversation: str | None, window: str | None = None) -> None:
        if conversation is not None and conversation in seen:
            return
        ref: str | None = None
        if conversation is not None:
            seen.add(conversation)
            c = repo.get_conversation(conn, conversation)
            ref = c.thread_ref if c is not None else None
        act.threads.append({"conversation": conversation, "ref": ref, "window": window})

    windows_with_thread: set[str] = set()
    for launch in repo.active_launches(conn, project):
        if launch.name != name:
            continue
        if launch.side:
            partner_shell = launch.kind == "partner_shell"
            act.side_windows.append(
                PARTNER_SUFFIX.lstrip("_") if partner_shell else launch.tmux_window
            )
        else:
            thread(repo.launch_conversation_of(conn, launch.id))
            windows_with_thread.add(launch.tmux_window)
    for c in repo.running_threads(conn, project, member):
        thread(c.id)
    for w in _tmux_windows(project, name):
        if w.name in windows_with_thread or w.name in act.side_windows:
            continue
        if w.name == tmux.CLAUDE_WINDOW or w.name.startswith(cfg.COPY_WINDOW_PREFIX):
            thread(None, w.name)  # a live session no record names: still live
        else:
            act.side_windows.append(w.name)
    partner = PARTNER_SUFFIX.lstrip("_")
    if member is not None and partner not in act.side_windows and _partner_alive(project, member):
        act.side_windows.append(partner)
    if member is not None:
        act.requests = [r.id for r in repo.pending_agent_requests(conn, project)
                        if r.agent == member]  # fmt: skip
    return act


def _refuse_live(conn: sqlite3.Connection, project: str, name: str, busy: Sequence[str]) -> None:
    starting = any(b in (name, name + PARTNER_SUFFIX) for b in busy)
    act = activity(conn, project, name, starting=starting)
    if not act.idle:
        err = ManageError("agent_live", name=name)
        err.params.update(act.params())
        raise err


def _refuse_project_live(conn: sqlite3.Connection, ws: cfg.Workspace, busy: Sequence[str]) -> None:
    names = sorted({m.name for m in ws.members} | {LEAD}
                   | {lch.name for lch in repo.active_launches(conn, ws.name)})  # fmt: skip
    sessions: list[str] = []
    for name in names:
        starting = any(b in (name, name + PARTNER_SUFFIX) for b in busy)
        if not activity(conn, ws.name, name, starting=starting).idle:
            sessions.append(name)
    if sessions:
        raise ManageError("project_live", sessions=sessions)


def _live_threads(conn: sqlite3.Connection, project: str, name: str) -> list[dict[str, object]]:
    try:
        return activity(conn, project, name).threads
    except ManageError:
        return []  # what runs is only reported here; the change itself is already written


# --- rename journal (research R1, SC-009) --------------------------------------------------------


def _journal(locs: paths.Locations, project: str) -> Path:
    return locs.state / f"rename-{project}.json"


def _step(name: str) -> None:
    """A point between two rename steps (``journal``, ``db``, ``file``). Tests replace it to cut
    a rename there (failure injection); it does nothing otherwise."""
    del name


class _DryRun(Exception):
    """Rolls back a rename's database step tried before its journal is written."""


def _rename_db(
    conn: sqlite3.Connection, project: str, entry: Mapping[str, object], *, dry_run: bool = False
) -> None:
    """The rename's database step, in one transaction. ``dry_run``: tried and rolled back, so a
    rename that cannot succeed is refused before its journal exists (012 review ERROR-2). A
    name rule refuses with its code (``name_held``, ``bad_name``); any database error is
    ``rename_unfinished``, never a raw sqlite3 error."""
    old, new, agent_id = str(entry["old"]), str(entry["new"]), str(entry["agent_id"])
    value = {"old": old, "new": new}
    source = "cli" if entry.get("source") == "cli" else "board"
    user_id = entry.get("user_id")
    try:
        with repo.transaction(conn):
            repo.rename_agent(conn, project, old, new, agent_id)
            recorded = conn.execute(
                "SELECT 1 FROM settings_change WHERE workspace = ? AND key = 'member.rename'"
                " AND value = ? AND at >= ?",
                (project, json.dumps(value), str(entry.get("at", ""))),
            ).fetchone()
            if recorded is None:
                repo.add_settings_change(conn, project, "member.rename", value,
                                         user_id if isinstance(user_id, str) else None,
                                         source=source)  # fmt: skip
            if dry_run:
                raise _DryRun
    except _DryRun:
        return
    except repo.AgentNameError as exc:
        raise ManageError(exc.code, name=exc.name) from exc
    except sqlite3.Error as exc:
        raise ManageError("rename_unfinished", project=project, reason=type(exc).__name__) from exc


def _rename_file(locs: paths.Locations, project: str, entry: Mapping[str, object]) -> None:
    ws, _rev = _load(locs, project)
    old, new, agent_id = str(entry["old"]), str(entry["new"]), str(entry["agent_id"])
    current = next((m for m in ws.members if m.id == agent_id), None)
    if current is None or current.name != old:
        return  # already renamed (or the member is gone): nothing left for the file
    _write(locs, _replace(locs, ws, current.model_copy(update={"name": new}), old))


def _finish(locs: paths.Locations, conn: sqlite3.Connection, project: str) -> bool:
    """Finish the project's interrupted rename, if any (the caller holds its config lock)."""
    path = _journal(locs, project)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return False
    try:
        entry = cast(dict[str, object], json.loads(raw))
        if not all(isinstance(entry.get(k), str) for k in ("old", "new", "agent_id")):
            raise ValueError("journal")
    except ValueError as exc:
        raise ManageError("rename_unfinished", project=project) from exc
    try:
        _rename_db(conn, project, entry)
    except ManageError as exc:  # e.g. the name taken meanwhile: the journal stays
        raise ManageError("rename_unfinished", project=project, reason=exc.code) from exc
    _rename_file(locs, project, entry)
    path.unlink(missing_ok=True)
    return True


def finish_interrupted_renames(locs: paths.Locations, project: str | None = None) -> list[str]:
    """Finish every rename an interruption left (research R1): the database step again (a no-op
    once done), the file step if the file still has the old name, then the journal goes. Called
    by every ``manage`` change for its project and at service start for all. Returns the
    projects finished; one that cannot be finished keeps its journal and is left out, logged:
    this never raises, so the service starts and every other project keeps working (012
    review ERROR-2), while that project refuses changes with ``rename_unfinished``."""
    try:
        if not locs.state.is_dir():
            return []
        names = (
            [project]
            if project
            else sorted(
                p.name.removeprefix("rename-").removesuffix(".json")
                for p in locs.state.glob("rename-*.json")
            )
        )
    except OSError:
        log.warning("interrupted renames could not be listed", exc_info=True)
        return []
    done: list[str] = []
    for name in names:
        if not cfg.SLUG_RE.match(name):
            continue
        try:
            with _locked(locs, name), _db(locs) as conn:
                if _finish(locs, conn, name):
                    done.append(name)
        except Exception:  # one project's journal never stops the others (ERROR-2)
            log.warning("the interrupted rename of %s is not finished", name, exc_info=True)
    return done


# --- the generic change --------------------------------------------------------------------------


def settings_values(data: Mapping[str, object]) -> dict[str, object]:
    """A project definition's owner settings, flat (``history.max_age_days``, ``tools.files``…):
    what the settings record compares and keeps (002 research W1)."""
    out: dict[str, object] = {}
    for section in ("history", "board"):
        part = data.get(section)
        if not isinstance(part, dict):
            continue
        for key, value in cast(dict[str, object], part).items():
            if key == "tools" and isinstance(value, dict):
                for name, on in cast(dict[str, object], value).items():
                    out[f"tools.{name}"] = on
            else:
                out[f"history.{key}" if section == "history" else key] = value
    for key in ("remote_control", "show_cost"):
        out[key] = data.get(key)
    tickets_part = data.get("tickets")
    if isinstance(tickets_part, dict):
        for key in ("prefix", "lead_may_add_agents", "folder_limit", "auto_close_days"):
            out[f"tickets.{key}"] = cast(dict[str, object], tickets_part).get(key)
    lead_part = data.get("lead")
    if isinstance(lead_part, dict):
        out["lead.remote_control"] = cast(dict[str, object], lead_part).get("remote_control")
    return out


def settings_diff(old: cfg.Workspace, new: cfg.Workspace) -> list[tuple[str, object]]:
    before = settings_values(old.model_dump(mode="json", by_alias=True))
    after = settings_values(new.model_dump(mode="json", by_alias=True))
    return [(k, v) for k, v in after.items() if before.get(k) != v]


def _check_prefix(locs: paths.Locations, conn: sqlite3.Connection, ws: cfg.Workspace) -> None:
    """``prefix_taken``: another project (archived ones too) uses the prefix, a removed project
    still holds it, or another project numbered conversations under it (011 FR-003, FR-024).
    Call it inside a transaction that also writes the project file (``_write_reserving``): the
    reservation is kept only once the file is written."""
    others: list[cfg.Workspace] = []
    for n in cfg.list_workspaces(locs, include_archived=True):
        if n == ws.name:
            continue
        with contextlib.suppress(cfg.ConfigError, OSError):
            others.append(cfg.load_workspace(_file(locs, n)))
    if cfg.prefix_clashes([*others, ws]):
        raise ManageError("prefix_taken", prefix=ws.ticket_prefix)
    held = repo.removed_project_holding(conn, name="\x00", prefix=ws.ticket_prefix)
    if held is not None and held.name != ws.name:
        raise ManageError("prefix_taken", prefix=ws.ticket_prefix)
    try:
        with repo.transaction(conn):
            repo.reserve_prefix(conn, ws.name, ws.ticket_prefix)
    except repo.ConversationError as exc:
        raise ManageError("prefix_taken", prefix=ws.ticket_prefix) from exc


def _write_reserving(
    locs: paths.Locations, conn: sqlite3.Connection, ws: cfg.Workspace
) -> tuple[cfg.Workspace, str]:
    """Reserve ``ws``'s ticket prefix and write its file, all or nothing: the reservation is
    one transaction committed only after the write succeeded, so a refused write (e.g.
    ``unsafe_location``) leaves no prefix held for a project that never existed. The database
    is locked for the write's duration, so no other project takes the prefix meanwhile."""
    with repo.transaction(conn):
        _check_prefix(locs, conn, ws)
        return _write(locs, ws)


def change_project(
    locs: paths.Locations,
    project: str,
    change: Callable[[dict[str, object]], None],
    *,
    source: Source,
    user_id: str | None = None,
    revision: str | None = None,
    record: Callable[[cfg.Workspace, cfg.Workspace], Iterable[tuple[str, object]]] | None = None,
) -> Done:
    """Owner settings and presets (002 PATCH /settings, presets, ``rub project set``): ``change``
    edits the definition as plain data (it may raise ManageError to refuse); the result goes
    through every validator. A new ticket prefix is reserved for good (``prefix_taken``).
    ``record`` lists the ``settings_change`` rows (default: ``settings_diff``)."""
    _slug(project)
    _prepare(locs, _roots(locs, project))
    with _locked(locs, project), _db(locs) as conn:
        _finish(locs, conn, project)
        ws, rev = _load(locs, project)
        _check_revision(ws, rev, revision)
        data = ws.model_dump(mode="json", by_alias=True)
        change(data)
        new = _validate(locs, data)
        if new.ticket_prefix != ws.ticket_prefix:
            new, rev = _write_reserving(locs, conn, new)
        else:
            new, rev = _write(locs, new)
        _record(conn, project, (record or settings_diff)(ws, new), source, user_id)
    return Done(new, rev)


# --- members -------------------------------------------------------------------------------------


def _name_free(
    conn: sqlite3.Connection, ws: cfg.Workspace, name: str, *, own: str | None = None
) -> None:
    """``name_taken`` (a current member has it) or ``name_held`` (an alias or kept records use
    it, FR-017, FR-024). ``own``: the renamed member's id, whose own former names are free."""
    if ws.member(name) is not None:
        raise ManageError("name_taken", name=name)
    held = repo.name_held(conn, ws.name, name)
    if held is None:
        return
    if (
        own is not None
        and held == "alias"
        and repo.resolve_agent_name(conn, ws.name, name, {own: "\x00"}) == "\x00"
    ):
        return  # its own former name: renaming back
    raise ManageError("name_held", name=name, reason=held)


def _folder(locs: paths.Locations, path: Path) -> Path:
    """A member's folder as it is stored: absolute, links resolved (as ``rub member add`` has
    stored it since 001). Never inside one of Rubban's own folders (012 review INFO-7)."""
    path = path.expanduser()
    if not path.is_absolute():
        raise ManageError("path_not_absolute", path=str(path))
    resolved = path.resolve()
    if not resolved.is_dir():
        raise ManageError("path_missing", path=str(resolved))
    _not_rubbans(locs, resolved)
    return resolved


def _not_rubbans(locs: paths.Locations, path: Path) -> None:
    """A member inside Rubban's config, state or runtime folder is refused, as a lead folder
    there is (``cfg.lead_folder_is_rubbans``): Rubban writes there (Constitution II)."""
    if cfg.lead_folder_is_rubbans(locs, path):
        raise ManageError("unsafe_location", reason="location_inside_protected_tree",
                          path=str(path))  # fmt: skip


def _real(path: Path) -> str:
    """One spelling per folder, the one folder claims and ``effective_folder_limit`` use: a
    member stored through a link and the same folder named directly are one (review W2)."""
    return repo.canonical_folder(str(path))


def _path_taken(ws: cfg.Workspace, path: Path, *, other_than: str | None = None) -> None:
    target = _real(path)
    if any(_real(x.path) == target and x.name != other_than for x in ws.members):
        raise ManageError("path_taken", path=str(path))


def add_member(
    locs: paths.Locations,
    project: str,
    member: cfg.Member | Mapping[str, object],
    *,
    source: Source,
    user_id: str | None = None,
    revision: str | None = None,
    require_scan_folder: bool = False,
    confirmed: Sequence[Confirmed] = (),
) -> Done:
    """Add an agent (FR-011): its folder must exist and be no other member's (from the board,
    inside a scan folder: ``outside_scan_folders``); its name free (``name_taken``,
    ``name_held``); an overlap with a lead confirmed (``overlap_unconfirmed``); it gets a new id
    (R1), so it starts with no history."""
    _slug(project)
    m = member if isinstance(member, cfg.Member) else _member_from(member)
    path = _folder(locs, m.path)
    _prepare(locs, [*_roots(locs, project), path])
    with _locked(locs, project), _db(locs) as conn:
        _finish(locs, conn, project)
        if require_scan_folder and _not_allowed(conn, path):
            raise ManageError("outside_scan_folders", path=str(m.path))
        ws, rev = _load(locs, project)
        _check_revision(ws, rev, revision)
        _path_taken(ws, path)
        _name_free(conn, ws, m.name)
        m = m.model_copy(update={"path": path, "id": cfg.new_member_id([x.id for x in ws.members]),
                                 "archived_at": None})  # fmt: skip
        added = _overlaps_of(locs, _with_members(locs, ws, (*ws.members, m)), m.name, confirmed)
        new, rev = _write(locs, added)
        _record(conn, project, [("member.add", {"member": m.name, "path": str(path)})],
                source, user_id)  # fmt: skip
    return Done(new, rev)


def edit_members(
    locs: paths.Locations,
    project: str,
    changes: Mapping[str, Mapping[str, object]],
    *,
    source: Source,
    user_id: str | None = None,
    revision: str | None = None,
    skip_missing: bool = False,
) -> Done:
    """Change members' settings (``EDITABLE`` fields only, ``bad_field`` otherwise), all in one
    write. ``skip_missing``: a member removed meanwhile is left out instead of refused (``rub
    member rescan``). Running threads keep their earlier settings (``Done.live``)."""
    _slug(project)
    for fields in changes.values():
        unknown = set(fields) - EDITABLE
        if unknown:
            raise ManageError("bad_field", fields=sorted(unknown))
    _prepare(locs, _roots(locs, project))
    with _locked(locs, project), _db(locs) as conn:
        _finish(locs, conn, project)
        ws, rev = _load(locs, project)
        _check_revision(ws, rev, revision)
        records: list[tuple[str, object]] = []
        new = ws
        for name, fields in changes.items():
            current = new.member(name)
            if current is None:
                if skip_missing:
                    continue
                raise ManageError("unknown_member", name=name)
            before = current.model_dump(mode="json")
            data = before | cast(dict[str, object], _JSON.dump_python(dict(fields), mode="json"))
            updated = _member_from(data)
            new = _replace(locs, new, updated, name)
            after = new.member(name)
            assert after is not None
            diff = {k: v for k, v in after.model_dump(mode="json").items() if before.get(k) != v}
            if diff:
                records.append(("member.edit", {"member": name, "changes": diff}))
        new, rev = _write(locs, new)
        _record(conn, project, records, source, user_id)
        live: list[dict[str, object]] = []
        for name in changes:
            live += [t | {"member": name} for t in _live_threads(conn, project, name)]
    return Done(new, rev, live=live)


def edit_member(
    locs: paths.Locations,
    project: str,
    name: str,
    changes: Mapping[str, object],
    *,
    source: Source,
    user_id: str | None = None,
    revision: str | None = None,
) -> Done:
    """One member's settings (``edit_members`` for one)."""
    return edit_members(locs, project, {name: changes}, source=source, user_id=user_id,
                        revision=revision)  # fmt: skip


def rename_member(
    locs: paths.Locations,
    project: str,
    old: str,
    new: str,
    *,
    source: Source,
    user_id: str | None = None,
    revision: str | None = None,
) -> Done:
    """Rename an agent, keeping its history (FR-017, research R1): refused while it is live
    (``agent_live``) and into a name taken or held. Journal → database → file → journal gone;
    an interruption is finished by the next change or the service's start (SC-009)."""
    _slug(project)
    _prepare(locs, _roots(locs, project))
    names = _launch_names((old, new))
    with _locked(locs, project, names) as busy, _db(locs) as conn:
        _finish(locs, conn, project)
        ws, rev = _load(locs, project)
        _check_revision(ws, rev, revision)
        m = _member(ws, old)
        if new == old:
            return Done(ws, rev)
        _name_free(conn, ws, new, own=m.id)
        renamed = _replace(locs, ws, m.model_copy(update={"name": new}), old)  # name rules
        _refuse_live(conn, project, old, busy)
        if m.id is None:  # a member from before 012: its id is written first (data-model.md)
            ws, rev = _write(locs, ws)
            m = _member(ws, old)
            renamed = _replace(locs, ws, m.model_copy(update={"name": new}), old)
        assert m.id is not None
        entry: dict[str, object] = {"old": old, "new": new, "agent_id": m.id, "source": source,
                                    "user_id": user_id, "at": repo.now()}  # fmt: skip
        _rename_db(conn, project, entry, dry_run=True)  # refused here leaves no journal
        paths.write_private_file(_journal(locs, project), json.dumps(entry).encode("utf-8"))
        _step("journal")
        _rename_db(conn, project, entry)
        _step("db")
        written, rev = _write(locs, renamed)
        _step("file")
        _journal(locs, project).unlink(missing_ok=True)
    return Done(written, rev)


def _set_archived(
    locs: paths.Locations,
    project: str,
    name: str,
    archived: bool,
    *,
    source: Source,
    user_id: str | None,
    revision: str | None,
    confirmed: Sequence[Confirmed] = (),
) -> Done:
    _slug(project)
    _prepare(locs, _roots(locs, project))
    agents = _launch_names((name,)) if archived else ()
    with _locked(locs, project, agents) as busy, _db(locs) as conn:
        _finish(locs, conn, project)
        ws, rev = _load(locs, project)
        _check_revision(ws, rev, revision)
        m = _member(ws, name)
        if (m.archived_at is not None) == archived:
            return Done(ws, rev)  # already so: nothing to change or record
        if archived:
            new = _replace(locs, ws, m.model_copy(update={"archived_at": _now()}), name)
            _no_agents(new)
            _refuse_live(conn, project, name, busy)
        else:
            new = _replace(locs, ws, m.model_copy(update={"archived_at": None}), name)
            new = _overlaps_of(locs, new, name, confirmed)  # back among the folders (FR-018a)
        new, rev = _write(locs, new)
        key = "member.archive" if archived else "member.restore"
        _record(conn, project, [(key, {"member": name})], source, user_id)
    return Done(new, rev)


def archive_member(
    locs: paths.Locations,
    project: str,
    name: str,
    *,
    source: Source,
    user_id: str | None = None,
    revision: str | None = None,
) -> Done:
    """FR-015: kept with its settings and records, never started; refused while live
    (``agent_live``) or when it would leave no agent and no lead (``no_agents``)."""
    return _set_archived(locs, project, name, True, source=source, user_id=user_id,
                         revision=revision)  # fmt: skip


def restore_member(
    locs: paths.Locations,
    project: str,
    name: str,
    *,
    source: Source,
    user_id: str | None = None,
    revision: str | None = None,
    confirmed: Sequence[Confirmed] = (),
) -> Done:
    """Back as it was (FR-015); an overlap with a lead it brings back needs ``confirmed``."""
    return _set_archived(locs, project, name, False, source=source, user_id=user_id,
                         revision=revision, confirmed=confirmed)  # fmt: skip


def relocate_member(
    locs: paths.Locations,
    project: str,
    name: str,
    path: Path,
    *,
    source: Source,
    user_id: str | None = None,
    revision: str | None = None,
    require_scan_folder: bool = False,
    confirmed: Sequence[Confirmed] = (),
) -> Done:
    """Move an agent to another folder (FR-018): it must exist, be no other member's and, from
    the board (``require_scan_folder``), be inside an allowed scan folder. Refused while live.
    Inherited-file decisions carry over only for the same file path; the new folder's other
    excludable files are returned in ``undecided``; its signals become the new baseline."""
    _slug(project)
    target = _folder(locs, path)
    _prepare(locs, [*_roots(locs, project), target])
    agents = _launch_names((name,))
    with _locked(locs, project, agents) as busy, _db(locs) as conn:
        _finish(locs, conn, project)
        if require_scan_folder and _not_allowed(conn, target):
            raise ManageError("outside_scan_folders", path=str(path))
        ws, rev = _load(locs, project)
        _check_revision(ws, rev, revision)
        m = _member(ws, name)
        _path_taken(ws, target, other_than=name)
        _refuse_live(conn, project, name, busy)
        sources = [s for s in inh.scan(target) if s.excludable]
        kept = tuple(p for p in m.inherit if any(s.path == p for s in sources))
        undecided = [str(s.path) for s in sources if s.path not in kept]
        moved = m.model_copy(update={"path": target, "inherit": kept,
                                     "detected": disc.signals_for(target)})  # fmt: skip
        new, rev = _write(locs, _overlaps_of(locs, _replace(locs, ws, moved, name), name,
                                             confirmed))  # fmt: skip
        _record(conn, project, [("member.relocate", {"member": name, "path": str(target)})],
                source, user_id)  # fmt: skip
        inherited = [i | {"decided": not i["excludable"] or Path(str(i["path"])) in kept}
                     for i in obs_mod.all_decided(target)]  # fmt: skip
        _store_observation(conn, project, name, target, kept, obs_mod.decisions(inherited))
        _not_resumable_elsewhere(conn, project, name, target)
    return Done(new, rev, undecided=undecided)


def _not_resumable_elsewhere(
    conn: sqlite3.Connection, project: str, name: str, target: Path
) -> None:
    """FR-018: after a move, an earlier conversation of the agent whose recorded folder is gone
    cannot be resumed by Claude Code (it resumes by folder): marked so (``folder_moved``), never
    offered. One whose old folder is still there resumes there, as recorded (FR-014)."""
    with repo.transaction(conn):
        rows = conn.execute(
            "SELECT id, folder FROM conversation WHERE workspace = ? AND member = ?"
            " AND state != 'running' AND folder IS NOT NULL AND resume_failed IS NULL",
            (project, name),
        ).fetchall()
        for r in rows:
            folder = Path(str(r["folder"]))
            if _real(folder) != _real(target) and not folder.is_dir():
                repo.set_resume_failed(conn, str(r["id"]), "folder_moved")


def remove_member(
    locs: paths.Locations,
    project: str,
    name: str,
    *,
    source: Source,
    user_id: str | None = None,
    revision: str | None = None,
    clear_records: bool = False,
) -> Done:
    """Take an agent out of the project (FR-024): refused while live (``agent_live``) or when it
    would leave no agent and no lead (``no_agents``). Its records stay, labelled removed
    (``removed_agent``), and its name stays held while they are kept. ``clear_records``
    deletes them now (research R10: that agent's records only), which frees its name."""
    _slug(project)
    _prepare(locs, _roots(locs, project))
    agents = _launch_names((name,))
    with _locked(locs, project, agents) as busy, _db(locs) as conn:
        _finish(locs, conn, project)
        ws, rev = _load(locs, project)
        _check_revision(ws, rev, revision)
        m = _member(ws, name)
        new = _with_members(locs, ws, (x for x in ws.members if x.name != name))
        _no_agents(new)
        _refuse_live(conn, project, name, busy)
        agent_id = m.id or cfg.new_member_id([x.id for x in ws.members])
        new, rev = _write(locs, new)
        repo.mark_removed_agent(conn, project, name, agent_id, removed_by=user_id)
        _record(conn, project, [("member.remove", {"member": name})], source, user_id)
        deleted = None
        if clear_records:
            deleted = reset.purge(conn, locs, workspace=project, agent=name).counts()
    return Done(new, rev, deleted=deleted)


# --- the lead ------------------------------------------------------------------------------------


def set_lead(
    locs: paths.Locations,
    project: str,
    *,
    enabled: bool | _Unset = UNSET,
    model: str | _Unset | None = UNSET,
    folder: Path | _Unset | None = UNSET,
    inherit: Sequence[Path] | _Unset = UNSET,
    source: Source,
    user_id: str | None = None,
    revision: str | None = None,
    require_scan_folder: bool = False,
    confirmed: Sequence[Confirmed] = (),
) -> Done:
    """The lead's settings (FR-019, FR-035): ``folder=None`` is Rubban's own folder; a chosen
    folder must exist (``lead_folder_missing``) and never be one of Rubban's
    (``lead_folder_rubban``). A folder change is refused while the lead runs (``agent_live``);
    turning the lead off with no active agent is ``no_agents``. A chosen folder that overlaps an
    agent's needs ``confirmed`` (FR-037, FR-038, ``overlap_unconfirmed``); from the board it must
    be inside a scan folder (``outside_scan_folders``)."""
    _slug(project)
    chosen: Path | None = None
    if isinstance(folder, Path):
        if not folder.expanduser().is_absolute():
            raise ManageError("path_not_absolute", path=str(folder))
        chosen = folder.expanduser().resolve()
        if not chosen.is_dir() or not os.access(chosen, os.R_OK | os.X_OK):
            raise ManageError("lead_folder_missing", path=str(chosen))
        if cfg.lead_folder_is_rubbans(locs, chosen):
            raise ManageError("lead_folder_rubban")
        if require_scan_folder:
            with _db(locs) as conn:
                if _not_allowed(conn, chosen):
                    raise ManageError("outside_scan_folders", path=str(folder))
    _prepare(locs, [*_roots(locs, project), *([chosen] if chosen else [])])
    moving = not isinstance(folder, _Unset)
    with _locked(locs, project, (LEAD,) if moving else ()) as busy, _db(locs) as conn:
        _finish(locs, conn, project)
        ws, rev = _load(locs, project)
        _check_revision(ws, rev, revision)
        lead_data = ws.lead.model_dump(mode="json")
        if not isinstance(enabled, _Unset):
            lead_data["enabled"] = enabled
        if not isinstance(model, _Unset):
            lead_data["model"] = model or None
        if moving:
            lead_data["folder"] = str(chosen) if chosen else None
            if chosen is None:
                lead_data["inherit"] = []  # only meaningful with a chosen folder
        if not isinstance(inherit, _Unset):
            lead_data["inherit"] = [str(p) for p in inherit]
        data = ws.model_dump(mode="json", by_alias=True) | {"lead": lead_data}
        new = _validate(locs, data)
        _no_agents(new)
        records: list[tuple[str, object]] = []
        if new.lead.enabled != ws.lead.enabled:
            records.append(("lead.enabled", {"enabled": new.lead.enabled}))
        if new.lead.model != ws.lead.model:
            records.append(("lead.model", {"model": new.lead.model}))
        if new.lead.folder != ws.lead.folder:
            _refuse_live(conn, project, LEAD, busy)
            folder_value = str(new.lead.folder) if new.lead.folder else None
            records.append(("lead.folder", {"folder": folder_value}))
            if new.lead.folder is not None:
                new = _overlaps_of(locs, new, LEAD, confirmed)
        if new.lead.inherit != ws.lead.inherit:
            records.append(("lead.inherit", {"inherit": [str(p) for p in new.lead.inherit]}))
        new, rev = _write(locs, new)
        _record(conn, project, records, source, user_id)
    return Done(new, rev)


# --- projects ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Confirmed:
    """One overlap the owner confirmed in a new project's request (contracts/api.md ``POST
    /projects``): the two sides as ``409 overlap_unconfirmed`` named them. A new project's members
    have no id until it is written, so sides are named by project, name and folder."""

    subject: str  # the new project's agent, or "lead"
    subject_path: str
    project: str
    agent: str
    path: str


def _side(project: str, name: str, path: str) -> tuple[str, str, str]:
    return project, name, overlaps.key(path)


def _overlap_sides(o: overlaps.Overlap) -> frozenset[tuple[str, str, str]]:
    s, x = o.subject, o.other
    return frozenset({_side(s.project, s.name, s.path), _side(x.project, x.name, x.path)})


def overlap_view(o: overlaps.Overlap) -> dict[str, str]:
    """An overlap of a new project as ``409 overlap_unconfirmed`` lists it: the other side
    (``Overlap.view``) and which of the new project's agents, or its lead, it concerns."""
    return o.view() | {"subject": o.subject.name, "subject_path": o.subject.path}


def _confirm_overlaps(
    locs: paths.Locations,
    ws: cfg.Workspace,
    confirmed: Sequence[Confirmed],
    participants: Iterable[str] | None = None,
) -> tuple[cfg.Workspace, list[overlaps.Overlap]]:
    """FR-018a, FR-037, FR-038: the new project's overlaps across every project. One with the
    lead on either side needs the owner's confirmation (``overlap_unconfirmed`` with the ones
    still to confirm); a confirmed one is recorded as its two ``[lead] overlap_confirmed`` entries
    (``confirmation_entries``). A side without an id (a member of a file not saved since 012)
    cannot be recorded: the request's confirmation lets the project be created, and a later
    change that touches that overlap asks again. Returns the project and the overlaps that are
    only told (two agents). ``participants`` (member ids or ``lead``): only the overlaps of
    the participants a change touches (an add, relocate, restore or lead-folder change), so an
    overlap confirmed before, or one the change does not concern, never asks again."""
    found = overlaps.Folders.load(locs, replacing=ws).check(ws.name, participants)
    pending = overlaps.unconfirmed(found)
    given = {
        frozenset({_side(ws.name, c.subject, c.subject_path), _side(c.project, c.agent, c.path)})
        for c in confirmed
    }
    missing = [o for o in pending if _overlap_sides(o) not in given]
    if missing:
        raise ManageError("overlap_unconfirmed", overlaps=[overlap_view(o) for o in missing])
    entries = list(dict.fromkeys(  # one entry per side, however many overlaps share it
        e
        for o in pending
        if o.subject.participant and o.other.participant
        for e in overlaps.confirmation_entries(o)
    ))  # fmt: skip
    told = [o for o in found if not o.needs_confirmation]
    entries = [e for e in entries if e not in ws.lead.overlap_confirmed]
    if not entries:
        return ws, told
    lead = ws.lead.model_copy(update={"overlap_confirmed": (*ws.lead.overlap_confirmed, *entries)})
    data = ws.model_copy(update={"lead": lead}).model_dump(mode="json", by_alias=True)
    return _validate(locs, data), told


def confirm_overlaps(
    locs: paths.Locations, ws: cfg.Workspace, confirmed: Sequence[Confirmed]
) -> cfg.Workspace:
    """A new project's overlaps with a lead (``rub init``): ``overlap_unconfirmed`` until
    ``confirmed``, then recorded in ``[lead] overlap_confirmed``. Returns the project to save."""
    return _confirm_overlaps(locs, cfg.with_ids(ws), confirmed)[0]


def _overlaps_of(
    locs: paths.Locations, ws: cfg.Workspace, name: str, confirmed: Sequence[Confirmed]
) -> cfg.Workspace:
    """An existing project's change that gives ``name`` (a member, or ``LEAD``) a folder: its
    overlaps with the lead need ``confirmed`` (FR-037, FR-038, ``overlap_unconfirmed``), and are
    recorded once confirmed. Returns the project to write, with ids (``with_ids``)."""
    ws = cfg.with_ids(ws)
    if name == LEAD:
        participant = cfg.LEAD_PARTICIPANT
    else:
        m = ws.member(name)
        assert m is not None and m.id is not None
        participant = m.id
    return _confirm_overlaps(locs, ws, confirmed, [participant])[0]


def _resolved(locs: paths.Locations, ws: cfg.Workspace) -> cfg.Workspace:
    """The root, member folders and the lead's folder with links resolved, as ``rub init``,
    ``add_member`` and ``set_lead`` store them; then every validation again (one folder reached
    two ways is ``member_paths_not_unique``), and member ids minted (``with_ids``)."""
    data = ws.model_dump(mode="json", by_alias=True)
    data["root"] = str(ws.root.resolve())
    data["members"] = [m.model_dump(mode="json") | {"path": str(m.path.resolve())}
                       for m in ws.members]  # fmt: skip
    if ws.lead.folder is not None:
        data["lead"] = ws.lead.model_dump(mode="json") | {"folder": str(ws.lead.folder.resolve())}
    return cfg.with_ids(_validate(locs, data))


def _not_allowed(conn: sqlite3.Connection, path: Path, skip: disc.SkipSet | None = None) -> bool:
    """FR-005, FR-005a: ``path`` is skipped (Rubban's own, Claude Code's or a credential folder)
    or resolves outside every scan folder. Decided from names before the folder is looked at."""
    return disc.is_skipped(path, skip) or repo.inside_scan_folder(conn, str(path)) is None


def _as_sent(raw: Mapping[str, object], ws: cfg.Workspace) -> list[tuple[str, str | None]]:
    """The root, each member's folder and the lead's folder as the request spelled them (links
    not resolved), each with the member's name as sent (None for the root and the lead): what
    ``path_changed`` names, so the board can point at the field (contracts/api.md)."""

    def spelled(value: object, fallback: Path) -> str:
        return value if isinstance(value, str) else str(fallback)

    listed = raw.get("members")
    entries = cast(list[object], listed) if isinstance(listed, list) else []
    out: list[tuple[str, str | None]] = [(spelled(raw.get("root"), ws.root), None)]
    for i, m in enumerate(ws.members):
        entry = entries[i] if i < len(entries) else None
        given = cast(dict[str, object], entry).get("path") if isinstance(entry, dict) else None
        out.append((spelled(given, m.path), m.name))
    if ws.lead.folder is not None:
        lead = raw.get("lead")
        given = cast(dict[str, object], lead).get("folder") if isinstance(lead, dict) else None
        out.append((spelled(given, ws.lead.folder), None))
    return out


def _named(code: str, spelled: str, member: str | None) -> ManageError:
    """A refusal of one of a new project's folders: ``{path, member?}``, the path as the request
    spelled it and, for a member's folder only, that agent's name as sent (contracts/api.md)."""
    err = ManageError(code, path=spelled)
    if member is not None:
        err.params["member"] = member
    return err


def create_project(
    locs: paths.Locations,
    data: Mapping[str, object],
    *,
    source: Source,
    user_id: str | None = None,
    require_scan_folder: bool = False,
    confirmed: Sequence[Confirmed] = (),
) -> Done:
    """A new project file (FR-009, FR-012): every validation of the models; ``name_taken`` /
    ``prefix_taken`` against every project, archived and removed ones too (FR-024);
    ``path_changed`` when the root, a member's or the lead's folder no longer exists. From the
    board (``require_scan_folder``) every member folder and the lead's folder must be inside a
    scan folder (``outside_scan_folders``, FR-005). An overlap with the lead needs ``confirmed``
    (``overlap_unconfirmed``, FR-037, FR-038). Writes only the project file. A member ``id`` the
    caller sent is dropped: ids are minted here (``with_ids``), never chosen (review W1)."""
    raw = cast(dict[str, object], _JSON.dump_python(dict(data), mode="json"))
    members = raw.get("members")
    if isinstance(members, list):
        raw["members"] = [
            {k: v for k, v in cast(dict[str, object], m).items() if k != "id"}
            if isinstance(m, dict) else m
            for m in cast(list[object], members)
        ]  # fmt: skip
    ws = _validate(locs, raw)
    folders = [m.path for m in ws.members] + ([ws.lead.folder] if ws.lead.folder else [])
    sent = _as_sent(raw, ws)
    if require_scan_folder:  # before any folder is looked at, links included (Principle I)
        skip = disc.SkipSet.default(locs)
        with _db(locs) as conn:
            for i, (p, (spelled, member)) in enumerate(zip([ws.root, *folders], sent, strict=True)):
                if disc.is_skipped(p, skip) if i == 0 else _not_allowed(conn, p, skip):
                    raise _named("outside_scan_folders", spelled, member)
    ws = _resolved(locs, ws)
    folders = [m.path for m in ws.members] + ([ws.lead.folder] if ws.lead.folder else [])
    for p, (spelled, member) in zip([ws.root, *folders], sent, strict=True):
        if not p.is_dir():
            raise _named("path_changed", spelled, member)
    for m in ws.members:
        _not_rubbans(locs, m.path)
    others: list[Path] = []
    for n in cfg.list_workspaces(locs, include_archived=True):
        others += _roots(locs, n)
    _prepare(locs, [*others, *ws.protected_roots()])
    with _locked(locs, ws.name), _db(locs) as conn:
        if _file(locs, ws.name).exists():
            raise ManageError("name_taken", name=ws.name)
        held = repo.removed_project_holding(conn, name=ws.name, prefix=ws.ticket_prefix)
        if held is not None and held.name == ws.name:
            raise ManageError("name_taken", name=ws.name)
        ws, told = _confirm_overlaps(locs, ws, confirmed)
        new, rev = _write_reserving(locs, conn, ws)
        _record(conn, ws.name, [("project.create", {"project": ws.name})], source, user_id)
    return Done(new, rev, overlaps=[overlap_view(o) for o in told])


def _project_names(ws: cfg.Workspace) -> list[str]:
    return _launch_names([*(m.name for m in ws.members), LEAD])


def _set_project_archived(
    locs: paths.Locations, project: str, archived: bool, *, source: Source, user_id: str | None
) -> Done:
    _slug(project)
    _prepare(locs, _roots(locs, project))
    try:
        names = _project_names(cfg.load_workspace(_file(locs, project))) if archived else []
    except cfg.ConfigError, OSError:
        names = []
    with _locked(locs, project, names) as busy, _db(locs) as conn:
        _finish(locs, conn, project)
        ws, rev = _load(locs, project)
        if (ws.archived_at is not None) == archived:
            return Done(ws, rev)
        if archived:
            if set(_project_names(ws)) - set(names):
                raise ManageError("stale", current=ws, revision=rev)  # agents added meanwhile
            _refuse_project_live(conn, ws, busy)
        new = _validate(locs, ws.model_dump(mode="json", by_alias=True)
                        | {"archived_at": _now() if archived else None})  # fmt: skip
        new, rev = _write(locs, new)
        if archived:
            _not_running(locs, project)
        key = "project.archive" if archived else "project.restore"
        _record(conn, project, [(key, {"project": project})], source, user_id)
    return Done(new, rev)


def _not_running(locs: paths.Locations, project: str) -> None:
    """Nothing of the project is live (checked under its locks): its ``<state>/running`` marker
    goes, so an archived or removed project is never listed or kept as running (review W4). A
    project start or stop holding the project's lock right now keeps it; that one clears it."""
    with contextlib.suppress(lock.WorkspaceLockedError):
        lock.release(locs, project)


def archive_project(
    locs: paths.Locations, project: str, *, source: Source, user_id: str | None = None
) -> Done:
    """FR-021, FR-022: not listed and never started until restored; refused while any of its
    sessions is live or starting (``project_live`` with ``sessions``)."""
    return _set_project_archived(locs, project, True, source=source, user_id=user_id)


def restore_project(
    locs: paths.Locations, project: str, *, source: Source, user_id: str | None = None
) -> Done:
    return _set_project_archived(locs, project, False, source=source, user_id=user_id)


def remove_project(
    locs: paths.Locations,
    project: str,
    *,
    source: Source,
    user_id: str | None = None,
    clear_records: bool = False,
) -> Done:
    """FR-024: the project file goes; its records stay, labelled with a ``removed_project`` row
    that keeps its retention, name and prefix reserved. Refused while live (``project_live``).
    ``clear_records`` deletes its records now (research R10: that project's only), which frees
    its name and prefix."""
    _slug(project)
    _prepare(locs, _roots(locs, project))
    try:
        names = _project_names(cfg.load_workspace(_file(locs, project)))
    except cfg.ConfigError, OSError:
        names = []
    with _locked(locs, project, names) as busy, _db(locs) as conn:
        _finish(locs, conn, project)
        ws, rev = _load(locs, project)
        if set(_project_names(ws)) - set(names):
            raise ManageError("stale", current=ws, revision=rev)  # agents added meanwhile
        _refuse_project_live(conn, ws, busy)
        repo.mark_removed_project(conn, project, prefix=ws.ticket_prefix,
                                  history_max_age_days=ws.history.max_age_days,
                                  history_max_messages=ws.history.max_messages,
                                  removed_by=user_id)  # fmt: skip
        _file(locs, project).unlink()
        _not_running(locs, project)
        _record(conn, project, [("project.remove", {"project": project})], source, user_id)
        deleted = None
        if clear_records:
            deleted = reset.purge(conn, locs, project=project).counts()
    return Done(None, None, deleted=deleted)


# --- scan folders, browsing and scans (FR-004 to FR-006, research R7) ----------------------------

# ``settings_change.workspace`` of a change that belongs to no project: a scan folder is the
# host's (data-model.md ``scan_folder``), so it is in no project's change list.
HOST_WIDE = ""


@contextlib.contextmanager
def barrier(locs: paths.Locations) -> Generator[None]:
    """Research R11: work that must not overlap a reset (a scan, a browse, a scan-folder change)
    holds the reset barrier shared for its duration; while a reset holds it: ``resetting``."""
    try:
        with lock.reset_barrier(locs, "shared"):
            yield
    except lock.ResettingError as exc:
        raise ManageError("resetting") from exc


def responsible_app() -> str | None:
    """The app macOS privacy asks about for Rubban's process: the terminal it was started from,
    whose grants a service it starts inherits (research R7, INFERRED; quickstart Q5). An
    identifier, never prose; None when not known."""
    bundle = "__CFBundleIdentifier"  # macOS sets it for an app's processes, spelled so
    return os.environ.get("TERM_PROGRAM") or os.environ.get(bundle) or None


def _check_scan_folder(path: Path) -> None:
    """A folder Rubban can list as the user it runs as, without a password (FR-004)."""
    from rubban.service import readiness  # here: readiness reaches the service app

    state = readiness.folder_state(path)
    if state is readiness.FolderState.MISSING:
        raise ManageError("not_a_folder", path=str(path))
    if state is readiness.FolderState.UNREADABLE:
        raise ManageError("folder_unreadable", path=str(path))
    if state is readiness.FolderState.REFUSED:
        raise ManageError("refused_by_system", path=str(path), hint_app=responsible_app())


def add_scan_folder(
    locs: paths.Locations, path: Path, *, source: Source, user_id: str | None = None
) -> str:
    """Allow scans in ``path`` (FR-004): absolute; never one of the skipped folders (Rubban's own,
    Claude Code's or a credential folder: ``rubban_folder``), decided before the folder is looked
    at (Principle I); a folder (``not_a_folder``) Rubban may list (``folder_unreadable``,
    ``refused_by_system`` with the app to grant). Stored resolved; a new one is recorded
    (``scan_folder.add``). Returns the stored path."""
    if not path.is_absolute():
        raise ManageError("path_not_absolute", path=str(path))
    skip = disc.SkipSet.default(locs)
    with barrier(locs):
        if disc.is_skipped(path, skip):
            raise ManageError("rubban_folder", path=str(path))
        _check_scan_folder(path)
        with _db(locs) as conn, repo.transaction(conn):
            resolved = repo.canonical_folder(str(path))
            if disc.is_skipped(Path(resolved), skip):  # a link swapped meanwhile
                raise ManageError("rubban_folder", path=str(path))
            known = any(f.path == resolved for f in repo.scan_folders(conn))
            repo.add_scan_folder(conn, resolved, source=source, added_by=user_id)
            if not known:
                repo.add_settings_change(conn, HOST_WIDE, "scan_folder.add", {"path": resolved},
                                         user_id, source=source)  # fmt: skip
    return resolved


def remove_scan_folder(
    locs: paths.Locations, path: str, *, source: Source, user_id: str | None = None
) -> str:
    """Stop allowing scans in a folder, named as stored or by any path resolving to it
    (``scan_folder_unknown`` otherwise). Agents already inside it keep working. Returns the
    stored path. A skipped path (as ``add_scan_folder``) is matched as spelled only: it is never
    canonicalised, which would list the folders on its way (Principle I)."""
    skip = disc.SkipSet.default(locs)
    with barrier(locs), _db(locs) as conn, repo.transaction(conn):
        resolvable = os.path.isabs(path) and not disc.is_skipped(Path(path), skip)
        spellings = {path, repo.canonical_folder(path)} if resolvable else {path}
        stored = next((f.path for f in repo.scan_folders(conn) if f.path in spellings), None)
        if stored is None:
            raise ManageError("scan_folder_unknown", path=path)
        repo.remove_scan_folder(conn, stored)
        repo.add_settings_change(conn, HOST_WIDE, "scan_folder.rm", {"path": stored}, user_id,
                                 source=source)  # fmt: skip
    return stored


def scan_folders(locs: paths.Locations) -> list[repo.ScanFolder]:
    with _db(locs) as conn:
        return repo.scan_folders(conn)


def _inside(locs: paths.Locations, path: Path, skip: disc.SkipSet, raw: str) -> None:
    """FR-005: ``outside_scan_folders`` unless ``path`` resolves inside a scan folder. A skipped
    path is outside whatever holds it, so it is never listed or scanned (FR-005a). The refusal
    names ``raw``, the path as the request spelled it, never what a link resolved it to."""
    with _db(locs) as conn:
        if _not_allowed(conn, path, skip):
            raise ManageError("outside_scan_folders", path=raw)


def _absolute_path(raw: str) -> Path:
    path = Path(raw)
    if not path.is_absolute():
        raise ManageError("path_not_absolute", path=raw)
    return path


def browse(locs: paths.Locations, raw: str) -> dict[str, object]:
    """``GET /folders/browse`` (contracts/api.md): the folders directly inside ``raw``, which
    must be inside a scan folder, checked again on the path as it was read (FR-005)."""
    path = _absolute_path(raw)
    skip = disc.SkipSet.default(locs)
    with barrier(locs):
        _inside(locs, path, skip, raw)
        found = disc.browse(path, skip=skip)
        if found.state == "skipped":
            raise ManageError("outside_scan_folders", path=raw)
        _inside(locs, found.path, skip, raw)  # a link swapped after the check is not followed
    return {
        "path": str(found.path),
        "state": found.state,
        "entries": [{"name": e.name, "path": str(e.path), "state": e.state,
                     "signals": list(e.signals)} for e in found.entries],
    }  # fmt: skip


def scan(locs: paths.Locations, raw: str, *, show_folded: bool = False) -> dict[str, object]:
    """``POST /scan`` (contracts/api.md, FR-006, FR-018a): ``rub init``'s discovery, bounded
    (``stopped_early`` names the bound), of a folder inside a scan folder, with the agents
    already in each candidate and whether Claude Code has run there."""
    path = _absolute_path(raw)
    skip = disc.SkipSet.default(locs)
    with barrier(locs):
        _inside(locs, path, skip, raw)
        result = disc.scan(path, skip=skip)
        _inside(locs, result.folder, skip, raw)
        known = overlaps.Folders.load(locs)
    return disc.scan_view(result, show_folded=show_folded, already_in=known.already_in)


def _project_folder(locs: paths.Locations, path: Path) -> bool:
    """``path`` is an agent's or a chosen lead folder of a project (FR-005: always allowed)."""
    target = overlaps.key(path)
    return any(p.path == target for p in overlaps.Folders.load(
        locs, include_archived=True).participants)  # fmt: skip


def inherited(locs: paths.Locations, raw: str) -> list[dict[str, object]]:
    """``GET /inherited`` (contracts/api.md, FR-013): what a session in ``raw`` would inherit,
    as ``rub init``'s checklist lists it, for a folder inside a scan folder or a project's agent
    or lead folder."""
    path = _absolute_path(raw)
    skip = disc.SkipSet.default(locs)
    if disc.is_skipped(path, skip):
        raise ManageError("outside_scan_folders", path=raw)
    with _db(locs) as conn:
        allowed = repo.inside_scan_folder(conn, str(path)) is not None
    if not allowed and not _project_folder(locs, path):
        raise ManageError("outside_scan_folders", path=raw)
    if not path.is_dir():
        raise ManageError("path_changed", path=str(path))
    return inh.view(inh.scan(path))


# --- the Agents page: observations, refresh, the view (FR-013, FR-018, contracts/api.md) ---------


def member_name(ws: cfg.Workspace, ref: str) -> str:
    """The agent a route's ``{id}`` names: its id, or its name (a member never saved since 012
    has no id yet); ``LEAD`` for ``lead``. ``unknown_member`` otherwise."""
    if ref == cfg.LEAD_PARTICIPANT:
        return LEAD
    for m in ws.members:
        if m.id == ref:
            return m.name
    if ws.member(ref) is not None:
        return ref
    raise ManageError("unknown_member", name=ref)


def _folder_state(path: Path) -> str:
    from rubban.service import readiness  # here: readiness reaches the service app

    return readiness.folder_state(path).value


def _store_observation(
    conn: sqlite3.Connection,
    project: str,
    name: str,
    path: Path,
    kept: Iterable[Path],
    decided: Mapping[str, bool] | None,
) -> tuple[obs_mod.Observation, str]:
    seen = obs_mod.observe(path, state=_folder_state(path), kept=kept, decided=decided)
    row = repo.put_folder_observation(
        conn, project, "" if name == LEAD else name, state=seen.state, signals=seen.signals,
        inherited=seen.inherited, seen_before=seen.seen_before,
    )  # fmt: skip
    return seen, row.observed_at


def observe_agent(
    conn: sqlite3.Connection, ws: cfg.Workspace, name: str
) -> dict[str, object] | None:
    """Observe one agent's folder (``LEAD``: a chosen lead folder; None for Rubban's own) now,
    store it (``folder_observation``) and return its view. The baseline (``detected``) is never
    changed here (FR-018); a file not decided before stays undecided, so excluded (FR-013)."""
    if name == LEAD:
        if ws.lead.folder is None:
            return None
        path, kept, detected = ws.lead.folder, ws.lead.inherit, ws.lead.detected
    else:
        m = _member(ws, name)
        path, kept, detected = m.path, m.inherit, m.detected
    before = repo.folder_observation(conn, ws.name, "" if name == LEAD else name)
    decided = obs_mod.decisions(before.inherited) if before is not None else None
    seen, at = _store_observation(conn, ws.name, name, path, kept, decided)
    return obs_mod.view(seen, (str(x) for x in detected), at)


def refresh_member(
    locs: paths.Locations,
    project: str,
    ref: str,
    *,
    source: Source,
    user_id: str | None = None,
    revision: str | None = None,
) -> Done:
    """FR-018: the folder's current signals become the accepted baseline (``detected``) of the
    agent ``ref`` (id, name or ``lead``), and every inherited file there now counts as decided
    (kept ones kept, others excluded)."""
    _slug(project)
    _prepare(locs, _roots(locs, project))
    with _locked(locs, project), _db(locs) as conn:
        _finish(locs, conn, project)
        ws, rev = _load(locs, project)
        _check_revision(ws, rev, revision)
        name = member_name(ws, ref)
        if name == LEAD:
            if ws.lead.folder is None:
                raise ManageError("unknown_member", name=ref)
            path, kept = ws.lead.folder, ws.lead.inherit
            lead = ws.lead.model_copy(update={"detected": disc.signals_for(path)})
            new = _validate(locs, ws.model_copy(update={"lead": lead}).model_dump(
                mode="json", by_alias=True))  # fmt: skip
        else:
            m = _member(ws, name)
            path, kept = m.path, m.inherit
            new = _replace(locs, ws, m.model_copy(update={"detected": disc.signals_for(path)}),
                           name)  # fmt: skip
        new, rev = _write(locs, new)
        _store_observation(conn, project, name, path, kept,
                           obs_mod.decisions(obs_mod.all_decided(path)))  # fmt: skip
        signals = [str(x) for x in disc.signals_for(path)]
        if name == LEAD:  # FR-028: the lead's baseline is a recorded change too
            _record(conn, project, [("lead.detected", {"detected": signals})], source, user_id)
        else:
            change = {"member": name, "changes": {"detected": signals}}
            _record(conn, project, [("member.edit", change)], source, user_id)
    return Done(new, rev)


def member_settings(m: cfg.Member) -> dict[str, object]:
    """One agent's settings as the Agents page shows and edits them (contracts/api.md)."""
    data = m.model_dump(mode="json")
    return {k: data.get(k) for k in ("id", "name", "path", "role", "model", "start_commands",
                                     "inherit", "brief", "worktrees", "remote_control",
                                     "bypass_permissions", "archived_at")}  # fmt: skip


def _lead_settings(ws: cfg.Workspace) -> dict[str, object]:
    lead = ws.lead.model_dump(mode="json")
    out: dict[str, object] = {
        k: lead.get(k) for k in ("enabled", "model", "folder", "inherit", "remote_control")
    }
    return out | {"folder_kind": "rubban" if ws.lead.folder is None else "chosen"}


def settings_view(ws: cfg.Workspace) -> dict[str, object]:
    """The project's lead and agents settings as they are (``stale`` carries it, FR-016)."""
    return {"lead": _lead_settings(ws), "agents": [member_settings(m) for m in ws.members]}


def agents_view(locs: paths.Locations, project: str) -> dict[str, object]:
    """``GET /projects/{p}/agents`` (contracts/api.md): the project's revision, its lead and
    agents with their settings, running threads and a fresh folder observation each (stored,
    FR-018), and the removed agents whose records are kept ("Former members", FR-024)."""
    _slug(project)
    with _db(locs) as conn:
        ws, rev = _load(locs, project)
        lead = _lead_settings(ws) | {
                 "observation": observe_agent(conn, ws, LEAD),
                 "live": [_thread_view(t) for t in _live_threads(conn, project, LEAD)]}  # fmt: skip
        agents = [
            member_settings(m) | {
                "live": [_thread_view(t) for t in _live_threads(conn, project, m.name)],
                "observation": observe_agent(conn, ws, m.name),
            }
            for m in ws.members
        ]  # fmt: skip
        removed = [{"name": r.name, "id": r.agent_id, "removed_at": r.removed_at}
                   for r in repo.removed_agents(conn, project)]  # fmt: skip
    return {"revision": rev, "lead": lead, "agents": agents, "removed": removed}


def _thread_view(t: Mapping[str, object]) -> dict[str, object]:
    return {"conversation": t.get("conversation"), "ref": t.get("ref")}
