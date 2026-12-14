"""``rub ticket …`` (011 contracts/cli.md): conversations as tickets, from the CLI.

A ticket is named by its reference (``RB-1083``), its number alone in the current project
(``1083``), a thread reference (``RB-1083-backend``, for the ticket it belongs to), or a unique
prefix of its id. Every start goes through the shared launch module with ``origin="cli"``, so the
CLI and the board refuse alike (folder limit, one thread per agent, busy elsewhere).
"""

from __future__ import annotations

import hmac
import json
import os
import sqlite3
import time
from typing import NoReturn, cast

import typer
from rich.console import RenderableType
from rich.text import Text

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
    say,
)
from rubban.cli.conversation import MIN_PREFIX, launch_or_refuse
from rubban.config import models as cfg
from rubban.launch import conversation as conv
from rubban.launch import settings as settings_mod
from rubban.messages import msg
from rubban.store import db, repo, tickets

HELP = {"help_option_names": ["-h", "--help"]}
STATES = {"open": ("open",), "closed": ("closed",), "archived": ("archived",),
          "all": ("open", "closed", "archived")}  # fmt: skip
TICKET_TONES = {"open": "active", "closed": "off", "archived": "off"}
AGENT_TONES = {"running": "active", "stopped": "off", "not_started": "off", "removed": "off"}

ticket_app = typer.Typer(context_settings=HELP, no_args_is_help=True, help=msg("cli:help.ticket"))


def _open(workspace: str | None) -> tuple[cfg.Workspace, sqlite3.Connection]:
    locs = locations()
    ws = load_workspace(locs, workspace)
    locs = ready(locs, ws)
    return ws, db.connect(locs.database)


def find(conn: sqlite3.Connection, ws: cfg.Workspace, ref: str) -> repo.Ticket:
    """The project's ticket a reference names (``not_found`` otherwise, never another
    project's)."""
    q = tickets.parse_ref(ref)
    if q is not None:
        mine = q.prefix is None or q.prefix == ws.ticket_prefix
        if mine or repo.prefix_owner(conn, q.prefix or "") == ws.name:
            t = repo.ticket_by_number(conn, ws.name, q.number)
            if t is not None:
                return t
    wanted = ref.strip().lower()
    if len(wanted) >= MIN_PREFIX:
        rows = conn.execute(
            "SELECT id FROM ticket WHERE workspace = ? AND id LIKE ? || '%'", (ws.name, wanted)
        ).fetchall()
        if len(rows) == 1:
            return repo.require_ticket(conn, rows[0]["id"])
    fail(Exit.USAGE, "cli:ticket.not_found", ref=ref, name=ws.name)


def _agent_name(agent: str) -> str:
    return agent or msg("cli:conv.lead")


def _ticket_json(conn: sqlite3.Connection, ws: cfg.Workspace, t: repo.Ticket) -> dict[str, object]:
    roster: list[dict[str, object]] = []
    for e in repo.roster(conn, t.id, with_removed=True):
        latest = repo.latest_thread(conn, t.id, e.agent)
        live = latest is not None and repo.is_live(conn, latest.id)
        roster.append({
            "agent": e.agent, "added_by": e.added_by, "added_how": e.added_how,
            "added_at": e.added_at, "removed_at": e.removed_at,
            "thread": tickets.thread_id(ws.ticket_prefix, t.number, latest.thread_ref)
            if latest is not None else None,
            "conversation": latest.id if latest is not None else None,
            "running": live,
        })  # fmt: skip
    return {
        "id": t.id, "ref": tickets.format_ref(ws.ticket_prefix, t.number), "title": t.title,
        "title_source": t.title_source, "title_settled": t.title_settled, "state": t.state,
        "started_agent": t.started_agent, "roster": roster, "created_at": t.created_at,
        "last_activity_at": t.last_activity_at,
        **conv.outcome_view(conn, t, ws.ticket_prefix),
    }  # fmt: skip


# --- 013: how a conversation ended -----------------------------------------------------------


def _outcome_words(conn: sqlite3.Connection, ws: cfg.Workspace, value: str,
                   ticket_id: str | None, days: int | None) -> str:  # fmt: skip
    """An outcome as a person reads it; a replacing conversation that is gone says so."""
    if value == "replaced":
        other = repo.get_ticket(conn, ticket_id) if ticket_id else None
        if other is None:
            return msg("cli:ticket.outcome.replaced_removed")
        return msg("cli:ticket.outcome.replaced", ref=tickets.format_ref(ws.ticket_prefix,
                                                                         other.number))  # fmt: skip
    if value == "inactive":
        return msg("cli:ticket.outcome.inactive", count=days or 0)
    return msg(f"cli:ticket.outcome.{value}")


