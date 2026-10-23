"""``rub project list`` and ``rub status --all`` (002 US3, FR-022, contracts/cli.md).

Each project's state and needs-you count come from ``service.summary``, the same computation
the board's Home uses, seen as the owner (the CLI user).
"""

from __future__ import annotations

import json
import sqlite3
from typing import cast

import typer
from pydantic import ValidationError

from rubban import paths
from rubban.cli.common import (
    JSON_OPTION,
    WORKSPACE_OPTION,
    Exit,
    fail,
    load_workspace,
    locations,
    ready,
    ready_all,
    resolve_workspace_name,
    save,
    say,
)
from rubban.config import models as cfg
from rubban.config import spaces
from rubban.launch import lock
from rubban.messages import msg
from rubban.service import runner, summary
from rubban.service.reconcile import Reconciler
from rubban.store import db, repo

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
    for r in rows:
        last = r["last_activity_at"]
        say(
            "cli:project.row",
            name=r["project"],
            space=r["space"] or msg("cli:project.no_space"),
            state=msg(f"cli:project.state.{r['state']}"),
            running=r["running_sessions"],
            expected=r["expected_sessions"],
            needs=r["needs_you"],
            last=last if isinstance(last, str) else msg("cli:project.no_activity"),
        )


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
) -> None:
    """Owner settings (FR-006, FR-018), with the board's rules (PATCH /projects/{p}/settings):
    the workspace definition's own validators decide the ranges. 011: the conversations'
    prefix (reserved for good, FR-003), "Lead may add agents" and the folder limit."""
    given = (max_age_days, max_messages, board_start, remote_control, lead_remote_control,
             ticket_prefix, lead_may_add_agents, folder_limit)  # fmt: skip
    if all(v is None for v in given):
        fail(Exit.USAGE, "cli:project.set_nothing")
    for value in (board_start, remote_control, lead_may_add_agents):
        if value not in (None, "on", "off"):
            fail(Exit.USAGE, "cli:project.bad_on_off", value=value)
    if lead_remote_control not in (None, "on", "off", "project"):
        fail(Exit.USAGE, "cli:project.bad_on_off_project", value=lead_remote_control)
    locs = locations()
    locs = ready(locs, load_workspace(locs, workspace))
    name = resolve_workspace_name(locs, workspace)
    # Read-change-save under the project's config lock, reading afresh inside it, as the
    # board's settings do: a CLI change and a board change never overwrite each other.
    with lock.config(locs, name):
        ws = load_workspace(locs, name)
        history: dict[str, object] = ws.history.model_dump()  # a partial change keeps the rest
        if max_age_days is not None:
            history["max_age_days"] = max_age_days
        if max_messages is not None:
            history["max_messages"] = max_messages
        update: dict[str, object] = {"history": history}
        if board_start is not None:
            update["board"] = {"start_conversations": board_start == "on"}
        if remote_control is not None:
            update["remote_control"] = remote_control == "on"
        if lead_remote_control is not None:
            follow = {"on": True, "off": False, "project": None}[lead_remote_control]
            update["lead"] = ws.lead.model_dump() | {"remote_control": follow}
        tickets_cfg: dict[str, object] = ws.tickets.model_dump()
        if ticket_prefix is not None:
            tickets_cfg["prefix"] = ticket_prefix
        if lead_may_add_agents is not None:
            tickets_cfg["lead_may_add_agents"] = lead_may_add_agents == "on"
        if folder_limit is not None:
            tickets_cfg["folder_limit"] = folder_limit
        update["tickets"] = tickets_cfg
        try:
            new = cfg.Workspace.model_validate(ws.model_dump(by_alias=True) | update)
        except ValidationError:
            fail(Exit.USAGE, "cli:project.out_of_range")
        if ticket_prefix is not None:
            _reserve_prefix(locs, new)
        save(locs, new)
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


def _reserve_prefix(locs: paths.Locations, ws: cfg.Workspace) -> None:
    """A project's new prefix, reserved for good (011 FR-003): refused when another project
    uses it now or numbered conversations under it before (``prefix_taken``)."""
    others = [cfg.load_workspace(locs.workspaces / f"{n}.toml")
              for n in cfg.list_workspaces(locs) if n != ws.name]  # fmt: skip
    if cfg.prefix_clashes([*others, ws]):
        fail(Exit.CONFLICT, "cli:conv.refused.prefix_taken")
    conn = db.connect(locs.database)
    try:
        with repo.transaction(conn):
            repo.reserve_prefix(conn, ws.name, ws.ticket_prefix)
    except repo.ConversationError:
        fail(Exit.CONFLICT, "cli:conv.refused.prefix_taken")
    finally:
        conn.close()
