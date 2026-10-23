"""`rub up`, `status`, `attach`, `down`, `serve` (FR-010 to FR-018, contracts/cli.md)."""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import typer

from rubban import paths, versioncheck
from rubban.cli.common import (
    Exit,
    fail,
    load_workspace,
    locations,
    ready,
    ready_all,
    resolve_workspace_name,
    say,
    warn,
    workspace_file,
)
from rubban.cli.conversation import short_ids
from rubban.cli.init import opened_before
from rubban.cli.project import owner_id, show_projects
from rubban.config import models as cfg
from rubban.launch import argv as argv_mod
from rubban.launch import conversation as conv
from rubban.launch import lead as lead_mod
from rubban.launch import lock, tmux
from rubban.launch import project as project_mod
from rubban.launch import settings as settings_mod
from rubban.messages import MissingMessageError, msg
from rubban.service import runner
from rubban.service.reconcile import Reconciler
from rubban.service.state import Card, derive
from rubban.store import db, repo


def _check_tools() -> None:
    for tool in ("claude", "tmux"):
        c = versioncheck.check_tool(tool)
        if c.status is not versioncheck.Status.OK:
            fail(
                Exit.PRECONDITION,
                f"cli:up.tool_{c.status}",
                tool=tool,
                found=".".join(map(str, c.found or ())) or "-",
                required=".".join(map(str, c.required)),
            )
    ttyd = versioncheck.check_tool("ttyd")
    if ttyd.status is not versioncheck.Status.OK:
        warn("cli:up.ttyd_unavailable")
    sign_in = versioncheck.check_sign_in()
    if sign_in is versioncheck.SignIn.SIGNED_OUT:
        fail(Exit.PRECONDITION, "cli:up.signed_out")
    if sign_in is versioncheck.SignIn.UNKNOWN:
        warn("cli:up.sign_in_unknown")


def aux_state(conn: sqlite3.Connection, launch: repo.Launch) -> tuple[str, int | None]:
    """Side windows send no hooks: their state is running / exited (with code) / unknown."""
    live = repo.liveness(conn, launch.id)
    if live is None:
        return "unknown", None
    kind, detail = live
    if kind == "pane_alive":
        return "running", None
    code = detail.get("exit_code")
    return "exited", code if isinstance(code, int) else None


def up(
    workspace: str | None,
    no_lead: bool,
    only: list[str] | None,
    resume_last: bool = False,
    all_members: bool = False,
) -> None:
    """011 FR-015: the lead (and the service); a member starts when a conversation calls it,
    unless named with ``--only`` or all of them with ``--all-members``."""
    locs = locations()
    ws = load_workspace(locs, workspace)
    locs = ready(locs, ws)
    _check_tools()
    unknown = [n for n in (only or []) if ws.member(n) is None]
    if unknown:
        fail(Exit.USAGE, "cli:errors.unknown_member", name=", ".join(unknown))
    # A project with no lead has nothing to call its members: they start, as before 011.
    every = all_members or not ws.lead.enabled
    members = [m for m in ws.members if every or (only and m.name in only)]
    if not members:
        say("cli:up.members_on_demand")
    worst = Exit.OK
    try:
        with lock.hold(locs, ws.name):
            conn = db.connect(locs.database)
            version = conv.claude_version() if resume_last else None
            for m in members:
                cid = project_mod.last_resumable(conn, ws, m.name, version) if resume_last else None
                detail: dict[str, object] = {}
                try:
                    started = project_mod.start_member(locs, conn, ws, m, resume=cid)
                    outcome = project_mod.resume_outcome(started.outcome, resume_last, cid)
                    detail = started.detail
                except argv_mod.ClaudeMissingError:
                    fail(
                        Exit.PRECONDITION,
                        "cli:up.tool_missing",
                        tool="claude",
                        found="-",
                        required="-",
                    )
                except tmux.TmuxError as exc:
                    outcome = "clash" if exc.code == "name_clash" else "tmux_failed"
                holder = detail.get("conversation")
                if outcome == "folder_held" and isinstance(holder, str):
                    # Name the holder (contracts/cli.md exit 4), even one in another project.
                    shorts = short_ids(repo.conversation_ids(conn, cfg.list_workspaces(locs)))
                    say(
                        "cli:up.member.folder_held_by",
                        name=m.name,
                        conversation=shorts.get(holder, holder),
                        project=detail.get("project"),
                    )
                elif outcome.startswith(f"{project_mod.FAILED}:"):  # the real refusal (E2)
                    say("cli:up.member.failed", name=m.name, code=outcome.split(":", 1)[1])
                else:
                    say(f"cli:up.member.{outcome}", name=m.name, path=m.path)
                worst = _worse(worst, outcome)
            if ws.lead.enabled and not no_lead and not only:
                cid = project_mod.last_resumable(conn, ws, None, version) if resume_last else None
                lead = lead_mod.start(locs, conn, ws, resume=cid, bootstrap=True)
                outcome = project_mod.resume_outcome(lead.outcome, resume_last, cid)
                _say_lead(locs, conn, outcome, lead.detail)
                worst = _worse(worst, outcome)
                if outcome in ("started", "resumed", "started_new", "running") and not (
                    opened_before(lead_mod.lead_dir(locs, ws.name))
                ):
                    warn("cli:up.lead_trust", name=ws.name)
            else:
                say("cli:up.lead.skipped")
            conn.close()
            # Still under the lock: no race with `down`.
            with lock.service(locs):
                if runner.running_pid(locs) is not None:
                    say("cli:up.service_running")
                elif not _start_service(locs, ws.name):
                    worst = Exit.CONFLICT if worst is Exit.OK else worst
    except lock.WorkspaceLockedError as exc:
        fail(Exit.CONFLICT, "cli:up.locked", name=exc.holder)
    say("cli:up.attach_hint", name=ws.name)
    if worst is not Exit.OK:
        raise typer.Exit(int(worst))