def _state_words(conn: sqlite3.Connection, ws: cfg.Workspace, t: repo.Ticket) -> str:
    """The state, with how it ended once closed or archived (FR-030)."""
    state = msg(f"cli:ticket.state.{t.state}")
    if t.outcome is None:
        return state
    words = _outcome_words(conn, ws, t.outcome, t.outcome_ticket, t.outcome_days)
    return msg("cli:ticket.state_outcome", state=state, outcome=words)


def _outcome_options(conn: sqlite3.Connection, ws: cfg.Workspace, t: repo.Ticket,
                     outcome: str, by: str | None, note: str | None) -> str | None:  # fmt: skip
    """Check a chosen outcome before anything changes; the replacing ticket's id."""
    replaced_by = conv.resolve_ticket(conn, ws, by) if by else None
    try:
        repo.check_outcome(conn, t, outcome, note=note or None, replaced_by=replaced_by,
                           source="cli")  # fmt: skip
    except repo.ConversationError as exc:
        _outcome_refused(exc, ws, t)
    return replaced_by


def _outcome_refused(exc: repo.ConversationError, ws: cfg.Workspace, t: repo.Ticket) -> NoReturn:
    code = Exit.CONFLICT if exc.code in ("not_closed", "replaced_by_invalid") else Exit.USAGE
    fail(code, f"cli:ticket.{exc.code}", ref=tickets.format_ref(ws.ticket_prefix, t.number),
         max=repo.OUTCOME_NOTE_MAX)  # fmt: skip


@ticket_app.command("list", help=msg("cli:help.ticket_list"))
def ticket_list(
    workspace: str | None = WORKSPACE_OPTION,
    state: str = typer.Option("open", "--state", help=msg("cli:help.option_ticket_state")),
    outcome: str | None = typer.Option(
        None, "--outcome", help=msg("cli:help.option_outcome_filter")
    ),
    as_json: bool = JSON_OPTION,
) -> None:
    states = STATES.get(state)
    if states is None:
        fail(Exit.USAGE, "cli:conv.bad_state", state=state, states="|".join(STATES))
    if outcome is not None and outcome not in repo.OUTCOMES:
        fail(Exit.USAGE, "cli:ticket.bad_outcome_filter", outcome=outcome,
             outcomes="|".join(repo.OUTCOMES))  # fmt: skip
    ws, conn = _open(workspace)
    items: list[repo.Ticket] = []
    before: str | None = None
    while page := repo.list_tickets(conn, ws.name, states=states, before=before, limit=200,
                                    outcome=outcome):  # fmt: skip
        items += page
        before = repo.ticket_cursor(page[-1])
        if len(page) < 200:
            break
    if as_json:
        out = {"project": ws.name, "tickets": [_ticket_json(conn, ws, t) for t in items]}
        typer.echo(json.dumps(out, ensure_ascii=False, indent=2))
        return
    if not items:
        say("cli:ticket.none", name=ws.name)
        return
    table = fmt.table("ref", "state", "title", "agents", "last_activity", wrap=("title", "agents"))
    members = [m.name for m in ws.members]
    for t in items:
        agents = [e.agent for e in repo.roster(conn, t.id)]
        closed = t.state != "open"
        table.add_row(fmt.styled(tickets.format_ref(ws.ticket_prefix, t.number), "bold"),
                      fmt.styled(_state_words(conn, ws, t), TICKET_TONES.get(t.state)),
                      fmt.styled(t.title or msg("cli:conv.untitled"),
                                 "dim" if closed else "bold"),
                      fmt.agents(agents, members, _agent_name("")),
                      fmt.dim(fmt.ago_iso(t.last_activity_at)))  # fmt: skip
    fmt.show_panel(msg("cli:out.tickets_title", name=ws.name), table)


