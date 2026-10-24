"""``rub member``, ``rub workspace`` (FR-005) and ``rub config export``."""

from __future__ import annotations

import json
from pathlib import Path

import typer

from rubban import paths
from rubban.cli.common import (
    JSON_OPTION,
    WORKSPACE_OPTION,
    Exit,
    fail,
    load_workspace,
    locations,
    ready,
    refused,
    resolve_workspace_name,
    say,
    with_overlaps,
)
from rubban.cli.init import ask_commands, ask_member, ask_role, export_config, inheritance_checklist
from rubban.config import models as cfg
from rubban.discovery import candidates as disc
from rubban.discovery import inheritance as inh
from rubban.launch import argv as argv_mod
from rubban.messages import msg
from rubban.service import manage

HELP = {"help_option_names": ["-h", "--help"]}

member_app = typer.Typer(context_settings=HELP, no_args_is_help=True, help=msg("cli:help.member"))
workspace_app = typer.Typer(
    context_settings=HELP, no_args_is_help=True, help=msg("cli:help.workspace")
)
config_app = typer.Typer(context_settings=HELP, no_args_is_help=True, help=msg("cli:help.config"))


def _target(workspace: str | None) -> tuple[paths.Locations, str]:
    """The prepared locations (Rubban's folders checked against the project first) and the
    project's name."""
    locs = locations()
    locs = ready(locs, load_workspace(locs, workspace))
    return locs, resolve_workspace_name(locs, workspace)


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
    # The prompts may take minutes: ``manage`` reads the project afresh under its locks, so a
    # change made meanwhile (the board, `member set`) is never lost.
    locs, name = _target(workspace)
    try:
        manage.add_member(locs, name, member, source="cli")
    except manage.ManageError as exc:
        refused(exc)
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
    locs, project = _target(workspace)
    try:  # only what was asked changes; everything else is as saved now
        manage.edit_member(locs, project, name,
                           {"role": role, "model": model or None, "start_commands": commands},
                           source="cli")  # fmt: skip
    except manage.ManageError as exc:
        refused(exc)
    say("cli:member.updated", name=name)


@member_app.command("rm", help=msg("cli:help.member_rm"))
def member_rm(
    name: str,
    workspace: str | None = WORKSPACE_OPTION,
    clear_records: bool = typer.Option(
        False, "--clear-records", help=msg("cli:help.option_clear_records")
    ),
) -> None:
    """Refused while the member runs (FR-014) and when it would leave no member and no lead
    (FR-012); its records stay, labelled removed, unless ``--clear-records`` (FR-024)."""
    locs, project = _target(workspace)
    try:
        manage.remove_member(locs, project, name, source="cli", clear_records=clear_records)
    except manage.ManageError as exc:
        refused(exc)
    say("cli:member.removed", name=name)
    say("cli:member.records_kept", name=name)


@member_app.command("rename", help=msg("cli:help.member_rename"))
def member_rename(old: str, new: str, workspace: str | None = WORKSPACE_OPTION) -> None:
    """FR-017: its threads and old references stay; refused while it runs (``agent_live``)."""
    locs, project = _target(workspace)
    try:
        manage.rename_member(locs, project, old, new, source="cli")
    except manage.ManageError as exc:
        refused(exc)
    say("cli:member.renamed", old=old, new=new)


@member_app.command("archive", help=msg("cli:help.member_archive"))
def member_archive(name: str, workspace: str | None = WORKSPACE_OPTION) -> None:
    locs, project = _target(workspace)
    try:
        manage.archive_member(locs, project, name, source="cli")
    except manage.ManageError as exc:
        refused(exc)
    say("cli:member.archived", name=name)


YES_OPTION = typer.Option(False, "--yes", help=msg("cli:help.option_overlap_yes"))


@member_app.command("restore", help=msg("cli:help.member_restore"))
def member_restore(
    name: str, workspace: str | None = WORKSPACE_OPTION, yes: bool = YES_OPTION
) -> None:
    locs, project = _target(workspace)
    with_overlaps(lambda c: manage.restore_member(locs, project, name, source="cli",
                                                  confirmed=c), yes)  # fmt: skip
    say("cli:member.restored", name=name)


@member_app.command("relocate", help=msg("cli:help.member_relocate"))
def member_relocate(
    name: str, path: Path, workspace: str | None = WORKSPACE_OPTION, yes: bool = YES_OPTION
) -> None:
    """FR-018: decisions on inherited files carry over for the same file only; the others are
    excluded until kept (``rub member rescan``)."""
    locs, project = _target(workspace)
    target = path.expanduser().absolute()

    def move(c: list[manage.Confirmed]) -> manage.Done:
        return manage.relocate_member(locs, project, name, target, source="cli", confirmed=c)

    done = with_overlaps(move, yes)
    say("cli:member.relocated", name=name, path=target.resolve())
    for p in done.undecided:
        say("cli:member.relocate_undecided", path=p)
    if done.undecided:
        say("cli:member.relocate_rescan", name=name)


@member_app.command("refresh", help=msg("cli:help.member_refresh"))
def member_refresh(name: str, workspace: str | None = WORKSPACE_OPTION) -> None:
    """FR-018: the folder's signals now become the accepted baseline."""
    locs, project = _target(workspace)
    try:
        manage.refresh_member(locs, project, name, source="cli")
    except manage.ManageError as exc:
        refused(exc)
    say("cli:member.refreshed", name=name)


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
    project's locks (``service.manage``), as the board's member settings do. Giving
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
    locs, project = _target(workspace)
    try:
        new = manage.edit_member(locs, project, name, update, source="cli").workspace
    except manage.ManageError as exc:
        refused(exc)
    assert new is not None
    updated = new.member(name)
    assert updated is not None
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
    locs, project = _target(workspace)
    try:  # a member removed meanwhile has nothing to rescan
        manage.edit_members(locs, project, found, source="cli", skip_missing=True)
    except manage.ManageError as exc:
        refused(exc)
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
    names = cfg.list_workspaces(locations(), include_archived=True)  # archived ones too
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