def excluded_paths(settings_path: str | None) -> list[str]:
    """The files a launch's settings exclude. A settings file removed or damaged since launch
    reads as "nothing known to be excluded", never as a crash (akhiq T090 cycle 7)."""
    data: object = {}
    if settings_path:
        with contextlib.suppress(OSError, ValueError), open(settings_path, encoding="utf-8") as fh:
            data = json.load(fh)
    if not isinstance(data, dict):
        return []
    excluded = cast(dict[str, object], data).get("claudeMdExcludes")
    return [str(p) for p in cast(list[object], excluded)] if isinstance(excluded, list) else []


def cards(
    conn: sqlite3.Connection, workspace: str, user_id: str | None
) -> list[tuple[repo.Launch, Card]]:
    now = datetime.now(UTC)
    out: list[tuple[repo.Launch, Card]] = []
    for launch in repo.active_launches(conn, workspace):
        opened = repo.last_opened(conn, user_id, launch.id) if user_id else None
        card = derive(
            repo.observations(conn, launch.id),
            launched_at=launch.started_at,
            ended_at=launch.ended_at,
            last_opened_at=opened,
            now=now,
        )
        out.append((launch, card))
    return out


def _reason(code: str | None) -> str:
    """Catalogue text for known reasons; an unknown code (e.g. a new end reason reported by
    Claude Code) is shown as the code itself rather than hidden."""
    if not code:
        return ""
    try:
        return msg(f"cli:reasons.{code}")
    except MissingMessageError:
        return code