@ticket_app.command("show", help=msg("cli:help.ticket_show"))
def ticket_show(
    ref: str = typer.Argument(..., help=msg("cli:help.arg_ticket")),
    workspace: str | None = WORKSPACE_OPTION,
    as_json: bool = JSON_OPTION,
) -> None:
    ws, conn = _open(workspace)
    t = find(conn, ws, ref)
    data = _ticket_json(conn, ws, t)
    if as_json:
        typer.echo(json.dumps(data, ensure_ascii=False, indent=2))
        return
    title = fmt.styled(t.title or msg("cli:conv.untitled"), "bold")
    meta = msg("cli:out.ticket_meta", source=msg(f"cli:ticket.title_source.{t.title_source}"),
               last=fmt.ago_iso(t.last_activity_at))  # fmt: skip
    state = fmt.styled(_state_words(conn, ws, t), TICKET_TONES.get(t.state))
    head = fmt.heading(str(data["ref"]), " · ", title)
    lines: list[RenderableType] = [fmt.heading(state, fmt.dim("  " + meta))]
    if t.outcome is not None and t.outcome_note:
        lines.append(Text(msg("cli:ticket.outcome_note", note=t.outcome_note)))
    replaced = repo.replacing(conn, t.id)
    if replaced:
        refs = ", ".join(tickets.format_ref(ws.ticket_prefix, r.number) for r in replaced)
        lines.append(Text(msg("cli:ticket.replaces", refs=refs)))
    # A suggestion naming a replacing ticket that is gone is none, as on the board.
    gone = t.suggested_outcome == "replaced" and t.suggested_ticket is None
    if t.suggested_outcome is not None and not gone:
        words = _outcome_words(conn, ws, t.suggested_outcome, t.suggested_ticket, None)
        lines.append(Text(msg("cli:ticket.suggestion", outcome=words,
                              at=fmt.local_time(t.suggested_at))))  # fmt: skip
        if t.suggested_note:
            lines.append(Text(msg("cli:ticket.outcome_note", note=t.suggested_note)))
    members = [m.name for m in ws.members]
    table = fmt.table("agent", "thread", "state", "added_by", "added", wrap=("added_by",))
    for e in repo.roster(conn, t.id, with_removed=True):
        latest = repo.latest_thread(conn, t.id, e.agent)
        if e.removed_at is not None:
            key = "removed"
        elif latest is None:
            key = "not_started"
        else:
            key = "running" if repo.is_live(conn, latest.id) else "stopped"
        thread = (tickets.thread_id(ws.ticket_prefix, t.number, latest.thread_ref)
                  if latest is not None else "-")  # fmt: skip
        who = fmt.agent(e.agent, members, _agent_name(e.agent))
        table.add_row(fmt.styled(who.plain, "dim") if key == "removed" else who,
                      fmt.dim(thread),
                      fmt.styled(msg(f"cli:ticket.agent_state.{key}"), AGENT_TONES[key]),
                      fmt.dim(msg(f"cli:ticket.added_by.{e.added_by}")),
                      fmt.dim(fmt.local_time(e.added_at)))  # fmt: skip
    fmt.show_panel(head, *lines, Text(""), table)


@ticket_app.command("new", help=msg("cli:help.ticket_new"))
def ticket_new(
    member: str | None = typer.Argument(None, help=msg("cli:help.arg_member")),
    workspace: str | None = WORKSPACE_OPTION,
    lead: bool = typer.Option(False, "--lead", help=msg("cli:help.option_conv_lead")),
    with_: list[str] | None = typer.Option(None, "--with", help=msg("cli:help.option_ticket_with")),
    alongside: bool = typer.Option(False, "--alongside", help=msg("cli:help.option_alongside")),
) -> None:
    """A new ticket on the lead (the default) or a member; ``--with`` adds members to it and
    starts each, each reporting its own outcome."""
    if member is not None and lead:
        fail(Exit.USAGE, "cli:conv.member_or_lead")
    locs = locations()
    ws, conn = _open(workspace)
    if member is not None and ws.member(member) is None:
        fail(Exit.USAGE, "cli:errors.unknown_member", name=member)
    for name in with_ or []:
        if ws.member(name) is None or name == member:
            fail(Exit.USAGE, "cli:errors.unknown_member", name=name)
    started = launch_or_refuse(
        locs, conn, ws,
        lambda: conv.start(locs, conn, ws, member=member, origin="cli", alongside=alongside),
    )  # fmt: skip
    c = repo.get_conversation(conn, started.conversation_id)
    t = repo.require_ticket(conn, c.ticket_id if c and c.ticket_id else "")
    ref = tickets.format_ref(ws.ticket_prefix, t.number)
    say("cli:ticket.started", ref=ref, who=_agent_name(member or ""))
    worst = Exit.OK
    for name in with_ or []:
        try:
            conv.start(locs, conn, ws, member=name, origin="cli", ticket=t.id,
                       added_how="choice", alongside=alongside)  # fmt: skip
            say("cli:ticket.joined", ref=ref, who=name)
        except conv.LaunchRefusedError as exc:
            say("cli:ticket.join_failed", ref=ref, who=name, code=exc.code)
            worst = Exit.CONFLICT
    if worst is not Exit.OK:
        raise typer.Exit(int(worst))


