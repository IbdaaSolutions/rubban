"""``rub member``, ``rub workspace`` (FR-005) and ``rub config export``."""

from __future__ import annotations

import json
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path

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
    resolve_workspace_name,
    save,
    say,
)
from rubban.cli.init import ask_commands, ask_member, ask_role, export_config, inheritance_checklist
from rubban.config import models as cfg
from rubban.discovery import candidates as disc
from rubban.discovery import inheritance as inh
from rubban.launch import argv as argv_mod
from rubban.launch import lock
from rubban.messages import msg

HELP = {"help_option_names": ["-h", "--help"]}

member_app = typer.Typer(context_settings=HELP, no_args_is_help=True, help=msg("cli:help.member"))
workspace_app = typer.Typer(
    context_settings=HELP, no_args_is_help=True, help=msg("cli:help.workspace")
)
config_app = typer.Typer(context_settings=HELP, no_args_is_help=True, help=msg("cli:help.config"))


def _validated(ws: cfg.Workspace, members: tuple[cfg.Member, ...]) -> cfg.Workspace:
    """Rebuild through the validators (model_copy would skip them)."""
    data = ws.model_dump(mode="json", by_alias=True)
    data["members"] = [m.model_dump(mode="json") for m in members]
    try:
        return cfg.Workspace.model_validate(data)
    except ValidationError as exc:
        err = exc.errors()[0]
        fail(Exit.USAGE, "cli:errors.config_invalid", code=str(err.get("msg", "")), detail="")


def _replace_member(ws: cfg.Workspace, member: cfg.Member) -> cfg.Workspace:
    return _validated(ws, tuple(member if m.name == member.name else m for m in ws.members))


@contextmanager
def _config(
    locs: paths.Locations, workspace: str | None
) -> Generator[tuple[paths.Locations, Callable[[], cfg.Workspace]]]:
    """The project's config lock, held around a fresh read-change-save (as the board's settings
    do): yields the prepared locations and the reader to call inside it, so a change saved
    meanwhile is never overwritten with an older copy (Constitution II: a revoked copy opt-in
    stays revoked)."""
    locs = ready(locs, load_workspace(locs, workspace))
    ws_name = resolve_workspace_name(locs, workspace)
    with lock.config(locs, ws_name):
        yield locs, lambda: load_workspace(locs, ws_name)


@member_app.command("add", help=msg("cli:help.member_add"))
def member_add(path: Path, workspace: str | None = WORKSPACE_OPTION) -> None:
    locs = locations()
    ws = load_workspace(locs, workspace)
    path = path.expanduser().resolve()
    if not path.is_dir():
        fail(Exit.PRECONDITION, "cli:errors.path_missing", path=path)
    if any(m.path == path for m in ws.members):
        fail(Exit.USAGE, "cli:member.path_taken", path=path)
    taken = {m.name for m in ws.members}
    suggested = disc.unique_names([disc.slugify(path.name)], taken)[0]
    member = ask_member(path, suggested, taken)
    # The prompts may take minutes: the save is a fresh read-change-save under the project's
    # config lock, so a change made meanwhile (the board, `member set`) is never lost.
    with _config(locs, workspace) as (locs, fresh):
        ws = fresh()
        if any(m.path == path for m in ws.members):
            fail(Exit.USAGE, "cli:member.path_taken", path=path)
        save(locs, _validated(ws, (*ws.members, member)))
    say("cli:member.added", name=member.name)


@member_app.command("edit", help=msg("cli:help.member_edit"))
def member_edit(name: str, workspace: str | None = WORKSPACE_OPTION) -> None:
    locs = locations()
    m = load_workspace(locs, workspace).member(name)
    if m is None:
        fail(Exit.USAGE, "cli:errors.unknown_member", name=name)
    role = ask_role(m.role)
    model = typer.prompt(msg("cli:init.member.model"), default=m.model or "", show_default=False)
    commands = m.start_commands
    if typer.confirm(msg("cli:member.redo_commands"), default=False):
        commands = tuple(ask_commands())
    with _config(locs, workspace) as (locs, fresh):
        ws = fresh()
        current = ws.member(name)  # only what was asked changes; everything else is as saved now
        if current is None:
            fail(Exit.USAGE, "cli:errors.unknown_member", name=name)
        updated = current.model_copy(
            update={"role": role, "model": model or None, "start_commands": commands}
        )
        save(locs, _replace_member(ws, updated))
    say("cli:member.updated", name=name)


@member_app.command("rm", help=msg("cli:help.member_rm"))
def member_rm(name: str, workspace: str | None = WORKSPACE_OPTION) -> None:
    locs = locations()
    with _config(locs, workspace) as (locs, fresh):
        ws = fresh()
        if ws.member(name) is None:
            fail(Exit.USAGE, "cli:errors.unknown_member", name=name)
        rest = tuple(m for m in ws.members if m.name != name)
        if not rest:
            fail(Exit.USAGE, "cli:member.last_member")
        save(locs, _validated(ws, rest))
    say("cli:member.removed", name=name)


_ON_OFF = {"on": True, "off": False}
_FOLLOW: dict[str, bool | None] = {"on": True, "off": False, "project": None}


