"""``rub conv list|new|resume|branch|stop|attach`` (002 FR-010 to FR-017, contracts/cli.md).

Every start, resume, branch and stop goes through the shared launch module (research R5) with
``origin="cli"``, so the CLI and the board refuse alike. A conversation is named by its full id
or by a unique prefix of at least ``MIN_PREFIX`` characters; ``list`` prints the shortest prefix
that is unique among every project's conversations.
"""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import NoReturn

import typer

from rubban import paths
from rubban.cli import out as fmt
from rubban.cli.common import (
    JSON_OPTION,
    WORKSPACE_OPTION,
    Exit,
    fail,
    load_workspace,
    locations,
    ready_all,
    say,
    warn,
)
from rubban.cli.project import owner_id
from rubban.config import models as cfg
from rubban.launch import argv as argv_mod
from rubban.launch import conversation as conv
from rubban.launch import lock, resumable, tmux
from rubban.messages import msg
from rubban.service import plans, runner
from rubban.service.composer import text_problem
from rubban.store import db, repo, tickets
from rubban.store import search as search_mod

HELP = {"help_option_names": ["-h", "--help"]}
MIN_PREFIX = 8
STATES = ("running", "stopped", "archived")
NOT_RESUMABLE = ("never_bound", "expired", "version", "failed")

conv_app = typer.Typer(context_settings=HELP, no_args_is_help=True, help=msg("cli:help.conv"))

# Launch refusals (LaunchRefusedError.code) as exit codes; the message is cli:conv.refused.<code>.
REFUSALS: dict[str, Exit] = {
    "folder_held": Exit.CONFLICT,
    "launch_busy": Exit.CONFLICT,
    "name_clash": Exit.CONFLICT,
    "running": Exit.CONFLICT,
    "unsupported": Exit.UNSUPPORTED,
    "not_resumable": Exit.PRECONDITION,
    "missing_path": Exit.PRECONDITION,
    "claude_missing": Exit.PRECONDITION,
    "archived": Exit.PRECONDITION,
    "board_start_disabled": Exit.PRECONDITION,
    "unknown_member": Exit.USAGE,
    "not_found": Exit.USAGE,
    "tmux_failed": Exit.FAILURE,
    "unknown_preset": Exit.USAGE,
    "brief_invalid": Exit.PRECONDITION,
    "worktrees_not_enabled": Exit.USAGE,
    "bad_worktree": Exit.USAGE,
    # 011: tickets
    "busy_elsewhere": Exit.CONFLICT,
    "already_in_ticket": Exit.CONFLICT,
    "ticket_closed": Exit.PRECONDITION,
    "prefix_taken": Exit.CONFLICT,
    # 012: the launch guard (FR-015, FR-021, research R11)
    "agent_archived": Exit.PRECONDITION,
    "agent_removed": Exit.PRECONDITION,
    "project_archived": Exit.PRECONDITION,
    "lead_folder_missing": Exit.PRECONDITION,  # a chosen lead folder gone (012 FR-039)
    "resetting": Exit.PRECONDITION,
}


# --- opening and naming -------------------------------------------------------------------------


def _open() -> tuple[paths.Locations, sqlite3.Connection, list[str]]:
    """The state database, after the state folder has been checked against every project's
    root and members (conversations are addressed across projects; Constitution II)."""
    locs, names = ready_all(locations(), include_archived=True)  # their records stay readable
    if not names:
        fail(Exit.PRECONDITION, "cli:errors.no_workspaces")
    return locs, db.connect(locs.database), names


def short_ids(ids: list[str]) -> dict[str, str]:
    """Each id's shortest prefix (at least ``MIN_PREFIX``) that no other id shares. Ids are
    time-ordered UUIDs, so ones made in the same minute share their first characters."""
    ordered = sorted(ids)

    def common(a: str, b: str) -> int:
        n = 0
        while n < min(len(a), len(b)) and a[n] == b[n]:
            n += 1
        return n

    out: dict[str, str] = {}
    for i, cid in enumerate(ordered):
        need = MIN_PREFIX
        if i > 0:
            need = max(need, common(cid, ordered[i - 1]) + 1)
        if i + 1 < len(ordered):
            need = max(need, common(cid, ordered[i + 1]) + 1)
        out[cid] = cid[:need]
    return out