def status(
    workspace: str | None, show_config: bool, as_json: bool, all_projects: bool = False
) -> None:
    if all_projects:
        if workspace:
            fail(Exit.USAGE, "cli:status.all_or_workspace")
        show_projects(as_json, with_service=True)
        return
    locs = locations()
    ws = load_workspace(locs, workspace)
    locs = ready(locs, ws)
    conn = db.connect(locs.database)
    # Fresh liveness (a crash never reads "working"); a read never sweeps retention (W5).
    Reconciler(conn, ws.name, locs=locs, sweep=False).tick()
    service = "running" if runner.running_pid(locs) else "stopped"
    rows = cards(conn, ws.name, owner_id(conn))
    now = datetime.now(UTC)
    sessions = [(lch, c) for lch, c in rows if not lch.side]  # sessions only
    lead_row = next(((lch, c) for lch, c in sessions if lch.kind == "lead_session"), None)
    if as_json:
        out = {
            "workspace": ws.name,
            "service": service,
            "sessions": [
                {
                    "name": lch.name,
                    "kind": lch.kind,
                    "lane": c.lane.value,
                    "reason": c.reason,
                    "source": c.source,
                    "observed_at": c.observed_at.isoformat() if c.observed_at else None,
                    "age_seconds": c.age_seconds(now),
                    "tmux": lch.tmux_session,
                    "address": lch.session_name,  # 011: its messaging address, its thread
                    # Claude Code exposes no signal for a session's inbound-message policy
                    # (research E25), so it is reported as unknown, never guessed (FR-031).
                    "message_policy": "unknown",
                    "windows": [
                        {"name": a.tmux_window, "state": st, "exit_code": code}
                        for a, _ac in rows
                        if a.kind == "aux_window" and a.tmux_session == lch.tmux_session
                        for st, code in [aux_state(conn, a)]
                    ],
                    **(_config_json(ws, lch) if show_config else {}),
                }
                for lch, c in sessions
                if lch.kind == "member_session"
            ],
            "lead": (
                {
                    "state": "running",
                    "lane": lead_row[1].lane.value,
                    "address": lead_row[0].session_name,
                    **(_config_json(ws, lead_row[0]) if show_config else {}),
                }
                if lead_row
                else {"state": "not_running", "lane": None}
            ),
        }
        typer.echo(json.dumps(out, ensure_ascii=False, indent=2))
        conn.close()
        return
    say("cli:status.header", name=ws.name, service=msg(f"cli:status.service_{service}"))
    for lch, c in sessions:
        age = c.age_seconds(now)
        say(
            "cli:status.row",
            name=lch.name,
            lane=msg(f"cli:lanes.{c.lane.value}"),
            reason=_reason(c.reason),
            source=c.source or "-",
            age=msg("cli:status.age", seconds=age)
            if age is not None
            else msg("cli:status.age_unknown"),
        )
        for a, _ac in rows:
            if a.kind == "aux_window" and a.tmux_session == lch.tmux_session:
                st, code = aux_state(conn, a)
                say(
                    f"cli:status.window_{st}",
                    name=a.tmux_window,
                    code="?" if code is None else code,
                )
        if show_config:
            say("cli:status.argv", argv=" ".join(lch.argv))
            # This session's Remote Control as launched, and what the next launch gets (D-27).
            # Whether it is on now comes from its hooks, which only the service sees (002
            # research F-rc): `rub status` never claims it.
            rc_on, rc_source = ws.remote_control_for(lch.member)
            say(f"cli:status.remote_control.{rc_source}", state=_rc_text(lch),
                next=msg("cli:status.on" if rc_on else "cli:status.off"))  # fmt: skip
            if lch.ended_at is None:
                say("cli:status.rc_live")
            for p in excluded_paths(lch.settings_path):
                say("cli:status.excluded", path=p)
            member = ws.member(lch.member) if lch.member else None
            for p in member.inherit if member else ():
                say("cli:status.included", path=p)
            if member is not None:  # FR-051: the brief choice beside the inheritance choices
                state = msg("cli:status.on" if member.brief else "cli:status.off")
                given = "-" if lch.brief_revision is None else lch.brief_revision
                say("cli:status.brief", state=state, revision=given)
                copies = msg("cli:status.on" if member.worktrees else "cli:status.off")
                say("cli:status.worktrees", state=copies)
            typer.echo(_status_line_text(lch))
    if lead_row is None:
        say("cli:status.no_lead")
    conn.close()


PARTIAL_OUTCOMES = ("missing_path", "tmux_failed", "brief_invalid")


def _worse(worst: Exit, outcome: str) -> Exit:
    """`rub up`'s exit code after one more outcome: a held folder or a name clash is a conflict
    (4); any other failure, members' and the lead's alike, a partial start (5) (E3)."""
    if outcome in ("clash", "folder_held"):
        return Exit.CONFLICT
    failed = outcome in PARTIAL_OUTCOMES or outcome.startswith(f"{project_mod.FAILED}:")
    return Exit.PARTIAL if failed and worst is Exit.OK else worst