@member_app.command("set", help=msg("cli:help.member_set"))
def member_set(
    name: str = typer.Argument(..., help=msg("cli:help.arg_member")),
    workspace: str | None = WORKSPACE_OPTION,
    brief: str | None = typer.Option(None, "--brief", help=msg("cli:help.option_member_brief")),
    worktrees: str | None = typer.Option(
        None, "--worktrees", help=msg("cli:help.option_member_worktrees")
    ),
    remote_control: str | None = typer.Option(
        None, "--remote-control", help=msg("cli:help.option_member_remote_control")
    ),
) -> None:
    """One member's per-member choices, each an explicit on/off flag: read-change-save under the
    project's config lock (``_config``), as the board's member settings do. Giving
    ``--worktrees on`` is the recorded opt-in of Constitution II v1.5.0; what it allows is
    printed with it."""
    changes = {"brief": brief, "worktrees": worktrees}
    wanted = {k: v for k, v in changes.items() if v is not None}
    if not wanted and remote_control is None:
        fail(Exit.USAGE, "cli:member.set_nothing")
    for value in wanted.values():
        if value not in _ON_OFF:
            fail(Exit.USAGE, "cli:project.bad_on_off", value=value)
    if remote_control is not None and remote_control not in _FOLLOW:
        fail(Exit.USAGE, "cli:project.bad_on_off_project", value=remote_control)
    update: dict[str, object] = {k: _ON_OFF[v] for k, v in wanted.items()}
    if remote_control is not None:
        update["remote_control"] = _FOLLOW[remote_control]
    with _config(locations(), workspace) as (locs, fresh):
        ws = fresh()
        m = ws.member(name)
        if m is None:
            fail(Exit.USAGE, "cli:errors.unknown_member", name=name)
        updated = m.model_copy(update=update)
        new = _replace_member(ws, updated)
        save(locs, new)
    if "brief" in wanted:
        say("cli:member.brief_on" if updated.brief else "cli:member.brief_off", name=name)
    if "worktrees" in wanted:
        if updated.worktrees:
            say("cli:member.worktrees_on", name=name,
                path=str(updated.path / argv_mod.WORKTREES))  # fmt: skip
        else:
            say("cli:member.worktrees_off", name=name)
    if remote_control is not None:
        on, source = new.remote_control_for(name)
        say(f"cli:remote_control.{'on' if on else 'off'}_{source}", name=name)
        say("cli:remote_control.new_sessions_only")


@member_app.command("rescan", help=msg("cli:help.member_rescan"))
def member_rescan(name: str | None = None, workspace: str | None = WORKSPACE_OPTION) -> None:
    locs = locations()
    ws = load_workspace(locs, workspace)
    targets = [ws.member(name)] if name else list(ws.members)
    if name and targets[0] is None:
        fail(Exit.USAGE, "cli:errors.unknown_member", name=name)
    found: dict[str, dict[str, object]] = {}
    for m in targets:
        assert m is not None
        inherit = inheritance_checklist(m.path)
        found[m.name] = {"inherit": inherit, "detected": disc.signals_for(m.path)}
    with _config(locs, workspace) as (locs, fresh):
        ws = fresh()
        for member_name, update in found.items():
            current = ws.member(member_name)
            if current is not None:  # removed meanwhile: nothing to rescan
                ws = _replace_member(ws, current.model_copy(update=update))
        save(locs, ws)
    say("cli:member.rescanned")


@workspace_app.command("show", help=msg("cli:help.workspace_show"))
def workspace_show(workspace: str | None = WORKSPACE_OPTION, as_json: bool = JSON_OPTION) -> None:
    locs = locations()
    ws = load_workspace(locs, workspace)
    if as_json:
        typer.echo(
            json.dumps(ws.model_dump(mode="json", by_alias=True), ensure_ascii=False, indent=2)
        )
        return
    say("cli:workspace.header", name=ws.name, root=ws.root)
    lead = msg("cli:workspace.lead_on") if ws.lead.enabled else msg("cli:workspace.lead_off")
    say("cli:workspace.lead", state=lead)
    for m in ws.members:
        say("cli:workspace.member", name=m.name, path=m.path, role=m.role or "-")
        for c in m.start_commands:
            say("cli:workspace.command", name=c.name, command=c.command)
        sources = inh.scan(m.path)
        kept = set(m.inherit)
        for s in (s for s in sources if s.excludable):
            state = "kept" if s.path in kept else "excluded"
            say(f"cli:workspace.inherit_{state}", path=s.path)


@workspace_app.command("list", help=msg("cli:help.workspace_list"))
def workspace_list(as_json: bool = JSON_OPTION) -> None:
    names = cfg.list_workspaces(locations())
    if as_json:
        typer.echo(json.dumps(names))
        return
    for n in names:
        typer.echo(n)


@config_app.command("export", help=msg("cli:help.config_export"))
def config_export(
    workspace: str | None = WORKSPACE_OPTION,
    to: Path | None = typer.Option(None, "--to", help=msg("cli:help.option_export_to")),
    yes: bool = typer.Option(False, "--yes", help=msg("cli:help.option_yes")),
) -> None:
    export_config(workspace, to, yes)