def resolve(ref: str, ids: list[str]) -> str:
    """A full id, or a unique prefix of at least ``MIN_PREFIX`` characters."""
    ref = ref.strip().lower()
    if ref in ids:
        return ref
    if len(ref) < MIN_PREFIX:
        fail(Exit.USAGE, "cli:conv.id_too_short", id=ref, min=MIN_PREFIX)
    matches = [i for i in ids if i.startswith(ref)]
    if not matches:
        fail(Exit.USAGE, "cli:conv.not_found", id=ref)
    if len(matches) > 1:
        fail(Exit.USAGE, "cli:conv.ambiguous", id=ref, matches=len(matches))
    return matches[0]


def _find(
    conn: sqlite3.Connection, ref: str, scope: list[str]
) -> tuple[repo.Conversation, dict[str, str]]:
    ids = repo.conversation_ids(conn, scope)
    by_ref = _by_thread_ref(conn, ref, scope)  # 011: RB-1083 or RB-1083-backend-2 too
    c = by_ref or repo.get_conversation(conn, resolve(ref, ids))
    if c is None:  # removed between the two reads
        fail(Exit.USAGE, "cli:conv.not_found", id=ref)
    return c, short_ids(ids)


def _by_thread_ref(
    conn: sqlite3.Connection, ref: str, scope: list[str]
) -> repo.Conversation | None:
    """The conversation a thread reference names (a ticket's reference is its first thread),
    in a project of ``scope`` that has numbered tickets under that prefix."""
    q = tickets.parse_ref(ref)
    owner = repo.prefix_owner(conn, q.prefix) if q is not None and q.prefix else None
    if q is None or owner is None or owner not in scope:
        return None
    t = repo.ticket_by_number(conn, owner, q.number)
    return repo.thread_by_ref(conn, t.id, q.thread or "") if t is not None else None


def _scope(locs: paths.Locations, workspace: str | None, names: list[str]) -> list[str]:
    return [load_workspace(locs, workspace).name] if workspace else names


def _who(member: str | None) -> str:
    return member if member is not None else msg("cli:conv.lead")


# --- launching ----------------------------------------------------------------------------------


def _refusal(
    code: str, raw: Mapping[str, object], shorts: dict[str, str]
) -> tuple[Exit, str, dict[str, object]]:
    """A launch refusal as (exit code, message key, message parameters)."""
    params = dict(raw)
    if code not in REFUSALS:
        return Exit.FAILURE, "cli:conv.refused.other", {"code": code}
    if code == "folder_held":
        holder = params.get("conversation")
        if not isinstance(holder, str):
            folder = params.get("folder") or ""
            return Exit.CONFLICT, "cli:conv.refused.folder_held_unknown", {"folder": folder}
        params["conversation"] = shorts.get(holder, holder)
    if code in ("busy_elsewhere", "already_in_ticket"):
        holder = params.get("conversation")
        if isinstance(holder, str):
            params["conversation"] = shorts.get(holder, holder)
    if code == "not_resumable":
        reason = params.get("reason")
        key = reason if isinstance(reason, str) and reason in NOT_RESUMABLE else "other"
        return REFUSALS[code], f"cli:conv.refused.not_resumable.{key}", {}
    for name in ("member", "session", "capability", "folder", "preset"):
        params.setdefault(name, "")
    return REFUSALS[code], f"cli:conv.refused.{code}", params


def _refused(exc: conv.LaunchRefusedError, shorts: dict[str, str]) -> NoReturn:
    code, key, params = _refusal(exc.code, exc.params, shorts)
    fail(code, key, **params)