def _say_lead(
    locs: paths.Locations, conn: sqlite3.Connection, outcome: str, detail: dict[str, object]
) -> None:
    holder = detail.get("conversation")
    if outcome == "folder_held" and isinstance(holder, str):
        shorts = short_ids(repo.conversation_ids(conn, cfg.list_workspaces(locs)))
        say("cli:up.lead.folder_held_by", conversation=shorts.get(holder, holder),
            project=detail.get("project"))  # fmt: skip
    elif outcome.startswith(f"{project_mod.FAILED}:"):
        say("cli:up.lead.failed", code=outcome.split(":", 1)[1])
    else:
        say(f"cli:up.lead.{outcome}")


def _rc_text(lch: repo.Launch) -> str:
    """What the session's command line started it with (D-27): never a claim about now."""
    if lch.remote_control and lch.remote_control_name:
        return msg("cli:status.rc_started_on_named", name=lch.remote_control_name)
    # On without a title: a launch recorded before titles existed (001's bare --remote-control).
    return msg("cli:status.rc_started_on" if lch.remote_control else "cli:status.rc_started_off")


# The settings layers ``cli:status.status_line_layer`` names (managed has its own line).
STATUS_LINE_LAYERS = ("local", "project", "user")
# The outcomes whose line names the layer that decided them.
_NAMES_LAYER = frozenset({"command", "off", "unsupported"})


def _status_line_text(lch: repo.Launch) -> str:
    """``--show-config``'s status line row (008): what was decided and the layer it came from,
    in words. Never the owner's command, which may embed a secret. An outcome whose line names
    its layer, with no layer known in words, is the ``unknown`` line (never a bare "?")."""
    shown = settings_mod.shown_status_line(lch.statusline, lch.settings_path)
    outcome, layer = shown["outcome"], shown["layer"]
    if outcome in _NAMES_LAYER and layer not in STATUS_LINE_LAYERS:
        return msg("cli:status.status_line.unknown")
    words = msg(f"cli:status.status_line_layer.{layer}") if layer in STATUS_LINE_LAYERS else ""
    minimum = ".".join(str(n) for n in versioncheck.CAPABILITIES["statusline_usage"])
    return msg(f"cli:status.status_line.{outcome}", layer=words, version=minimum)


def _config_json(ws: cfg.Workspace, lch: repo.Launch) -> dict[str, object]:
    """What a session was configured with (``--show-config``): its command line, settings,
    and the brief choice with the revision this launch was given (FR-051)."""
    m = ws.member(lch.member) if lch.member else None
    return {
        "argv": lch.argv,
        "settings": lch.settings_path,
        "brief": m.brief if m is not None else None,
        "brief_revision": lch.brief_revision,
        "worktrees": m.worktrees if m is not None else None,
        # What its command line started it with (D-27); whether it is on now is the board's to
        # say, from the session's hooks (002 research F-rc).
        "remote_control": lch.remote_control,
        "remote_control_name": lch.remote_control_name if lch.remote_control else None,
        "remote_control_reading": "argv",
        "remote_control_next": ws.remote_control_for(lch.member)[0],
        "remote_control_source": ws.remote_control_for(lch.member)[1],
        # 008: what was decided and the layer it came from; never the owner's command, which
        # may embed a secret.
        "status_line": settings_mod.shown_status_line(lch.statusline, lch.settings_path),
    }


def attach(name: str, workspace: str | None) -> None:
    locs = locations()
    ws = load_workspace(locs, workspace)
    if name != "lead" and ws.member(name) is None:
        fail(Exit.USAGE, "cli:errors.unknown_member", name=name)
    session = tmux.session_name(ws.name, name)
    found = tmux.find(session)
    if found is None or not found.owned:
        fail(Exit.PRECONDITION, "cli:attach.not_running", name=name)
    argv = tmux.view_argv(session, _thread_window(ws, name, session))
    os.execv(argv[0], argv)  # noqa: S606 — replace this process with tmux


def _thread_window(ws: cfg.Workspace, name: str, session: str) -> str:
    """The window ``rub attach`` opens on: the member's (or the lead's) newest conversation in
    its own folder. 011: each thread has its own window; side windows and separate copies are
    not it. Its first window when there is none."""
    m = ws.member(name)
    side = {c.name for c in m.start_commands} if m is not None else set[str]()
    names = [w.name for w in tmux.windows(session)]
    threads = [n for n in names if n not in side and not n.startswith(cfg.COPY_WINDOW_PREFIX)]
    return (threads or names or [tmux.CLAUDE_WINDOW])[-1]


