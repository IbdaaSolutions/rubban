"""Shared CLI plumbing: exit codes, catalogue output, workspace resolution."""

from __future__ import annotations

import re
from collections.abc import Callable
from enum import IntEnum
from pathlib import Path
from typing import NoReturn, cast

import typer

from rubban import paths
from rubban.config import models as cfg
from rubban.messages import MissingMessageError, msg
from rubban.service import manage


class Exit(IntEnum):
    """contracts/cli.md exit codes."""

    OK = 0
    FAILURE = 1
    USAGE = 2
    PRECONDITION = 3
    CONFLICT = 4
    PARTIAL = 5
    UNSUPPORTED = 6  # the installed Claude Code lacks a capability (002 FR-083)


def say(key: str, /, **params: object) -> None:
    typer.echo(msg(key, **params))


def warn(key: str, /, **params: object) -> None:
    typer.secho(msg(key, **params), fg=typer.colors.YELLOW, err=True)


def fail(code: Exit, key: str, /, **params: object) -> NoReturn:
    typer.secho(msg(key, **params), fg=typer.colors.RED, err=True)
    raise typer.Exit(int(code))


def locations(protected: list[Path] | None = None) -> paths.Locations:
    """Resolve locations WITHOUT creating anything. Folders are created only after they have
    been checked against every protected tree (source, root, members) — see ``ready``."""
    locs = paths.resolve()
    try:
        paths.check_locations(locs, protected or [])
    except paths.UnsafeLocationError as exc:
        fail(Exit.PRECONDITION, f"cli:errors.location.{exc.code}", path=exc.path)
    return locs


def ready(locs: paths.Locations, ws: cfg.Workspace) -> paths.Locations:
    """Check against the workspace's root and members, then create the folders."""
    try:
        return paths.prepare(locs, ws.protected_roots())
    except paths.UnsafeLocationError as exc:
        fail(Exit.PRECONDITION, f"cli:errors.location.{exc.code}", path=exc.path)


def ready_all(
    locs: paths.Locations,
    *,
    skip_unreadable: bool = False,
    include_archived: bool = False,
    create: bool = True,
) -> tuple[paths.Locations, list[str]]:
    """For commands that span projects: check Rubban's folders against every project's root
    and members, archived projects' too (their folders stay protected), then create them
    (only checked, never created, with ``create=False``: for commands that only read).
    Returns the project names, archived ones only with ``include_archived`` (Constitution II,
    012 FR-021). With ``skip_unreadable`` a definition that cannot be read is left out instead
    of refused (its roots are unknown either way)."""
    names = cfg.list_workspaces(locs, include_archived=include_archived)
    try:
        roots = cfg.every_protected_root(locs, skip_unreadable=skip_unreadable)
    except cfg.ConfigError as exc:
        fail(Exit.PRECONDITION, "cli:errors.config_invalid", code=exc.code, detail=exc.detail)
    try:
        if not create:
            paths.check_locations(locs, roots)
            return locs, names
        return paths.prepare(locs, roots), names
    except paths.UnsafeLocationError as exc:
        fail(Exit.PRECONDITION, f"cli:errors.location.{exc.code}", path=exc.path)


def refuse_while_resetting(locs: paths.Locations) -> None:
    """012 research R11: while a reset runs, a ``rub`` command that changes state refuses with
    the board's reason (``resetting``); its work would be stopped or deleted with the rest."""
    from rubban.store import reset  # here: it reaches the launch layer

    if reset.in_progress(locs):
        fail(Exit.PRECONDITION, "cli:manage.resetting")


def workspace_file(locs: paths.Locations, name: str) -> Path:
    return locs.workspaces / f"{name}.toml"


def resolve_workspace_name(locs: paths.Locations, name: str | None) -> str:
    if name:
        if not re.fullmatch(cfg.SLUG, name):  # never a path: "-w ../elsewhere" reads nothing
            fail(
                Exit.USAGE,
                "cli:errors.choose_workspace",
                names=msg("cli:manage.list_separator").join(cfg.list_workspaces(locs)),
            )
        return name
    names = cfg.list_workspaces(locs)
    if len(names) == 1:
        return names[0]
    if not names:
        fail(Exit.PRECONDITION, "cli:errors.no_workspaces")
    fail(
        Exit.USAGE,
        "cli:errors.choose_workspace",
        names=msg("cli:manage.list_separator").join(names),
    )


def load_workspace(locs: paths.Locations, name: str | None) -> cfg.Workspace:
    ws_name = resolve_workspace_name(locs, name)
    try:
        ws = cfg.load_workspace(workspace_file(locs, ws_name))
    except cfg.ConfigError as exc:
        fail(Exit.PRECONDITION, "cli:errors.config_invalid", code=exc.code, detail=exc.detail)
    try:
        paths.check_locations(locs, ws.protected_roots())
    except paths.UnsafeLocationError as exc:
        fail(Exit.PRECONDITION, f"cli:errors.location.{exc.code}", path=exc.path)
    return ws


