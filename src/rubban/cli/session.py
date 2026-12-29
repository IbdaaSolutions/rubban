"""`rub up`, `status`, `attach`, `down`, `serve` (FR-010 to FR-018, contracts/cli.md)."""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from typing import cast

import typer
from rich.console import RenderableType
from rich.text import Text

from rubban import paths, versioncheck
from rubban.cli import out as fmt
from rubban.cli.common import (
    Exit,
    fail,
    load_workspace,
    locations,
    ready,
    ready_all,
    refuse_while_resetting,
    resolve_workspace_name,
    say,
    warn,
    workspace_file,
)
from rubban.cli.conversation import short_ids
from rubban.cli.init import opened_before
from rubban.cli.project import owner_id, show_projects
from rubban.config import models as cfg
from rubban.discovery import inheritance as inh
from rubban.launch import argv as argv_mod
from rubban.launch import conversation as conv
from rubban.launch import lead as lead_mod
from rubban.launch import lock, tmux
from rubban.launch import project as project_mod
from rubban.launch import settings as settings_mod
from rubban.messages import MissingMessageError, msg
from rubban.service import runner
from rubban.service.reconcile import Reconciler
from rubban.service.state import Card, Lane, derive
from rubban.store import db, repo, tickets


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
    unless named with ``--only`` or all of them with ``--all-members``. 012 FR-001: with no
    project named, the board alone; a project is never picked, even the only one."""
    refuse_while_resetting(locations())
    if not workspace:
        if no_lead or only or resume_last or all_members:  # they start a project: name it
            fail(Exit.USAGE, "cli:up.needs_workspace")
        board_only(detach=True)
        return
    locs = locations()
    ws = load_workspace(locs, workspace)
    if ws.archived_at is not None:  # 012 FR-021: an archived project never starts
        fail(Exit.PRECONDITION, "cli:conv.refused.project_archived")
    locs = ready(locs, ws)
    _check_tools()
    unknown = [n for n in (only or []) if ws.member(n) is None]
    if unknown:
        fail(Exit.USAGE, "cli:errors.unknown_member", name=", ".join(unknown))
    # A project with no lead has nothing to call its members: they start, as before 011.
    # An archived agent starts only when named, and is then refused (FR-015).
    every = all_members or not ws.lead.enabled
    members = [m for m in ws.members
               if (only and m.name in only) or (every and m.archived_at is None)]  # fmt: skip
    if not members:
        say("cli:up.members_on_demand")
    worst = Exit.OK
    board_up = False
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
                    shorts = short_ids(
                        repo.conversation_ids(
                            conn, cfg.list_workspaces(locs, include_archived=True)
                        )
                    )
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
                board_up = runner.running_pid(locs) is not None
                if board_up:
                    say("cli:up.service_running")
                elif _start_service(locs, ws.name):
                    board_up = True
                else:
                    worst = Exit.CONFLICT if worst is Exit.OK else worst
    except lock.WorkspaceLockedError as exc:
        fail(Exit.CONFLICT, "cli:up.locked", name=exc.holder)
    if board_up:  # 012 FR-007 (review W4): the owner's setup link, as `rub up` alone prints it
        _say_owner_setup(locs, runner.service_url(locs))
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
    workspace: str | None,
    show_config: bool,
    as_json: bool,
    all_projects: bool = False,
    show_ended: bool = False,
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
            )
            | (_lead_folder_json(ws) if show_config else {}),
        }
        typer.echo(json.dumps(out, ensure_ascii=False, indent=2))
        conn.close()
        return
    hidden = [] if show_ended else [r for r in sessions if ended(r[1])]
    shown = [r for r in sessions if r not in hidden]
    body = _status_view(conn, ws, rows, shown, now)
    if hidden:  # never hidden silently: counted, and `--ended` lists them
        body.append(fmt.dim(msg("cli:out.ended_hidden", count=len(hidden))))
    if not body:
        body.append(fmt.dim(msg("cli:out.no_sessions")))
    title = msg("cli:out.status_title", name=ws.name, service=msg(f"cli:status.service_{service}"))
    fmt.show_panel(title, *body)
    for lch, _c in _ordered(shown) if show_config else ():
        fmt.show(fmt.heading(lch.name, "  ", fmt.dim(lch.session_name or "")))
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
    # An exited lead's launch stays recorded (Offline) until its conversation starts again or
    # the project stops: it is listed, but it is no running lead.
    if not any(lch.kind == "lead_session" and c.lane is not Lane.OFFLINE for lch, c in sessions):
        say("cli:status.no_lead")
    if show_config:  # 012 FR-035, FR-036a: where the lead runs and what it loads there
        if ws.lead.folder is None:
            say("cli:status.lead_folder_rubban")
        else:
            say("cli:status.lead_folder_chosen", path=ws.lead.folder)
            for p in ws.lead.inherit:
                say("cli:status.included", path=p)
            for p in inh.excludes_for(inh.scan(ws.lead.folder), set(ws.lead.inherit)):
                say("cli:status.excluded", path=p)
    conn.close()


def _ordered(sessions: list[tuple[repo.Launch, Card]]) -> list[tuple[repo.Launch, Card]]:
    """The lead before members, then by name and start."""
    return sorted(sessions, key=lambda r: (r[0].kind != "lead_session", r[0].name,
                                           r[0].started_at))  # fmt: skip


def ended(card: Card) -> bool:
    """A session tmux saw exit. Its launch stays recorded (Offline) until its conversation starts
    again or the project stops. Anything else, unknown and stale included, may still be running
    and is always listed (Principle V)."""
    return card.lane is Lane.OFFLINE and card.reason == "pane_not_running"


def _session_rows(
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    rows: list[tuple[repo.Launch, Card]],
    lch: repo.Launch,
    c: Card,
    now: datetime,
) -> list[tuple[Text, Text, Text]]:
    """One session's row: its agent, its state with the reason folded in, and its age with the
    source it came from (Principle V); its start-command windows beneath it."""
    members = [m.name for m in ws.members]
    state = fmt.styled(msg(f"cli:lanes.{c.lane.value}"), fmt.LANE_TONES[c.lane.value])
    if c.reason:
        state.append(f" · {_reason(c.reason)}", style="dim")
    age = c.age_seconds(now)
    when = fmt.ago(age) if age is not None else msg("cli:status.age_unknown")
    since = fmt.dim(f"{when} · {c.source}" if c.source else when)
    out = [(fmt.agent(lch.member or "", members, lch.name), state, since)]
    for a, _ac in rows:
        if a.kind == "aux_window" and a.tmux_session == lch.tmux_session:
            st, code = aux_state(conn, a)
            tone = {"running": "active", "exited": "off"}.get(st, "unknown")
            words = msg(f"cli:out.window_state.{st}", code="?" if code is None else code)
            out.append((fmt.dim("  " + msg("cli:out.window", name=a.tmux_window)),
                        fmt.styled(words, tone), Text("")))  # fmt: skip
    return out


def _status_view(
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    rows: list[tuple[repo.Launch, Card]],
    sessions: list[tuple[repo.Launch, Card]],
    now: datetime,
) -> list[RenderableType]:
    """`rub status` for a person: a box titled with the project, one group per conversation
    (its reference and title), its agents beneath. Exited sessions are one line unless asked."""
    groups: dict[str | None, list[tuple[Text, Text, Text]]] = {}
    for lch, c in _ordered(sessions):
        key = repo.launch_ticket(conn, lch.id)
        groups.setdefault(key, []).extend(_session_rows(conn, ws, rows, lch, c, now))
    found = {k: repo.get_ticket(conn, k) for k in groups if k is not None}
    order = sorted(groups, key=lambda k: (k is None or found[k] is None,
                                          -(t.number if k and (t := found[k]) else 0)))  # fmt: skip
    widths = [max((len(r[i]) for g in groups.values() for r in g), default=0) for i in range(3)]
    # Groups line up when the rows fit the terminal; on a narrow one (a phone's console) only the
    # agent column is held, so the state wraps instead of being squeezed out (Principle V).
    # Overhead: two column gaps (4), the indent (2), the panel's border and padding (4).
    if sum(widths) + 10 > fmt.console().width:
        widths = [widths[0], 12, 0]
    body: list[RenderableType] = []
    for k in order:
        t = found.get(k) if k else None
        if t is None:
            head = fmt.dim(msg("cli:out.no_conversation"))
        else:
            head = fmt.heading(tickets.format_ref(ws.ticket_prefix, t.number), " · ",
                               t.title or msg("cli:conv.untitled"))  # fmt: skip
        table = fmt.table("agent", "state", "since", wrap=("state", "since"), header=False)
        for col, w in zip(table.columns, widths, strict=True):
            col.min_width = w
        for r in groups[k]:
            table.add_row(*r)
        body += [head, fmt.indent(table)]
    return body


def _lead_folder_json(ws: cfg.Workspace) -> dict[str, object]:
    """``--show-config``'s lead folder (012): Rubban's own or the chosen one, and the inherited
    files it keeps and excludes there."""
    chosen = ws.lead.folder
    excluded = [] if chosen is None else [
        str(p) for p in inh.excludes_for(inh.scan(chosen), set(ws.lead.inherit))]  # fmt: skip
    return {"folder": str(chosen) if chosen else None,
            "folder_kind": "chosen" if chosen else "rubban",
            "inherit": [str(p) for p in ws.lead.inherit], "excluded": excluded}  # fmt: skip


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
        shorts = short_ids(
            repo.conversation_ids(conn, cfg.list_workspaces(locs, include_archived=True))
        )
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


def down(
    workspace: str | None,
    keep_service: bool,
    all_projects: bool = False,
    board: bool = False,
) -> None:
    """012 FR-003: the board stops only when asked. ``-w``: that project, never the board;
    ``--all``: every project, then the board (kept with ``--keep-service``); ``--board``: the
    board alone, agents keep running (Principle VI); nothing named: say what runs, stop
    nothing."""
    if all_projects and workspace:
        fail(Exit.USAGE, "cli:down.all_or_workspace")
    if board and (all_projects or workspace or keep_service):
        fail(Exit.USAGE, "cli:down.board_alone")
    if keep_service and not all_projects:  # `-w` keeps the board anyway; alone, nothing stops
        fail(Exit.USAGE, "cli:down.keep_service_needs_all")
    if board:
        _down_board()
    elif all_projects:
        _down_all(keep_service)
    elif workspace:
        _down_project(workspace)
    else:
        _down_list()


def _say_stopped(killed: list[str], copies: list[dict[str, object]]) -> None:
    for name in killed:
        say("cli:down.stopped", name=name)
    for c in copies:  # FR-072: a stopped copy conversation's copy stays, the user's (E4)
        say("cli:conv.copy_is_yours", path=c["copy_path"])


def _down_list() -> None:
    """No project named and no flag: what is running, and how to stop it. Stops nothing, and
    creates nothing either: it only reads (Rubban's folders are checked, never made)."""
    locs, _names = ready_all(locations(), skip_unreadable=True, create=False)
    running = lock.running(locs)
    if running:
        say("cli:down.running", names=msg("cli:manage.list_separator").join(running))
    else:
        say("cli:down.nothing_running")
    if runner.running_pid(locs) is None:
        say("cli:down.board_not_running")
    else:
        say("cli:down.board_running", url=runner.service_url(locs) or "-")
    say("cli:down.nothing_stopped")


def _down_project(workspace: str) -> None:
    """One project; the board keeps running, also when it was the last one (FR-003)."""
    locs = locations()
    name = resolve_workspace_name(locs, workspace)
    if not _readable(locs, name) and name in lock.running(locs):
        # Started, then its definition was removed or broke: stop it by name.
        warn("cli:down.definition_missing", name=name)
        locs, _names = ready_all(locs, skip_unreadable=True)
    else:
        locs = ready(locs, load_workspace(locs, workspace))
    try:
        stopped = _stop_one(locs, name)
    except lock.WorkspaceLockedError as exc:
        fail(Exit.CONFLICT, "cli:up.locked", name=exc.holder)
    except _StopFailedError:
        fail(Exit.PARTIAL, "cli:down.tmux_failed")
    _say_stopped(stopped.killed, stopped.copies)
    if runner.running_pid(locs) is not None:
        say("cli:down.board_kept")


def _down_all(keep_service: bool) -> None:
    """Every running project, then the board unless ``--keep-service``. The board stops only
    once no project is left running, decided under the service lock."""
    locs, _names = ready_all(locations(), skip_unreadable=True)
    worst = Exit.OK
    killed: list[str] = []
    copies: list[dict[str, object]] = []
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
    service_stopped = False
    left: list[str] = []  # projects still running when the board would stop, read under its lock
    if not keep_service:
        with lock.service(locs):
            left = lock.running(locs)
            if not left:
                service_stopped = runner.stop(locs)
    _say_stopped(killed, copies)
    if service_stopped:
        say("cli:down.service_stopped")
    elif not keep_service and runner.running_pid(locs) is not None:
        # The board was not asked to stop while a project still runs: no timeout to report. The
        # projects are named, since one may have been started meanwhile rather than failed to stop.
        if left:
            warn("cli:down.board_kept_for_projects",
                 names=msg("cli:manage.list_separator").join(left))  # fmt: skip
        else:
            warn("cli:down.service_still_running")
    if worst is not Exit.OK:
        raise typer.Exit(int(worst))


def _down_board() -> None:
    """The board alone. Agents keep running and keep their records (Principle VI): their hooks
    wait in the spool until the board starts again. Where Rubban's state folder does not exist
    no service ever ran (its pidfile and lock live there): nothing is created to say so. The
    folders are checked, never made; only the service lock is, inside the existing state."""
    locs, _names = ready_all(locations(), skip_unreadable=True, create=False)
    if not locs.state.is_dir():
        say("cli:down.board_not_running")
        return
    with lock.service(locs):
        was_running = runner.running_pid(locs) is not None
        stopped = runner.stop(locs)  # also one still starting (it waits for it)
    if not stopped and not was_running:
        say("cli:down.board_not_running")
        return
    if not stopped:
        fail(Exit.PARTIAL, "cli:down.service_still_running")
    say("cli:down.service_stopped")
    if lock.running(locs):
        say("cli:down.agents_kept")


def serve(workspace: str | None, detach: bool) -> None:
    refuse_while_resetting(locations())
    if not workspace:  # 012 FR-003: the board alone, in the foreground or not
        board_only(detach=detach)
        return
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
    _serve_foreground(locs, ws.name, lambda: None)


def board_only(detach: bool) -> None:
    """``rub up`` / ``rub serve`` with no project (012 FR-001, research R4): Rubban's folders,
    then the service if it is not running, then the board's address. No tool check (the board's
    readiness check reports a missing claude or tmux) and no project, lead or agent started."""
    locs, _names = ready_all(locations(), skip_unreadable=True)
    if not detach:  # `rub serve`: this process is the service (its own lock keeps it single)
        if runner.running_pid(locs) is not None:
            say("cli:serve.already_running")  # I4: its address, nothing about projects
            _say_board_at(locs)
            return
        # The address only once the board really listens (W3), from what it bound (W4).
        _serve_foreground(locs, None, lambda: _say_started_board(locs))
        return
    with lock.service(locs):  # no race with a `rub down --all` or `--board`
        if runner.running_pid(locs) is not None:
            say("cli:up.service_running")
        elif not _start_service(locs, None):
            raise typer.Exit(int(Exit.CONFLICT))
    _say_started_board(locs)


def _serve_foreground(
    locs: paths.Locations, workspace: str | None, on_listening: Callable[[], None]
) -> None:
    """``rub serve`` in this process. A service already holding the lock (one starting), a board
    that cannot listen, or unreadable service settings: a catalogue line and exit 4 / 3, never a
    traceback, and no address for a board that does not listen."""
    try:
        runner.run_foreground(locs, workspace, on_listening)
    except runner.AlreadyRunningError:
        fail(Exit.CONFLICT, "cli:serve.already_running")
    except cfg.ConfigError as exc:
        fail(Exit.PRECONDITION, "cli:errors.config_invalid", code=exc.code, detail=exc.detail)
    except OSError:
        port = cfg.load_service(locs.service_config).listen.port
        fail(Exit.CONFLICT, "cli:serve.cannot_listen", port=port, config=str(locs.service_config))


def _say_board_at(locs: paths.Locations) -> str | None:
    url = runner.service_url(locs)
    if url:
        say("cli:up.board_at", url=url)
    return url


def _say_started_board(locs: paths.Locations) -> None:
    """After the board alone started (or was found running): its address, how to create the
    owner while there is none, and that no project started. The owner is created from a new
    setup link (012 FR-007, research R5), which replaces any earlier one and is printed here
    only, to this terminal (never to a log), or with `rub user add`. With no address to name,
    only `rub user add`."""
    _say_owner_setup(locs, _say_board_at(locs))
    say("cli:up.no_project_started")


def _say_owner_setup(locs: paths.Locations, url: str | None) -> None:
    """While there is no owner: a new setup link to the board at ``url`` (012 FR-007, research
    R5), replacing any earlier one, printed to this terminal only (never to a log); with no
    address to name, only `rub user add`. Nothing once an owner exists."""
    from rubban.service import setup

    conn = db.connect(locs.database)
    try:
        no_owner = not setup.owner_exists(conn)
        secret = setup.issue(conn) if no_owner and url else None
    finally:
        conn.close()
    if secret is not None and url is not None:  # the text says 15 minutes: setup.TTL
        say("cli:up.setup_link", link=setup.link(url, secret))
    elif no_owner:
        say("cli:up.no_account")


def _start_service(locs: paths.Locations, workspace: str | None) -> bool:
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
    members before anything is created (Constitution II; akhiq T090 cycle 4 B2). A definition
    that cannot be read is refused: its roots are unknown."""
    locs, _names = ready_all(paths.resolve())
    return db.connect(locs.database)


def _ask_password() -> str:
    from rubban.service import auth

    while True:
        pw = typer.prompt(msg("cli:user.password"), hide_input=True, confirmation_prompt=True)
        if len(pw) >= auth.MIN_PASSWORD:
            return pw
        warn("cli:user.password_too_short", min=auth.MIN_PASSWORD)


def user_add(username: str) -> None:
    """Add a board user; the first one is the owner. The check that no owner exists and the
    insert share one write transaction with the setup link's, so exactly one owner wins a race
    (012 research R5); the slow hash comes first, outside it."""
    from rubban.service import auth

    conn = _users_db()
    hashed = auth.hash_password(_ask_password())
    try:
        with repo.transaction(conn):
            u = auth.create_user_hashed(conn, username, hashed)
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
