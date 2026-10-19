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
    say,
    warn,
    workspace_file,
)
from rubban.cli.init import opened_before
from rubban.config import models as cfg
from rubban.discovery import inheritance as inh
from rubban.launch import argv as argv_mod
from rubban.launch import lead as lead_mod
from rubban.launch import lock, settings, tmux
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


def _excludes(member: cfg.Member) -> list[paths.Path]:
    return inh.excludes_for(inh.scan(member.path), set(member.inherit))


def start_member(
    locs: paths.Locations, conn: sqlite3.Connection, ws: cfg.Workspace, member: cfg.Member
) -> str:
    """Start (or keep) one member's session and its side windows. Returns an outcome key."""
    name = tmux.session_name(ws.name, member.name)
    if not member.path.is_dir():
        return "missing_path"
    existing = tmux.find(name)
    if existing is not None and not existing.owned:
        return "clash"
    if existing is not None and tmux.claude_dead(name):
        # Our session is still there but its claude has exited: a missing piece (FR-013).
        tmux.kill_session(name, ws.name)
        existing = None
    settings_file = locs.workspace_state(ws.name) / "launch" / f"{member.name}.settings.json"
    argv = argv_mod.build(name=member.name, settings_file=settings_file, model=member.model)
    outcome = "running"
    token_hash: str | None = None  # unknown for a session that was already running
    if existing is None:
        # A new process gets a new hook secret; a running one keeps the settings it loaded.
        token = settings.new_token()
        token_hash = settings.token_hash(token)
        settings.write(
            locs, workspace=ws.name, member=member.name, excludes=_excludes(member), token=token
        )
        # A new process: any launch still recorded for this member describes a process that is
        # gone (e.g. its tmux session was killed by hand). Close it so nothing old carries over.
        for old in repo.active_launches(conn, ws.name):
            if old.member == member.name:
                repo.end_launch(conn, old.id)
        tmux.create_session(
            name=name, workspace=ws.name, member=member.name, cwd=member.path,
            window=tmux.CLAUDE_WINDOW, argv=argv,
        )  # fmt: skip
        outcome = "started"
    if repo.find_session_launch(conn, ws.name, member.name, "member_session") is None:
        repo.record_launch(
            conn, workspace=ws.name, member=member.name, kind="member_session",
            tmux_session=name, tmux_window=tmux.CLAUDE_WINDOW, argv=argv,
            settings_path=str(settings_file), cwd=str(member.path), hook_token_hash=token_hash,
        )  # fmt: skip
    present = {w.name for w in tmux.windows(name)}
    for cmd in member.start_commands:
        if cmd.name not in present:
            tmux.add_window(session=name, window=cmd.name, cwd=member.path, command=cmd.command)
            repo.record_launch(
                conn, workspace=ws.name, member=member.name, kind="aux_window",
                tmux_session=name, tmux_window=cmd.name, argv=[cmd.command], settings_path=None,
            )  # fmt: skip
    return outcome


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


def up(workspace: str | None, no_lead: bool, only: list[str] | None) -> None:
    locs = locations()
    ws = load_workspace(locs, workspace)
    locs = ready(locs, ws)
    _check_tools()
    unknown = [n for n in (only or []) if ws.member(n) is None]
    if unknown:
        fail(Exit.USAGE, "cli:errors.unknown_member", name=", ".join(unknown))
    members = [m for m in ws.members if not only or m.name in only]
    worst = Exit.OK
    try:
        with lock.hold(locs, ws.name):
            conn = db.connect(locs.database)
            for m in members:
                try:
                    outcome = start_member(locs, conn, ws, m)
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
                say(f"cli:up.member.{outcome}", name=m.name, path=m.path)
                if outcome == "clash":
                    worst = Exit.CONFLICT
                elif outcome in ("missing_path", "tmux_failed") and worst is Exit.OK:
                    worst = Exit.PARTIAL
            if ws.lead.enabled and not no_lead and not only:
                outcome = lead_mod.start(locs, conn, ws)
                say(f"cli:up.lead.{outcome}")
                if outcome == "clash":
                    worst = Exit.CONFLICT
                elif not opened_before(lead_mod.lead_dir(locs, ws.name)):
                    warn("cli:up.lead_trust", name=ws.name)
            else:
                say("cli:up.lead.skipped")
            conn.close()
            # Still under the lock: no race with `down`.
            if runner.running_pid(locs) is None and not _start_service(locs, ws.name):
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