def _launch(
    locs: paths.Locations,
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    run: Callable[[], conv.Started],
) -> tuple[conv.Started, dict[str, str]]:
    """Run one launch under the project's lock, then make sure the service that receives its
    hooks is running (as ``rub lead start`` does)."""
    try:
        with lock.hold(locs, ws.name, mark=False):  # the launch marks it once it starts
            try:
                started = run()
            except conv.LaunchRefusedError as exc:
                _refused(exc, short_ids(repo.conversation_ids(conn, [ws.name])))
            with lock.service(locs):
                if runner.running_pid(locs) is None:
                    if runner.start_detached(locs, ws.name) is None:
                        warn("cli:up.service_failed", log=str(locs.state / "service.log"))
                    else:
                        say("cli:up.service_started")
    except lock.WorkspaceLockedError as exc:
        fail(Exit.CONFLICT, "cli:up.locked", name=exc.holder)
    return started, short_ids(repo.conversation_ids(conn, [ws.name]))


def launch_or_refuse(
    locs: paths.Locations,
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    run: Callable[[], conv.Started],
) -> conv.Started:
    """``rub ticket`` starts as ``rub conv`` does: under the project's lock, refusals as exit
    codes with their messages, then the service."""
    return _launch(locs, conn, ws, run)[0]


# --- list ---------------------------------------------------------------------------------------


def _age(at: str | None, now: datetime) -> int | None:
    if not at:
        return None
    try:
        then = datetime.fromisoformat(at)
    except ValueError:
        return None
    return max(0, int((now - then).total_seconds()))


def conversation_json(
    conn: sqlite3.Connection,
    c: repo.Conversation,
    short: str,
    claude_version: tuple[int, ...] | None,
    now: datetime,
) -> dict[str, object]:
    """contracts/cli.md "JSON shapes": codes and timestamps only, never catalogue text."""
    r = resumable.check(c, claude_version)
    live = conv.live_launch(conn, c.id)
    mode = live.permission_mode if live is not None else None
    last = repo.last_lifecycle(conn, c.id)
    current_brief = repo.current_brief_revision(conn, c.workspace)
    started_brief = c.brief_revision_started
    return {
        "id": c.id, "short_id": short, "project": c.workspace, "member": c.member,
        "title": c.title, "state": c.state, "running": repo.is_live(conn, c.id),
        "start_mode": c.start_mode, "origin": c.origin, "origin_id": c.origin_id,
        "folder": c.folder, "worktree": c.worktree,
        "resumable": {"value": r.value, "reason": r.reason},
        # Reported by Claude Code's hooks for the live launch only; null when not seen.
        "permission_mode": {
            "value": mode, "source": "hook" if mode is not None else None,
            "age_seconds": _age(live.permission_mode_at, now) if mode and live else None,
        },
        "brief_revision_started": started_brief,
        "brief_outdated": (
            started_brief is not None and current_brief is not None
            and current_brief != started_brief
        ),
        # Where the state came from and when (Constitution V); null when unknown.
        "state_source": last[0] if last else None, "state_at": last[1] if last else None,
        "created_at": c.created_at, "last_activity_at": c.last_activity_at,
    }  # fmt: skip


# "no live session": stored as running with nothing behind it, so not known to be running.
CONV_TONES = {"running": "active", "stopped": "off", "archived": "off", "not_live": "unknown"}


def _state_key(conn: sqlite3.Connection, c: repo.Conversation) -> str:
    """A stored "running" with no live launch behind it is shown as such, never as running."""
    if c.state == "running" and not repo.is_live(conn, c.id):
        return "not_live"
    return c.state if c.state in STATES else "unknown"


def _resumable_label(r: resumable.Resumable) -> str:
    if r.value == "no":
        reason = r.reason if r.reason in NOT_RESUMABLE else "other"
        return msg(f"cli:conv.resumable.no.{reason}")
    return msg(f"cli:conv.resumable.{r.value if r.value == 'available' else 'unknown'}")