@ticket_app.command("remove", help=msg("cli:help.ticket_remove"))
def ticket_remove(
    ref: str = typer.Argument(..., help=msg("cli:help.arg_ticket")),
    member: str = typer.Argument(..., help=msg("cli:help.arg_member")),
    workspace: str | None = WORKSPACE_OPTION,
    yes: bool = typer.Option(False, "--yes", "-y", help=msg("cli:help.option_yes")),
) -> None:
    ws, conn = _open(workspace)
    t = find(conn, ws, ref)
    ref = tickets.format_ref(ws.ticket_prefix, t.number)
    if member == t.started_agent:
        fail(Exit.USAGE, "cli:ticket.starting_agent", ref=ref, who=_agent_name(member))
    if not repo.in_roster(conn, t.id, member):
        fail(Exit.USAGE, "cli:ticket.not_in", ref=ref, who=member)
    latest = repo.latest_thread(conn, t.id, member)
    running = latest is not None and repo.is_live(conn, latest.id)
    if running and not yes and not typer.confirm(msg("cli:ticket.confirm_remove", who=member,
                                                     ref=ref)):  # fmt: skip
        raise typer.Exit(int(Exit.FAILURE))
    if running and latest is not None:
        conv.stop(conn, ws, latest.id, origin="cli", locs=locations())
    repo.remove_from_roster(conn, t.id, member, source="cli", user_id=None)
    say("cli:ticket.removed", ref=ref, who=member)


@ticket_app.command("rename", help=msg("cli:help.ticket_rename"))
def ticket_rename(
    ref: str = typer.Argument(..., help=msg("cli:help.arg_ticket")),
    title: str = typer.Argument(..., help=msg("cli:help.arg_title")),
    workspace: str | None = WORKSPACE_OPTION,
) -> None:
    ws, conn = _open(workspace)
    t = find(conn, ws, ref)
    if not title.strip() or len(title) > repo.TITLE_MAX:
        fail(Exit.USAGE, "cli:conv.bad_title", max=repo.TITLE_MAX)
    repo.set_ticket_title(conn, t.id, title.strip(), "user", event_source="cli")
    say("cli:ticket.renamed", ref=tickets.format_ref(ws.ticket_prefix, t.number))


@ticket_app.command("add", help=msg("cli:help.ticket_add"))
def ticket_add(
    ref: str = typer.Argument(..., help=msg("cli:help.arg_ticket")),
    member: str = typer.Argument(..., help=msg("cli:help.arg_member")),
    workspace: str | None = WORKSPACE_OPTION,
    switch: bool = typer.Option(False, "--switch", help=msg("cli:help.option_switch")),
    alongside: bool = typer.Option(False, "--alongside", help=msg("cli:help.option_alongside")),
    yes: bool = typer.Option(False, "--yes", "-y", help=msg("cli:help.option_yes")),
) -> None:
    """Bring a member into a conversation (FR-012). A member working in other conversations
    needs ``--switch`` (stop those threads first, their records kept) or ``--alongside``
    (run beside them in its folder) (FR-020)."""
    if switch and alongside:
        fail(Exit.USAGE, "cli:ticket.switch_or_alongside")
    locs = locations()
    ws, conn = _open(workspace)
    if ws.member(member) is None:
        fail(Exit.USAGE, "cli:errors.unknown_member", name=member)
    t = find(conn, ws, ref)
    ref = tickets.format_ref(ws.ticket_prefix, t.number)
    if switch:
        others = [c for c in repo.running_threads(conn, ws.name, member)
                  if c.ticket_id != t.id and c.worktree is None]  # fmt: skip
        if (
            others
            and not yes
            and not typer.confirm(
                msg("cli:ticket.confirm_switch", who=member, count=len(others), ref=ref)
            )
        ):
            raise typer.Exit(int(Exit.FAILURE))
        for c in others:
            conv.stop(conn, ws, c.id, origin="cli", locs=locs)
            repo.add_ticket_event(conn, t.id, "switched", "cli", agent=member,
                                  detail={"from_ticket": c.ticket_id})  # fmt: skip
    launch_or_refuse(
        locs, conn, ws,
        lambda: conv.join(locs, conn, ws, t.id, member, origin="cli", alongside=alongside),
    )  # fmt: skip
    if alongside:
        repo.add_ticket_event(conn, t.id, "alongside", "cli", agent=member)
    say("cli:ticket.joined", ref=ref, who=member)