class _StopFailedError(RuntimeError):
    pass


def _stop_one(locs: paths.Locations, name: str) -> project_mod.ProjectStop:
    """Stop one project by name under its lock. Raises WorkspaceLockedError or
    _StopFailedError."""
    with lock.hold(locs, name, release=True):
        conn = db.connect(locs.database)
        try:
            return project_mod.stop_project(conn, name, locs=locs)
        except tmux.TmuxError as exc:
            raise _StopFailedError from exc
        finally:
            conn.close()


def _readable(locs: paths.Locations, name: str) -> bool:
    try:
        cfg.load_workspace(workspace_file(locs, name))
    except cfg.ConfigError:
        return False
    return True


def down(workspace: str | None, keep_service: bool, all_projects: bool = False) -> None:
    if all_projects and workspace:
        fail(Exit.USAGE, "cli:down.all_or_workspace")
    locs = locations()
    worst = Exit.OK
    killed: list[str] = []
    copies: list[dict[str, object]] = []
    if all_projects:
        locs, _names = ready_all(locs, skip_unreadable=True)
        running = lock.running(locs)
        if not running:
            say("cli:down.nothing_running")
        for name in running:
            if not _readable(locs, name):
                warn("cli:down.definition_missing", name=name)
            try:
                stopped = _stop_one(locs, name)
                killed += stopped.killed
                copies += stopped.copies
            except lock.WorkspaceLockedError as exc:
                warn("cli:up.locked", name=exc.holder)
                worst = Exit.CONFLICT
            except _StopFailedError:
                warn("cli:down.tmux_failed_project", name=name)
                worst = Exit.PARTIAL if worst is Exit.OK else worst
    else:
        name = resolve_workspace_name(locs, workspace)
        if workspace and not _readable(locs, name) and name in lock.running(locs):
            # Started, then its definition was removed or broke: stop it by name.
            warn("cli:down.definition_missing", name=name)
            locs, _names = ready_all(locs, skip_unreadable=True)
        else:
            ws = load_workspace(locs, workspace)
            locs = ready(locs, ws)
        try:
            stopped = _stop_one(locs, name)
            killed, copies = stopped.killed, stopped.copies
        except lock.WorkspaceLockedError as exc:
            fail(Exit.CONFLICT, "cli:up.locked", name=exc.holder)
        except _StopFailedError:
            fail(Exit.PARTIAL, "cli:down.tmux_failed")
    # One service serves every project (D-26): it stops with the last one. Decided after this
    # project's record is gone and under the service lock, so concurrent ups and downs agree.
    service_stopped = False
    if not keep_service:
        with lock.service(locs):
            if not lock.running(locs):
                service_stopped = runner.stop(locs)
    for name in killed:
        say("cli:down.stopped", name=name)
    for c in copies:  # FR-072: a stopped copy conversation's copy stays, the user's (E4)
        say("cli:conv.copy_is_yours", path=c["copy_path"])
    if service_stopped:
        say("cli:down.service_stopped")
    elif not keep_service and runner.running_pid(locs) is not None:
        warn("cli:down.service_still_running")
    if worst is not Exit.OK:
        raise typer.Exit(int(worst))


def serve(workspace: str | None, detach: bool) -> None:
    locs = locations()
    ws = load_workspace(locs, workspace)
    locs = ready(locs, ws)
    if runner.running_pid(locs) is not None:
        say("cli:serve.already_running")
        return
    if detach:
        if not _start_service(locs, ws.name):
            raise typer.Exit(int(Exit.CONFLICT))
        return
    runner.run_foreground(locs, ws.name)


def _start_service(locs: paths.Locations, workspace: str) -> bool:
    """Start the service and say only what is true: started, or did not start."""
    if runner.start_detached(locs, workspace) is None:
        warn("cli:up.service_failed", log=str(locs.state / "service.log"))
        return False
    say("cli:up.service_started")
    return True


