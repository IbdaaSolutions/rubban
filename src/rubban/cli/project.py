"""``rub project list`` and ``rub status --all`` (002 US3, FR-022, contracts/cli.md).

Each project's state and needs-you count come from ``service.summary``, the same computation
the board's Home uses, seen as the owner (the CLI user).
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import cast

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
    ready,
    ready_all,
    refused,
    resolve_workspace_name,
    say,
    with_overlaps,
    workspace_file,
)
from rubban.config import models as cfg
from rubban.config import spaces
from rubban.messages import msg
from rubban.service import manage, runner, summary
from rubban.service.reconcile import Reconciler
from rubban.store import db

HELP = {"help_option_names": ["-h", "--help"]}

project_app = typer.Typer(context_settings=HELP, no_args_is_help=True, help=msg("cli:help.project"))


def space_params(exc: spaces.SpacesError) -> dict[str, object]:
    params: dict[str, object] = {"name": "", "project": "", "max": spaces.TITLE_MAX}
    for key, value in exc.params.items():
        listed = isinstance(value, list)
        params[key] = ", ".join(map(str, cast(list[object], value))) if listed else value
    return params


def owner_id(conn: sqlite3.Connection) -> str | None:
    r = conn.execute("SELECT id FROM board_user WHERE is_owner = 1").fetchone()
    return r["id"] if r else None


def show_projects(as_json: bool, *, with_service: bool) -> None:
    """Every configured project: state (running / partly / stopped), sessions running out of
    those expected, needs-you count and last activity."""
    locs, names = ready_all(locations())
    conn = db.connect(locs.database)
    # Fresh liveness (a crash never reads "running"); a read never sweeps retention (W5).
    Reconciler(conn, "*", locs=locs, sweep=False).tick()
    owner = owner_id(conn)
    try:
        found = spaces.load(locs)
    except spaces.SpacesError as exc:
        fail(Exit.PRECONDITION, f"cli:space.error.{exc.code}", **space_params(exc))
    rows = [
        summary.project_summary(conn, n, load_workspace(locs, n), owner, spaces.space_of(found, n))
        for n in spaces.ordered(found, names)
    ]
    service = "running" if runner.running_pid(locs) else "stopped"
    conn.close()
    if as_json:
        out: dict[str, object] = {"projects": rows}
        if with_service:
            out = {"service": service, **out}
        typer.echo(json.dumps(out, ensure_ascii=False, indent=2))
        return
    if with_service:
        say("cli:project.service", service=msg(f"cli:status.service_{service}"))
    if not rows:
        say("cli:project.none")
        return
    table = fmt.table("project", "space", "state", "sessions", "needs_you", "last_activity")
    tones = {"running": "active", "partly": "yellow", "stopped": "off"}
    for r in rows:
        last = r["last_activity_at"]
        needs = r["needs_you"]
        table.add_row(
            fmt.styled(r["project"], "bold"),
            fmt.dim(r["space"] or msg("cli:project.no_space")),
            fmt.styled(msg(f"cli:project.state.{r['state']}"), tones.get(str(r["state"]))),
            f"{r['running_sessions']}/{r['expected_sessions']}",
            fmt.styled(needs, "needs" if needs else "off"),
            fmt.dim(fmt.ago_iso(last) if isinstance(last, str) else msg("cli:project.no_activity")),
        )
    fmt.show(table)


@project_app.command("list", help=msg("cli:help.project_list"))
def project_list(as_json: bool = JSON_OPTION) -> None:
    show_projects(as_json, with_service=False)


@project_app.command("set", help=msg("cli:help.project_set"))
def project_set(
    workspace: str | None = WORKSPACE_OPTION,
    max_age_days: int | None = typer.Option(
        None, "--max-age-days", help=msg("cli:help.option_max_age_days")
    ),
    max_messages: int | None = typer.Option(
        None, "--max-messages", help=msg("cli:help.option_max_messages")
    ),
    board_start: str | None = typer.Option(
        None, "--board-start", help=msg("cli:help.option_board_start")
    ),
    remote_control: str | None = typer.Option(
        None, "--remote-control", help=msg("cli:help.option_project_remote_control")
    ),
    lead_remote_control: str | None = typer.Option(
        None, "--lead-remote-control", help=msg("cli:help.option_lead_remote_control")
    ),
    ticket_prefix: str | None = typer.Option(
        None, "--ticket-prefix", help=msg("cli:help.option_ticket_prefix")
    ),
    lead_may_add_agents: str | None = typer.Option(
        None, "--lead-may-add-agents", help=msg("cli:help.option_lead_may_add_agents")
    ),
    folder_limit: int | None = typer.Option(
        None, "--folder-limit", help=msg("cli:help.option_folder_limit")
    ),
    auto_close_days: int | None = typer.Option(
        None, "--auto-close-days", help=msg("cli:help.option_auto_close_days")
    ),
    auto_close_off: bool = typer.Option(
        False, "--auto-close-off", help=msg("cli:help.option_auto_close_off")
    ),
) -> None:
    """Owner settings (FR-006, FR-018), with the board's rules (PATCH /projects/{p}/settings):
    the workspace definition's own validators decide the ranges. 011: the conversations'
    prefix (reserved for good, FR-003), "Lead may add agents" and the folder limit. 013:
    auto-close after N days without activity (1 to 365), or off."""
    given = (max_age_days, max_messages, board_start, remote_control, lead_remote_control,
             ticket_prefix, lead_may_add_agents, folder_limit, auto_close_days)  # fmt: skip
    if all(v is None for v in given) and not auto_close_off:
        fail(Exit.USAGE, "cli:project.set_nothing")
    if auto_close_off and auto_close_days is not None:
        fail(Exit.USAGE, "cli:project.auto_close_both")
    if auto_close_days is not None and not 1 <= auto_close_days <= 365:
        fail(Exit.USAGE, "cli:project.auto_close_range")
    for value in (board_start, remote_control):
        if value not in (None, "on", "off"):
            fail(Exit.USAGE, "cli:project.bad_on_off", value=value)
    if lead_may_add_agents not in (None, "on", "off", "server"):
        fail(Exit.USAGE, "cli:project.bad_on_off_server", value=lead_may_add_agents)
    if lead_remote_control not in (None, "on", "off", "project"):
        fail(Exit.USAGE, "cli:project.bad_on_off_project", value=lead_remote_control)
    locs = locations()
    locs = ready(locs, load_workspace(locs, workspace))
    name = resolve_workspace_name(locs, workspace)

    # ``manage`` reads afresh under the project's locks, as the board's settings do: a CLI
    # change and a board change never overwrite each other; a new prefix is reserved for good.
    def change(data: dict[str, object]) -> None:
        history = cast(dict[str, object], data["history"])  # a partial change keeps the rest
        if max_age_days is not None:
            history["max_age_days"] = max_age_days
        if max_messages is not None:
            history["max_messages"] = max_messages
        if board_start is not None:
            cast(dict[str, object], data["board"])["start_conversations"] = board_start == "on"
        if remote_control is not None:
            data["remote_control"] = remote_control == "on"
        if lead_remote_control is not None:
            follow = {"on": True, "off": False, "project": None}[lead_remote_control]
            cast(dict[str, object], data["lead"])["remote_control"] = follow
        tickets_cfg = cast(dict[str, object], data["tickets"])
        if ticket_prefix is not None:
            tickets_cfg["prefix"] = ticket_prefix
        if lead_may_add_agents is not None:
            tickets_cfg["lead_may_add_agents"] = {"on": True, "off": False, "server": None}[
                lead_may_add_agents
            ]
        if folder_limit is not None:
            tickets_cfg["folder_limit"] = folder_limit
        if auto_close_days is not None or auto_close_off:
            tickets_cfg["auto_close_days"] = auto_close_days

    try:
        new = manage.change_project(locs, name, change, source="cli").workspace
    except manage.ManageError as exc:
        if exc.validation:
            fail(Exit.USAGE, "cli:project.out_of_range")
        refused(exc)
    assert new is not None
    say(
        "cli:project.history",
        name=new.name,
        days=new.history.max_age_days,
        messages=new.history.max_messages,
    )
    say(
        "cli:project.board_start_on"
        if new.board.start_conversations
        else "cli:project.board_start_off"
    )
    say("cli:project.remote_control_on" if new.remote_control else "cli:project.remote_control_off")
    if lead_remote_control is not None:
        on, source = new.remote_control_for(None)
        say(f"cli:remote_control.{'on' if on else 'off'}_{source}", name=msg("cli:conv.lead"))
    if remote_control is not None or lead_remote_control is not None:
        say("cli:remote_control.new_sessions_only")
    if auto_close_days is not None or auto_close_off:
        days = new.tickets.auto_close_days
        say("cli:project.auto_close_off" if days is None else "cli:project.auto_close_on",
            name=new.name, count=days or 0)  # fmt: skip


# --- 012: archive, restore and remove a project (FR-021 to FR-024, contracts/cli.md) -----------


def _project(name: str) -> paths.Locations:
    """Rubban's folders checked against every project (an archived one's too) first."""
    if not cfg.SLUG_RE.fullmatch(name) or not workspace_file(locations(), name).exists():
        fail(Exit.USAGE, "cli:manage.not_found")
    locs, _names = ready_all(locations(), include_archived=True)
    return locs


@project_app.command("archive", help=msg("cli:help.project_archive"))
def project_archive(name: str = typer.Argument(..., help=msg("cli:help.arg_project"))) -> None:
    """Not listed and never started until restored; refused while any of its sessions runs."""
    try:
        manage.archive_project(_project(name), name, source="cli")
    except manage.ManageError as exc:
        refused(exc)
    say("cli:project.archived", name=name)


@project_app.command("restore", help=msg("cli:help.project_restore"))
def project_restore(name: str = typer.Argument(..., help=msg("cli:help.arg_project"))) -> None:
    try:
        manage.restore_project(_project(name), name, source="cli")
    except manage.ManageError as exc:
        refused(exc)
    say("cli:project.restored", name=name)


@project_app.command("rm", help=msg("cli:help.project_rm"))
def project_rm(
    name: str = typer.Argument(..., help=msg("cli:help.arg_project")),
    clear_records: bool = typer.Option(
        False, "--clear-records", help=msg("cli:help.option_clear_records")
    ),
) -> None:
    """The project file goes; its records stay, labelled removed, with its retention (FR-024)."""
    try:
        manage.remove_project(_project(name), name, source="cli", clear_records=clear_records)
    except manage.ManageError as exc:
        refused(exc)
    say("cli:project.removed", name=name)


# --- 012: the lead's folder (FR-035 to FR-039) ---------------------------------------------------


def lead_folder(workspace: str | None, path: Path | None, rubban: bool, yes: bool) -> None:
    """``rub lead folder PATH | --rubban``: a folder the user chose, with the overlap warnings
    the board shows (asked to confirm; ``--yes`` for scripts), or Rubban's own folder again.
    Rubban never writes in a chosen folder (Constitution II, III v1.6.0)."""
    if (path is None) != rubban:
        fail(Exit.USAGE, "cli:lead.folder_usage")
    locs = locations()
    locs = ready(locs, load_workspace(locs, workspace))
    name = resolve_workspace_name(locs, workspace)
    folder = None if rubban else cast(Path, path).expanduser().absolute()
    with_overlaps(lambda c: manage.set_lead(locs, name, folder=folder, source="cli",
                                            confirmed=c), yes)  # fmt: skip
    if folder is None:
        say("cli:lead.folder_rubban_set")
    else:
        say("cli:lead.folder_set", path=folder.resolve())
        say("cli:lead.folder_next_start")