# --- the lead's side (011 R6, contracts/session-instructions.md) --------------------------------
# These print one machine-stable line each, read by the session (not prose for a person): the
# words are a protocol, like --json, and are never translated.


def _caller(conn: sqlite3.Connection) -> tuple[repo.Launch, repo.Ticket]:
    """The running session that runs this ``rub``, proven by the launch id and secret Rubban
    gave only that session's processes; its ticket is its current conversation's, never an
    argument. Anything else: ``refused not_a_lead_session`` (exit 3)."""
    lid, token = os.environ.get(conv.LAUNCH_ENV), os.environ.get(conv.TOKEN_ENV)
    launch = repo.get_launch(conn, lid) if lid else None
    ok = (
        launch is not None
        and token is not None
        and launch.hook_token_hash is not None
        and launch.ended_at is None
        and hmac.compare_digest(settings_mod.token_hash(token), launch.hook_token_hash)
        and launch.kind == "lead_session"
    )
    current = repo.current_session(conn, launch.id) if ok and launch is not None else None
    c = repo.get_conversation(conn, current[0]) if current else None
    t = repo.get_ticket(conn, c.ticket_id) if c is not None and c.ticket_id else None
    if launch is None or t is None or not ok:
        _refuse("not_a_lead_session", Exit.PRECONDITION)
    return launch, t


def _line(*words: str) -> None:
    typer.echo(" ".join(words))


def _refuse(reason: str, code: Exit) -> NoReturn:
    _line("refused", reason)
    raise typer.Exit(int(code))


def _address_of(conn: sqlite3.Connection, t: repo.Ticket, member: str) -> str | None:
    latest = repo.latest_thread(conn, t.id, member)
    launch = conv.live_launch(conn, latest.id) if latest is not None else None
    return launch.session_name if launch is not None else None


@ticket_app.command("request-agent", help=msg("cli:help.ticket_request_agent"))
def ticket_request_agent(
    member: str | None = typer.Argument(None, help=msg("cli:help.arg_member")),
    wait: int = typer.Option(100, "--wait", min=0, max=110, help=msg("cli:help.option_wait")),
    status: str | None = typer.Option(None, "--status", help=msg("cli:help.option_request")),
) -> None:
    """For the lead session only (FR-014): ask for ``member`` in its conversation. With the
    conversation's "Lead may add agents" on, a member not busy elsewhere joins at once; else
    the request waits for the user (Needs you), up to ``--wait`` seconds here."""
    locs = locations()
    conn = db.connect(locs.database)
    launch, t = _caller(conn)
    ws = load_workspace(locs, t.workspace)
    if status is not None:
        req = repo.get_agent_request(conn, status)
        if req is None or req.ticket_id != t.id:
            _refuse("unknown_request", Exit.USAGE)
        _report(conn, ws, t, req)
        return
    if member is None or ws.member(member) is None:
        _refuse("unknown_member", Exit.USAGE)
    if t.state != "open":  # nothing joins a closed conversation, so nothing is asked
        _refuse("ticket_closed", Exit.CONFLICT)
    address = _address_of(conn, t, member)
    if address is not None:
        _line("joined", address)
        return
    try:
        server = cfg.load_service(locs.service_config).tickets.lead_may_add_agents
    except cfg.ConfigError as exc:
        fail(Exit.PRECONDITION, "cli:errors.config_invalid", code=exc.code, detail=exc.detail)
    may, _source = cfg.lead_may_add(server, ws.tickets.lead_may_add_agents, t.lead_may_add)
    busy = [c for c in repo.running_threads(conn, ws.name, member)
            if c.ticket_id != t.id and c.worktree is None]  # fmt: skip
    if may and not busy:  # the owner let the lead add agents; busy ones still need the user
        try:
            conv.join(locs, conn, ws, t.id, member, origin="cli", added_how="lead_request")
        except conv.LaunchRefusedError as exc:
            _refuse(exc.code, Exit.CONFLICT)
        _line("joined", _address_of(conn, t, member) or "-")
        return
    req = repo.create_agent_request(conn, t.id, member, launch.id)
    end = time.monotonic() + wait
    while time.monotonic() < end:
        fresh = repo.get_agent_request(conn, req.id)
        if fresh is not None and fresh.state != "pending":
            req = fresh
            break
        time.sleep(1)
    _report(conn, ws, t, repo.get_agent_request(conn, req.id) or req)