def save(locs: paths.Locations, ws: cfg.Workspace) -> Path:
    try:
        return cfg.save_workspace(locs, ws)
    except paths.UnsafeLocationError as exc:
        fail(Exit.PRECONDITION, f"cli:errors.location.{exc.code}", path=exc.path)
    except cfg.ConfigError as exc:  # e.g. lead_folder_rubban (012)
        fail(Exit.PRECONDITION, "cli:errors.config_invalid", code=exc.code, detail=exc.detail)


# Refusals of ``service.manage`` that already have their own CLI wording.
_REFUSALS = {
    "unknown_member": "cli:errors.unknown_member",
    "path_missing": "cli:errors.path_missing",
    "path_taken": "cli:member.path_taken",
    "no_agents": "cli:member.last_member",
    "prefix_taken": "cli:conv.refused.prefix_taken",
}


# Refusal parameters that name participants: the lead is named in the reader's words.
_PARTICIPANTS = frozenset({"name", "sessions"})


def _participant(value: object) -> object:
    """The lead's protocol name (``manage.LEAD``) as the catalogue words it; members as is (no
    member may be called that, so nothing else is renamed)."""
    return msg("cli:conv.lead") if value == manage.LEAD else value


def _item(value: object) -> str:
    """One entry of a refusal's list: a thread by its ref (else its id or window), or as is."""
    if isinstance(value, dict):
        fields = cast(dict[str, object], value)
        return str(fields.get("ref") or fields.get("conversation") or fields.get("window"))
    return str(value)


def _param(key: str, value: object) -> str | int:
    if key in _PARTICIPANTS:
        value = (
            [_participant(v) for v in cast(list[object], value)]
            if isinstance(value, list)
            else _participant(value)
        )
    if isinstance(value, str | int):
        return value
    if isinstance(value, list):
        return msg("cli:manage.list_separator").join(_item(v) for v in cast(list[object], value))
    return str(value)


def refused(exc: manage.ManageError) -> NoReturn:
    """A refusal of ``service.manage`` as the CLI's normal error output and exit code
    (contracts/cli.md). A code with no wording of its own yet (``cli:manage.<code>``) is shown
    by its code, language-neutral, through ``config_invalid``."""
    params = {k: _param(k, v) for k, v in exc.params.items()}
    code = Exit(exc.exit_code)
    if exc.code == "unsafe_location":
        fail(code, f"cli:errors.location.{params.get('reason')}", path=params.get("path", ""))
    key = _REFUSALS.get(exc.code, f"cli:manage.{exc.code}")
    try:
        text = msg(key, **params)
    except MissingMessageError:
        detail = params.get("detail") or params.get("name") or params.get("path") or ""
        fail(code, "cli:errors.config_invalid", code=exc.code, detail=detail)
    typer.secho(text, fg=typer.colors.RED, err=True)
    raise typer.Exit(int(code))


# --- overlaps with a lead's folder (012 FR-037, FR-038) -----------------------------------------


def confirmed_overlaps(exc: manage.ManageError, yes: bool) -> list[manage.Confirmed]:
    """``overlap_unconfirmed`` (FR-037, FR-038): each overlap told, then confirmed by the user
    (``--yes`` for scripts); the confirmations to send again. Cancelled: exit 4."""
    items = cast(list[dict[str, str]], exc.params.get("overlaps") or [])
    for o in items:
        warn("cli:lead.overlap", subject=_who(o.get("subject", "")), project=o.get("project", ""),
             agent=_who(o.get("agent", "")), path=o.get("path", ""),
             kind=msg(f"cli:lead.overlap_kind.{o.get('kind', 'equal')}"))  # fmt: skip
    if not yes and not typer.confirm(msg("cli:lead.overlap_confirm"), default=False):
        fail(Exit.CONFLICT, "cli:lead.overlap_cancelled")
    return [manage.Confirmed(o["subject"], o["subject_path"], o["project"], o["agent"],
                             o["path"]) for o in items]  # fmt: skip


def _who(name: str) -> str:
    return msg("cli:conv.lead") if name in (manage.LEAD, cfg.LEAD_PARTICIPANT) else name


def with_overlaps[T](work: Callable[[list[manage.Confirmed]], T], yes: bool) -> T:
    """Run a change; on ``overlap_unconfirmed`` ask, then run it once more confirmed."""
    try:
        return work([])
    except manage.ManageError as exc:
        if exc.code != "overlap_unconfirmed":
            refused(exc)
        confirmed = confirmed_overlaps(exc, yes)
    try:
        return work(confirmed)
    except manage.ManageError as exc:
        refused(exc)


WORKSPACE_OPTION = typer.Option(None, "--workspace", "-w", help=msg("cli:help.option_workspace"))
JSON_OPTION = typer.Option(False, "--json", help=msg("cli:help.option_json"))