def lead_start(workspace: str | None) -> None:
    locs = locations()
    ws = load_workspace(locs, workspace)
    locs = ready(locs, ws)
    _check_tools()
    try:
        with lock.hold(locs, ws.name):
            conn = db.connect(locs.database)
            lead = lead_mod.start(locs, conn, ws)
            outcome = lead.outcome
            _say_lead(locs, conn, outcome, lead.detail)
            conn.close()
            started = True
            if outcome in ("started", "running"):
                with lock.service(locs):
                    if runner.running_pid(locs) is None:
                        started = _start_service(locs, ws.name)
    except lock.WorkspaceLockedError as exc:
        fail(Exit.CONFLICT, "cli:up.locked", name=exc.holder)
    if not started:
        raise typer.Exit(int(Exit.CONFLICT))
    if (code := _worse(Exit.OK, outcome)) is not Exit.OK:
        raise typer.Exit(int(code))


def lead_stop(workspace: str | None) -> None:
    locs = locations()
    ws = load_workspace(locs, workspace)
    locs = ready(locs, ws)
    try:
        with lock.hold(locs, ws.name):
            conn = db.connect(locs.database)
            stopped = lead_mod.stop(conn, ws, locs)
            conn.close()
    except lock.WorkspaceLockedError as exc:
        fail(Exit.CONFLICT, "cli:up.locked", name=exc.holder)
    say("cli:lead.stopped" if stopped else "cli:lead.not_running")


# --- board users (FR-063, FR-066) ---------------------------------------------------------------


def _users_db() -> sqlite3.Connection:
    """Users are host-wide, so the state folder is checked against every workspace's root and
    members before anything is created (Constitution II; akhiq T090 cycle 4 B2)."""
    locs = paths.resolve()
    roots: list[Path] = []
    for name in cfg.list_workspaces(locs):
        try:
            roots += cfg.load_workspace(workspace_file(locs, name)).protected_roots()
        except cfg.ConfigError as exc:
            fail(Exit.PRECONDITION, "cli:errors.config_invalid", code=exc.code, detail=exc.detail)
    try:
        paths.prepare(locs, roots)
    except paths.UnsafeLocationError as exc:
        fail(Exit.PRECONDITION, f"cli:errors.location.{exc.code}", path=exc.path)
    return db.connect(locs.database)


def _ask_password() -> str:
    while True:
        pw = typer.prompt(msg("cli:user.password"), hide_input=True, confirmation_prompt=True)
        if len(pw) >= 12:
            return pw
        warn("cli:user.password_too_short", min=12)


def user_add(username: str) -> None:
    from rubban.service import auth

    conn = _users_db()
    try:
        u = auth.create_user(conn, username, _ask_password())
    except auth.UserExistsError:
        fail(Exit.CONFLICT, "cli:user.exists", name=username)
    say("cli:user.added_owner" if u.is_owner else "cli:user.added", name=u.username)


def user_passwd(username: str) -> None:
    from rubban.service import auth

    conn = _users_db()
    u = auth.find_user(conn, username)
    if u is None:
        fail(Exit.USAGE, "cli:user.unknown", name=username)
    auth.set_password(conn, u.id, _ask_password())
    say("cli:user.password_changed", name=u.username)


def user_rm(username: str) -> None:
    from rubban.service import auth

    conn = _users_db()
    u = auth.find_user(conn, username)
    if u is None:
        fail(Exit.USAGE, "cli:user.unknown", name=username)
    if u.is_owner or not auth.remove_user(conn, u.id):
        fail(Exit.USAGE, "cli:user.cannot_remove_owner")
    say("cli:user.removed", name=u.username)


def user_revoke(username: str) -> None:
    from rubban.service import auth

    conn = _users_db()
    u = auth.find_user(conn, username)
    if u is None:
        fail(Exit.USAGE, "cli:user.unknown", name=username)
    auth.revoke_user_sessions(conn, u.id)
    say("cli:user.revoked", name=u.username)


def user_list(as_json: bool) -> None:
    from rubban.service import auth

    users = auth.list_users(_users_db())
    if as_json:
        typer.echo(json.dumps([{"username": u.username, "owner": u.is_owner} for u in users]))
        return
    for u in users:
        say("cli:user.row_owner" if u.is_owner else "cli:user.row", name=u.username)