def _since(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        at = datetime.fromisoformat(value)
    except ValueError:
        fail(Exit.USAGE, "cli:conv.bad_date", value=value)
    return at if at.tzinfo is not None else at.replace(tzinfo=UTC)


def _after(c: repo.Conversation, since: datetime | None) -> bool:
    if since is None:
        return True
    try:
        return datetime.fromisoformat(c.last_activity_at) >= since
    except ValueError:
        return True  # an unreadable time is shown, never silently dropped


@conv_app.command("list", help=msg("cli:help.conv_list"))
def conv_list(
    workspace: str | None = WORKSPACE_OPTION,
    member: str | None = typer.Option(None, "--member", help=msg("cli:help.option_conv_member")),
    lead: bool = typer.Option(False, "--lead", help=msg("cli:help.option_conv_lead")),
    state: str | None = typer.Option(None, "--state", help=msg("cli:help.option_conv_state")),
    since: str | None = typer.Option(None, "--since", help=msg("cli:help.option_since")),
    as_json: bool = JSON_OPTION,
) -> None:
    if member is not None and lead:
        fail(Exit.USAGE, "cli:conv.member_or_lead")
    if state is not None and state not in STATES:
        fail(Exit.USAGE, "cli:conv.bad_state", state=state, states="|".join(STATES))
    after = _since(since)
    locs, conn, names = _open()
    ws = load_workspace(locs, workspace)
    items: list[repo.Conversation] = []
    cursor: str | None = None
    while True:
        page = repo.list_conversations(
            conn, workspaces=[ws.name], member=member, lead_only=lead,
            states=[state] if state else None, include_archived=state == "archived",
            cursor=cursor,
        )  # fmt: skip
        items += page.items
        if page.next_cursor is None:
            break
        cursor = page.next_cursor
    items = sorted(
        (c for c in items if _after(c, after)),
        key=lambda c: (c.last_activity_at, c.id),
        reverse=True,
    )
    shorts = short_ids(repo.conversation_ids(conn, names))
    version = conv.claude_version()
    now = datetime.now(UTC)
    if as_json:
        out = {
            "project": ws.name,
            "conversations": [
                conversation_json(conn, c, shorts.get(c.id, c.id), version, now) for c in items
            ],
        }
        typer.echo(json.dumps(out, ensure_ascii=False, indent=2))
        conn.close()
        return
    if not items:
        say("cli:conv.none", name=ws.name)
    table = fmt.table("id", "state", "agent", "mode", "resumable", "last_activity", "title",
                      wrap=("resumable", "title"))  # fmt: skip
    for c in items:
        key = _state_key(conn, c)
        table.add_row(
            fmt.styled(shorts.get(c.id, c.id), "bold"),
            fmt.styled(msg(f"cli:conv.state.{key}"), CONV_TONES.get(key, "unknown")),
            _who(c.member),
            fmt.dim(msg(f"cli:conv.mode.{'plan' if c.start_mode == 'plan' else 'normal'}")),
            fmt.dim(_resumable_label(resumable.check(c, version))),
            fmt.dim(fmt.ago_iso(c.last_activity_at, now)),
            fmt.styled(c.title or msg("cli:conv.untitled")),
        )
    if items:
        fmt.show(table)
    conn.close()


# --- new / resume / branch / stop / attach -----------------------------------------------------


# A one-off choice for this launch (D-27); left out, the member's or the project's setting decides.
REMOTE_CONTROL_OPTION: bool | None = typer.Option(
    None, "--remote-control/--no-remote-control", help=msg("cli:help.option_remote_control_launch")
)
# Its Remote Control session title (docs: remote-control): implies --remote-control.
REMOTE_CONTROL_NAME_OPTION: str | None = typer.Option(
    None, "--remote-control-name", metavar="NAME",
    help=msg("cli:help.option_remote_control_name"),
)  # fmt: skip


def _remote_control(on: bool | None, name: str | None) -> bool | str | None:
    """The launch's one-off choice: off, on (titled with the session's name), on with a title,
    or None to follow the settings."""
    if name is None:
        return on
    if on is False:
        fail(Exit.USAGE, "cli:conv.rc_name_without_remote_control")
    problem = argv_mod.remote_control_name_problem(name)
    if problem is not None:
        fail(Exit.USAGE, f"cli:conv.{problem}", max=argv_mod.REMOTE_CONTROL_NAME_MAX)
    return name.strip()


@conv_app.command("new", help=msg("cli:help.conv_new"))
def conv_new(
    member: str | None = typer.Argument(None, help=msg("cli:help.arg_conv_member")),
    workspace: str | None = WORKSPACE_OPTION,
    lead: bool = typer.Option(False, "--lead", help=msg("cli:help.option_conv_new_lead")),
    related: str | None = typer.Option(None, "--related", help=msg("cli:help.option_related")),
    plan: bool = typer.Option(False, "--plan", help=msg("cli:help.option_plan")),
    preset: str | None = typer.Option(None, "--preset", help=msg("cli:help.option_preset")),
    with_members: list[str] = typer.Option(
        [], "--with", metavar="MEMBER", help=msg("cli:help.option_with")
    ),
    worktree: str | None = typer.Option(
        None, "--worktree", metavar="SLUG", help=msg("cli:help.option_worktree")
    ),
    yes: bool = typer.Option(False, "--yes", help=msg("cli:help.option_worktree_yes")),
    remote_control: bool | None = REMOTE_CONTROL_OPTION,
    remote_control_name: str | None = REMOTE_CONTROL_NAME_OPTION,
) -> None:
    if sum((member is not None, lead, related is not None)) != 1:
        fail(Exit.USAGE, "cli:conv.choose_target")
    if worktree is not None and member is None:
        fail(Exit.USAGE, "cli:conv.worktree_needs_member")
    if with_members and not (lead and plan):
        fail(Exit.USAGE, "cli:conv.with_needs_lead_plan")
    if with_members and (remote_control is not None or remote_control_name is not None):
        fail(Exit.USAGE, "cli:conv.remote_control_with")
    rc = _remote_control(remote_control, remote_control_name)
    if with_members:  # repeated (--with api --with web) or comma-separated (--with api,web)
        _new_lead_plan(workspace, [m for item in with_members for m in item.split(",") if m])
        return
    locs, conn, names = _open()
    related_id: str | None = None
    if related is not None:
        origin, _shorts = _find(conn, related, _scope(locs, workspace, names))
        ws = load_workspace(locs, origin.workspace)
        target, related_id = origin.member, origin.id
    else:
        ws = load_workspace(locs, workspace)
        target = None if lead else member
    if worktree is not None and target is not None:
        _confirm_copy(ws, target, worktree, yes)
    started, shorts = _launch(
        locs, conn, ws,
        lambda: conv.start(
            locs, conn, ws, member=target, mode="plan" if plan else "normal", origin="cli",
            related_to=related_id, preset=preset, worktree=worktree, remote_control=rc,
        ),
    )  # fmt: skip
    short = shorts.get(started.conversation_id, started.conversation_id)
    say("cli:conv.started", id=short, who=_who(target))
    say("cli:conv.attach_hint", id=short)
    conn.close()


def _confirm_copy(ws: cfg.Workspace, member: str, slug: str, yes: bool) -> None:
    """FR-071: before the first conversation in a copy, say where Claude Code will create it
    (inside the member's folder) and ask, unless ``--yes``."""
    m = ws.member(member)
    if m is None:
        fail(Exit.USAGE, "cli:errors.unknown_member", name=member)
    if not m.worktrees:
        fail(Exit.USAGE, "cli:conv.refused.worktrees_not_enabled", member=member)
    copy = conv.copy_folder(m.path, slug)
    if copy.exists():
        return
    say("cli:conv.worktree_where", path=str(copy), member=member)
    if not yes and not typer.confirm(msg("cli:conv.worktree_confirm"), default=False):
        fail(Exit.USAGE, "cli:conv.worktree_cancelled")


def _copy_is_yours(c: repo.Conversation) -> None:
    """FR-072: a copy conversation's copy stays; it is the user's to keep or remove."""
    if c.worktree and c.folder:
        say("cli:conv.copy_is_yours", path=str(conv.copy_folder(Path(c.folder), c.worktree)))


def _new_lead_plan(workspace: str | None, members: list[str]) -> None:
    """``--lead --plan --with M…`` (FR-041): the lead's plan conversation, then one linked plan
    conversation per member, each reported on its own line. Exits non-zero if any failed."""
    locs, conn, _names = _open()
    ws = load_workspace(locs, workspace)
    outcomes: list[conv.MemberOutcome] = []

    def run() -> conv.Started:
        started, found = conv.start_lead_plan(locs, conn, ws, members, origin="cli")
        outcomes.extend(found)
        return started

    started, shorts = _launch(locs, conn, ws, run)
    short = shorts.get(started.conversation_id, started.conversation_id)
    say("cli:conv.started", id=short, who=_who(None))
    failed: Exit | None = None
    for o in outcomes:
        if o.conversation is not None:
            say("cli:conv.plan_member_started", id=shorts.get(o.conversation, o.conversation),
                who=o.member)  # fmt: skip
            continue
        code, key, params = _refusal(o.code or "", o.params, shorts)
        warn("cli:conv.plan_member_failed", who=o.member)
        warn(key, **params)
        failed = failed or code
    say("cli:conv.attach_hint", id=short)
    conn.close()
    if failed is not None:
        raise typer.Exit(int(failed))


@conv_app.command("resume", help=msg("cli:help.conv_resume"))
def conv_resume(
    ref: str = typer.Argument(..., metavar="CONV", help=msg("cli:help.arg_conv")),
    workspace: str | None = WORKSPACE_OPTION,
    yes: bool = typer.Option(False, "--yes", help=msg("cli:help.option_resume_yes")),
    remote_control: bool | None = REMOTE_CONTROL_OPTION,
    remote_control_name: str | None = REMOTE_CONTROL_NAME_OPTION,
) -> None:
    rc = _remote_control(remote_control, remote_control_name)
    locs, conn, names = _open()
    c, shorts = _find(conn, ref, _scope(locs, workspace, names))
    short = shorts.get(c.id, c.id)
    ws = load_workspace(locs, c.workspace)
    if not repo.is_live(conn, c.id):  # a running one is refused by the launch module
        r = resumable.check(c, conv.claude_version())
        if r.value == "no":
            reason = r.reason if r.reason in NOT_RESUMABLE else "other"
            fail(Exit.PRECONDITION, f"cli:conv.refused.not_resumable.{reason}")
        if r.value != "available" and not yes:
            fail(Exit.PRECONDITION, "cli:conv.resume_unknown", id=short)
    started, shorts = _launch(
        locs,
        conn,
        ws,
        lambda: conv.resume(
            locs, conn, ws, c.id, origin="cli", allow_unknown=yes, remote_control=rc
        ),
    )
    say("cli:conv.resumed", id=shorts.get(started.conversation_id, short), who=_who(c.member))
    say("cli:conv.attach_hint", id=short)
    conn.close()


@conv_app.command("branch", help=msg("cli:help.conv_branch"))
def conv_branch(
    ref: str = typer.Argument(..., metavar="CONV", help=msg("cli:help.arg_conv")),
    workspace: str | None = WORKSPACE_OPTION,
    remote_control: bool | None = REMOTE_CONTROL_OPTION,
    remote_control_name: str | None = REMOTE_CONTROL_NAME_OPTION,
) -> None:
    rc = _remote_control(remote_control, remote_control_name)
    locs, conn, names = _open()
    c, shorts = _find(conn, ref, _scope(locs, workspace, names))
    ws = load_workspace(locs, c.workspace)
    started, shorts = _launch(
        locs, conn, ws,
        lambda: conv.branch(locs, conn, ws, c.id, origin="cli", remote_control=rc),
    )  # fmt: skip
    short = shorts.get(started.conversation_id, started.conversation_id)
    say("cli:conv.branched", id=short, origin=shorts.get(c.id, c.id), who=_who(c.member))
    say("cli:conv.attach_hint", id=short)
    conn.close()


@conv_app.command("stop", help=msg("cli:help.conv_stop"))
def conv_stop(
    ref: str = typer.Argument(..., metavar="CONV", help=msg("cli:help.arg_conv")),
    workspace: str | None = WORKSPACE_OPTION,
    yes: bool = typer.Option(False, "--yes", help=msg("cli:help.option_yes")),
) -> None:
    locs, conn, names = _open()
    c, shorts = _find(conn, ref, _scope(locs, workspace, names))
    short = shorts.get(c.id, c.id)
    ws = load_workspace(locs, c.workspace)
    if conv.live_launch(conn, c.id) is None:
        say("cli:conv.not_running", id=short)
        conn.close()
        return
    if not yes and not typer.confirm(
        msg("cli:conv.stop_confirm", id=short, who=_who(c.member)), default=False
    ):
        fail(Exit.USAGE, "cli:conv.stop_cancelled")
    try:
        stopped = conv.stop(conn, ws, c.id, origin="cli", locs=locs)
    except tmux.TmuxError:
        fail(Exit.FAILURE, "cli:conv.refused.tmux_failed")
    say("cli:conv.stopped" if stopped else "cli:conv.not_running", id=short)
    _copy_is_yours(c)
    conn.close()


@conv_app.command("attach", help=msg("cli:help.conv_attach"))
def conv_attach(
    ref: str = typer.Argument(..., metavar="CONV", help=msg("cli:help.arg_conv")),
    workspace: str | None = WORKSPACE_OPTION,
) -> None:
    locs, conn, names = _open()
    c, shorts = _find(conn, ref, _scope(locs, workspace, names))
    short = shorts.get(c.id, c.id)
    launch = conv.live_launch(conn, c.id)
    conn.close()
    found = tmux.find(launch.tmux_session) if launch is not None else None
    if launch is None or found is None or not found.owned:
        fail(Exit.PRECONDITION, "cli:conv.attach_not_running", id=short)
    argv = tmux.view_argv(launch.tmux_session, launch.tmux_window)
    os.execv(argv[0], argv)  # noqa: S606 — replace this process with tmux


# --- organise and find (002 US4: FR-030, FR-033 to FR-035) --------------------------------------


@conv_app.command("rename", help=msg("cli:help.conv_rename"))
def conv_rename(
    ref: str = typer.Argument(..., metavar="CONV", help=msg("cli:help.arg_conv")),
    title: str = typer.Argument(..., metavar="TITLE", help=msg("cli:help.arg_title")),
    workspace: str | None = WORKSPACE_OPTION,
) -> None:
    # The board's rules (PATCH /conversations/{c}): no control characters, 1-200 characters.
    if text_problem(title) is not None or len(title.strip()) > repo.TITLE_MAX:
        fail(Exit.USAGE, "cli:conv.bad_title", max=repo.TITLE_MAX)
    _locs, conn, names = _open()
    c, shorts = _find(conn, ref, _scope(_locs, workspace, names))
    try:
        repo.rename_conversation(conn, c.id, title)
    except repo.ConversationError:
        fail(Exit.USAGE, "cli:conv.bad_title", max=repo.TITLE_MAX)
    repo.add_lifecycle_event(
        conn, c.id, "renamed", "cli", detail={"title_length": len(title.strip())}
    )
    say("cli:conv.renamed", id=shorts.get(c.id, c.id))
    conn.close()


def _archive(ref: str, workspace: str | None, *, archive: bool) -> None:
    locs, conn, names = _open()
    c, shorts = _find(conn, ref, _scope(locs, workspace, names))
    short = shorts.get(c.id, c.id)
    try:
        if archive:
            repo.archive_conversation(conn, c.id)
        else:
            repo.unarchive_conversation(conn, c.id)
    except repo.ConversationError as exc:
        if exc.code == "conversation_running":
            fail(Exit.CONFLICT, "cli:conv.archive_running", id=short)
        raise
    repo.add_lifecycle_event(conn, c.id, "archived" if archive else "unarchived", "cli")
    say("cli:conv.archived" if archive else "cli:conv.unarchived", id=short)
    if archive:
        _copy_is_yours(c)
    conn.close()


@conv_app.command("archive", help=msg("cli:help.conv_archive"))
def conv_archive(
    ref: str = typer.Argument(..., metavar="CONV", help=msg("cli:help.arg_conv")),
    workspace: str | None = WORKSPACE_OPTION,
) -> None:
    _archive(ref, workspace, archive=True)


@conv_app.command("unarchive", help=msg("cli:help.conv_unarchive"))
def conv_unarchive(
    ref: str = typer.Argument(..., metavar="CONV", help=msg("cli:help.arg_conv")),
    workspace: str | None = WORKSPACE_OPTION,
) -> None:
    _archive(ref, workspace, archive=False)


@conv_app.command("clear", help=msg("cli:help.conv_clear"))
def conv_clear(
    ref: str = typer.Argument(..., metavar="CONV", help=msg("cli:help.arg_conv")),
    workspace: str | None = WORKSPACE_OPTION,
    yes: bool = typer.Option(False, "--yes", help=msg("cli:help.option_yes")),
) -> None:
    locs, conn, names = _open()
    c, shorts = _find(conn, ref, _scope(locs, workspace, names))
    short = shorts.get(c.id, c.id)
    if not yes and not typer.confirm(msg("cli:conv.clear_confirm", id=short), default=False):
        fail(Exit.USAGE, "cli:conv.clear_cancelled")
    removed = plans.clear_record(conn, locs, c.id)  # record, search, plans and reviews
    repo.add_lifecycle_event(conn, c.id, "cleared", "cli")
    say("cli:conv.cleared", id=short, removed=removed)
    say("cli:conv.cleared_claude_untouched")
    conn.close()


def _stamp(value: str | None) -> str | None:
    """A date or time as stored timestamps are written (UTC, milliseconds), for comparison."""
    at = _since(value)
    return at.astimezone(UTC).isoformat(timespec="milliseconds") if at is not None else None


@conv_app.command("search", help=msg("cli:help.conv_search"))
def conv_search(
    query: str = typer.Argument(..., metavar="QUERY", help=msg("cli:help.arg_query")),
    workspace: str | None = WORKSPACE_OPTION,
    member: str | None = typer.Option(None, "--member", help=msg("cli:help.option_conv_member")),
    since: str | None = typer.Option(None, "--since", help=msg("cli:help.option_search_since")),
    until: str | None = typer.Option(None, "--until", help=msg("cli:help.option_search_until")),
    author: str | None = typer.Option(None, "--author", help=msg("cli:help.option_author")),
    as_json: bool = JSON_OPTION,
) -> None:
    if len(query.strip()) < 2:
        fail(Exit.USAGE, "cli:conv.search_too_short")
    if author not in (None, "me", "agent"):
        fail(Exit.USAGE, "cli:conv.bad_author", author=author)
    after, before = _stamp(since), _stamp(until)
    locs, conn, names = _open()
    scope = _scope(locs, workspace, names)
    me = owner_id(conn)
    if author == "me" and me is None:
        fail(Exit.PRECONDITION, "cli:conv.search_no_owner")
    hits: list[search_mod.SearchHit] = []
    cursor: str | None = None
    while True:
        page = search_mod.search(
            conn, query, workspaces=scope, member=member, since=after, until=before,
            author=author, user_id=me, cursor=cursor,
        )  # fmt: skip
        hits += page.hits
        if page.next_cursor is None:
            break
        cursor = page.next_cursor
    shorts = short_ids(repo.conversation_ids(conn, names))
    titles: dict[str, str] = {}
    for h in hits:
        cid = h.conversation_id
        if cid and cid not in titles:
            row = repo.get_conversation(conn, cid)
            titles[cid] = row.title if row else ""
    conn.close()
    if as_json:
        out = {
            "scope": "records_and_titles",
            "hits": [
                {
                    "kind": h.kind,
                    "conversation": h.conversation_id,
                    "short_id": shorts.get(h.conversation_id or "", h.conversation_id),
                    "title": titles.get(h.conversation_id or "", ""),
                    "project": h.workspace,
                    "member": h.member,
                    "author": h.author,
                    "created_at": h.created_at,
                    "excerpt": {"text": h.snippet, "highlights": [list(x) for x in h.highlights]},
                }
                for h in hits
            ],
        }
        typer.echo(json.dumps(out, ensure_ascii=False, indent=2))
        return
    warn("cli:conv.search_scope")
    if not hits:
        say("cli:conv.search_none")
    for h in hits:
        cid = h.conversation_id or ""
        say(
            "cli:conv.search_row",
            id=shorts.get(cid, cid) or "-",
            project=h.workspace,
            who=_who(h.member),
            at=h.created_at,
            title=titles.get(cid) or msg("cli:conv.untitled"),
        )
        say("cli:conv.search_excerpt", text=h.snippet)