def _report(conn: sqlite3.Connection, ws: cfg.Workspace, t: repo.Ticket,
            req: repo.AgentRequest) -> None:  # fmt: skip
    if req.state == "pending":
        _line("pending", req.id)
    elif req.state == "declined":
        _line("declined")
    elif req.state == "expired":
        _line("refused", "expired")
    else:
        address = _address_of(conn, t, req.agent)
        if address is None:
            _refuse("not_running", Exit.CONFLICT)
        _line("joined", address or "-")
    del ws


@ticket_app.command("roster", help=msg("cli:help.ticket_roster"))
def ticket_roster() -> None:
    """For the lead session: its conversation's roster, ``address<TAB>agent<TAB>state``."""
    conn = db.connect(locations().database)
    _launch, t = _caller(conn)
    ws = load_workspace(locations(), t.workspace)
    for e in repo.roster(conn, t.id):
        address = _address_of(conn, t, e.agent) or tickets.address(
            ws.ticket_prefix, t.number, e.agent, first=e.agent == t.started_agent, worktree=None
        )
        state = "running" if _address_of(conn, t, e.agent) else "not_running"
        typer.echo("\t".join((address, e.agent or tickets.LEAD_THREAD, state)))


@ticket_app.command("suggest-close", help=msg("cli:help.ticket_suggest_close"))
def ticket_suggest_close(
    outcome: str = typer.Argument(..., help=msg("cli:help.arg_outcome")),
    by: str | None = typer.Option(None, "--by", help=msg("cli:help.option_outcome_by")),
    note: str | None = typer.Option(None, "--note", help=msg("cli:help.option_outcome_note")),
) -> None:
    """For the lead session (013 FR-010): suggest closing its conversation with how it ended.
    Nothing closes or stops: the user decides. ``suggested``, else ``refused <reason>``."""
    locs = locations()
    conn = db.connect(locs.database)
    _launch, t = _caller(conn)
    ws = load_workspace(locs, t.workspace)
    replaced_by = conv.resolve_ticket(conn, ws, by) if by else None
    try:
        repo.suggest_close(conn, t.id, outcome, note=note, replaced_by=replaced_by)
    except repo.ConversationError as exc:
        _refuse(exc.code, Exit.USAGE if exc.code in ("bad_outcome", "note_too_long")
                else Exit.CONFLICT)  # fmt: skip
    _line("suggested")


# --- deciding the lead's requests from the CLI (FR-014) -----------------------------------------


@ticket_app.command("requests", help=msg("cli:help.ticket_requests"))
def ticket_requests(workspace: str | None = WORKSPACE_OPTION, as_json: bool = JSON_OPTION) -> None:
    ws, conn = _open(workspace)
    pending = repo.pending_agent_requests(conn, ws.name)
    rows: list[dict[str, object]] = []
    for r in pending:
        t = repo.require_ticket(conn, r.ticket_id)
        rows.append({"id": r.id, "ref": tickets.format_ref(ws.ticket_prefix, t.number),
                     "agent": r.agent, "requested_at": r.requested_at})  # fmt: skip
    if as_json:
        typer.echo(json.dumps({"project": ws.name, "requests": rows}, ensure_ascii=False))
        return
    if not rows:
        say("cli:ticket.no_requests", name=ws.name)
        return
    table = fmt.table("id", "ref", "agent", "requested")
    for row in rows:
        table.add_row(fmt.styled(row["id"], "bold"), str(row["ref"]), str(row["agent"]),
                      fmt.dim(fmt.ago_iso(str(row["requested_at"]))))  # fmt: skip
    fmt.show(table)


@ticket_app.command("approve", help=msg("cli:help.ticket_approve"))
def ticket_approve(
    request: str = typer.Argument(..., help=msg("cli:help.arg_request")),
    workspace: str | None = WORKSPACE_OPTION,
    switch: bool = typer.Option(False, "--switch", help=msg("cli:help.option_switch")),
    alongside: bool = typer.Option(False, "--alongside", help=msg("cli:help.option_alongside")),
) -> None:
    if switch and alongside:
        fail(Exit.USAGE, "cli:ticket.switch_or_alongside")
    locs = locations()
    ws, conn = _open(workspace)
    choice = "switch" if switch else "alongside" if alongside else "start"
    try:
        req = launch_or_refuse(locs, conn, ws, lambda: _approved(locs, conn, ws, request, choice))
    except repo.ConversationError as exc:
        fail(Exit.CONFLICT, f"cli:ticket.{exc.code}")
    del req
    say("cli:ticket.approved")