def _owner_id(conn: sqlite3.Connection) -> str | None:
    r = conn.execute("SELECT id FROM board_user WHERE is_owner = 1").fetchone()
    return r["id"] if r else None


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


def status(workspace: str | None, show_config: bool, as_json: bool) -> None:
    locs = locations()
    ws = load_workspace(locs, workspace)
    locs = ready(locs, ws)
    conn = db.connect(locs.database)
    Reconciler(conn, ws.name).tick()  # fresh liveness, so a crash never reads as "working"
    service = "running" if runner.running_pid(locs) else "stopped"
    rows = cards(conn, ws.name, _owner_id(conn))
    now = datetime.now(UTC)
    sessions = [(lch, c) for lch, c in rows if lch.kind != "aux_window"]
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
                    # Claude Code exposes no signal for a session's inbound-message policy
                    # (research E25), so it is reported as unknown, never guessed (FR-031).
                    "message_policy": "unknown",
                    "windows": [
                        {"name": a.tmux_window, "state": st, "exit_code": code}
                        for a, _ac in rows
                        if a.kind == "aux_window" and a.tmux_session == lch.tmux_session
                        for st, code in [aux_state(conn, a)]
                    ],
                    **({"argv": lch.argv, "settings": lch.settings_path} if show_config else {}),
                }
                for lch, c in sessions
                if lch.kind == "member_session"
            ],
            "lead": (
                {"state": "running", "lane": lead_row[1].lane.value}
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
            for p in excluded_paths(lch.settings_path):
                say("cli:status.excluded", path=p)
            member = ws.member(lch.member) if lch.member else None
            for p in member.inherit if member else ():
                say("cli:status.included", path=p)
    if lead_row is None:
        say("cli:status.no_lead")
    conn.close()


def attach(name: str, workspace: str | None) -> None:
    locs = locations()
    ws = load_workspace(locs, workspace)
    if name != "lead" and ws.member(name) is None:
        fail(Exit.USAGE, "cli:errors.unknown_member", name=name)
    session = tmux.session_name(ws.name, name)
    found = tmux.find(session)
    if found is None or not found.owned:
        fail(Exit.PRECONDITION, "cli:attach.not_running", name=name)
    argv = tmux.attach_argv(session)
    os.execv(argv[0], argv)  # noqa: S606 — replace this process with tmux attach


def down(workspace: str | None, keep_service: bool) -> None:
    locs = locations()
    ws = load_workspace(locs, workspace)
    locs = ready(locs, ws)
    service_stopped = False
    try:
        with lock.hold(locs, ws.name, release=True):
            try:
                killed = tmux.kill_owned(ws.name)
            except tmux.TmuxError:
                fail(Exit.PARTIAL, "cli:down.tmux_failed")
            conn = db.connect(locs.database)
            for launch in repo.active_launches(conn, ws.name):
                repo.end_launch(conn, launch.id)
            conn.close()
            if not keep_service:
                service_stopped = runner.stop(locs)
    except lock.WorkspaceLockedError as exc:
        fail(Exit.CONFLICT, "cli:up.locked", name=exc.holder)
    for name in killed:
        say("cli:down.stopped", name=name)
    if service_stopped:
        say("cli:down.service_stopped")
    elif not keep_service and runner.running_pid(locs) is not None:
        warn("cli:down.service_still_running")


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
            outcome = lead_mod.start(locs, conn, ws)
            conn.close()
            say(f"cli:up.lead.{outcome}")
            started = True
            if outcome != "clash" and runner.running_pid(locs) is None:  # under the lock
                started = _start_service(locs, ws.name)
    except lock.WorkspaceLockedError as exc:
        fail(Exit.CONFLICT, "cli:up.locked", name=exc.holder)
    if outcome == "clash" or not started:
        raise typer.Exit(int(Exit.CONFLICT))


def lead_stop(workspace: str | None) -> None:
    locs = locations()
    ws = load_workspace(locs, workspace)
    locs = ready(locs, ws)
    try:
        with lock.hold(locs, ws.name):
            conn = db.connect(locs.database)
            stopped = lead_mod.stop(conn, ws)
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