def _approved(locs: paths.Locations, conn: sqlite3.Connection, ws: cfg.Workspace, request: str,
              choice: str) -> conv.Started:  # fmt: skip
    req = conv.decide_request(
        locs, conn, ws, request, approve=True, choice=choice, origin="cli", user_id=None
    )
    t = repo.require_ticket(conn, req.ticket_id)
    latest = repo.latest_thread(conn, t.id, req.agent)
    launch = conv.live_launch(conn, latest.id) if latest is not None else None
    return conv.Started(latest.id if latest else "", launch.id if launch else "", "started")


@ticket_app.command("decline", help=msg("cli:help.ticket_decline"))
def ticket_decline(
    request: str = typer.Argument(..., help=msg("cli:help.arg_request")),
    workspace: str | None = WORKSPACE_OPTION,
) -> None:
    locs = locations()
    ws, conn = _open(workspace)
    try:
        conv.decide_request(
            locs, conn, ws, request, approve=False, choice="start", origin="cli", user_id=None
        )
    except repo.ConversationError as exc:
        fail(Exit.CONFLICT, f"cli:ticket.{exc.code}")
    say("cli:ticket.declined")


@ticket_app.command("set", help=msg("cli:help.ticket_set"))
def ticket_set(
    ref: str = typer.Argument(..., help=msg("cli:help.arg_ticket")),
    lead_may_add_agents: str = typer.Option(
        ..., "--lead-may-add-agents", help=msg("cli:help.option_ticket_lead_may_add")
    ),
    workspace: str | None = WORKSPACE_OPTION,
) -> None:
    """This conversation's own "Lead may add agents" (FR-014): on, off, or ``project`` to
    follow the project's setting."""
    value = {"on": True, "off": False, "project": None}.get(lead_may_add_agents, "bad")
    if value == "bad":
        fail(Exit.USAGE, "cli:project.bad_on_off_project", value=lead_may_add_agents)
    ws, conn = _open(workspace)
    t = find(conn, ws, ref)
    repo.set_lead_may_add(conn, t.id, cast(bool | None, value))
    say("cli:ticket.set", ref=tickets.format_ref(ws.ticket_prefix, t.number))


# --- lifecycle (FR-040, FR-041) -----------------------------------------------------------------


@ticket_app.command("close", help=msg("cli:help.ticket_close"))
def ticket_close(
    ref: str = typer.Argument(..., help=msg("cli:help.arg_ticket")),
    workspace: str | None = WORKSPACE_OPTION,
    yes: bool = typer.Option(False, "--yes", "-y", help=msg("cli:help.option_yes")),
    outcome: str | None = typer.Option(None, "--outcome", help=msg("cli:help.option_outcome")),
    by: str | None = typer.Option(None, "--by", help=msg("cli:help.option_outcome_by")),
    note: str | None = typer.Option(None, "--note", help=msg("cli:help.option_outcome_note")),
) -> None:
    """013 FR-007: how it ended is optional here; without it the conversation reads "not
    recorded". It is checked before any thread stops."""
    locs = locations()
    ws, conn = _open(workspace)
    t = find(conn, ws, ref)
    ref = tickets.format_ref(ws.ticket_prefix, t.number)
    if outcome is None and (by is not None or note is not None):
        fail(Exit.USAGE, "cli:ticket.bad_outcome")
    replaced_by = _outcome_options(conn, ws, t, outcome, by, note) if outcome else None
    running = [c for c in repo.ticket_conversations(conn, t.id) if repo.is_live(conn, c.id)]
    if running and not yes:
        names = ", ".join(_agent_name(c.member or "") for c in running)
        if not typer.confirm(msg("cli:ticket.confirm_close", ref=ref, names=names)):
            raise typer.Exit(int(Exit.FAILURE))
    try:
        conv.close_ticket(locs, conn, ws, t.id, origin="cli", outcome=outcome, note=note,
                          replaced_by=replaced_by)  # fmt: skip
    except repo.ConversationError as exc:
        _outcome_refused(exc, ws, t)
    say("cli:ticket.closed", ref=ref, count=len(running))
    if outcome is not None:
        say("cli:ticket.outcome_set", ref=ref,
            outcome=_outcome_words(conn, ws, outcome, replaced_by, None))  # fmt: skip


@ticket_app.command("outcome", help=msg("cli:help.ticket_outcome"))
def ticket_outcome(
    ref: str = typer.Argument(..., help=msg("cli:help.arg_ticket")),
    outcome: str = typer.Argument(..., help=msg("cli:help.arg_outcome")),
    workspace: str | None = WORKSPACE_OPTION,
    by: str | None = typer.Option(None, "--by", help=msg("cli:help.option_outcome_by")),
    note: str | None = typer.Option(None, "--note", help=msg("cli:help.option_outcome_note")),
) -> None:
    """013 FR-005: change how a closed or archived conversation ended."""
    ws, conn = _open(workspace)
    t = find(conn, ws, ref)
    replaced_by = conv.resolve_ticket(conn, ws, by) if by else None
    try:
        repo.set_outcome(conn, t.id, outcome, note=note, replaced_by=replaced_by, source="cli")
    except repo.ConversationError as exc:
        _outcome_refused(exc, ws, t)
    say("cli:ticket.outcome_set", ref=tickets.format_ref(ws.ticket_prefix, t.number),
        outcome=_outcome_words(conn, ws, outcome, replaced_by, None))  # fmt: skip


@ticket_app.command("reopen", help=msg("cli:help.ticket_reopen"))
def ticket_reopen(
    ref: str = typer.Argument(..., help=msg("cli:help.arg_ticket")),
    workspace: str | None = WORKSPACE_OPTION,
    resume: bool = typer.Option(False, "--resume", help=msg("cli:help.option_ticket_resume")),
) -> None:
    locs = locations()
    ws, conn = _open(workspace)
    t = find(conn, ws, ref)
    ref = tickets.format_ref(ws.ticket_prefix, t.number)
    outcomes = conv.reopen_ticket(locs, conn, ws, t.id, resume_threads=resume, origin="cli")
    say("cli:ticket.reopened", ref=ref)
    worst = Exit.OK
    for o in outcomes:
        say("cli:ticket.thread_outcome", agent=_agent_name(o.agent), outcome=o.outcome)
        if o.outcome not in ("resumed", "running"):
            worst = Exit.PARTIAL
    if worst is not Exit.OK:
        raise typer.Exit(int(worst))


@ticket_app.command("archive", help=msg("cli:help.ticket_archive"))
def ticket_archive(
    ref: str = typer.Argument(..., help=msg("cli:help.arg_ticket")),
    workspace: str | None = WORKSPACE_OPTION,
) -> None:
    ws, conn = _open(workspace)
    t = find(conn, ws, ref)
    ref = tickets.format_ref(ws.ticket_prefix, t.number)
    if any(repo.is_live(conn, c.id) for c in repo.ticket_conversations(conn, t.id)):
        fail(Exit.CONFLICT, "cli:ticket.archive_running", ref=ref)
    conv.archive_ticket(conn, ws, t.id, origin="cli", user_id=None)
    say("cli:ticket.archived", ref=ref)


@ticket_app.command("unarchive", help=msg("cli:help.ticket_unarchive"))
def ticket_unarchive(
    ref: str = typer.Argument(..., help=msg("cli:help.arg_ticket")),
    workspace: str | None = WORKSPACE_OPTION,
) -> None:
    ws, conn = _open(workspace)
    t = find(conn, ws, ref)
    for c in repo.ticket_conversations(conn, t.id):
        repo.unarchive_conversation(conn, c.id)
    if t.state == "archived":
        repo.set_ticket_state(conn, t.id, "closed", source="cli", user_id=None)
    say("cli:ticket.unarchived", ref=tickets.format_ref(ws.ticket_prefix, t.number))


@ticket_app.command("clear", help=msg("cli:help.ticket_clear"))
def ticket_clear(
    ref: str = typer.Argument(..., help=msg("cli:help.arg_ticket")),
    workspace: str | None = WORKSPACE_OPTION,
    yes: bool = typer.Option(False, "--yes", "-y", help=msg("cli:help.option_yes")),
) -> None:
    ws, conn = _open(workspace)
    t = find(conn, ws, ref)
    ref = tickets.format_ref(ws.ticket_prefix, t.number)
    if not yes and not typer.confirm(msg("cli:ticket.confirm_clear", ref=ref)):
        raise typer.Exit(int(Exit.FAILURE))
    removed = sum(
        repo.clear_conversation(conn, c.id) for c in repo.ticket_conversations(conn, t.id)
    )
    repo.clear_ticket_notes(conn, t.id)  # 013: the outcome stays, its note goes
    say("cli:ticket.cleared", ref=ref, count=removed)
