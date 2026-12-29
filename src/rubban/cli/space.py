"""``rub space list|add|rename|rm|move`` (002 FR-060, contracts/cli.md).

Spaces only group projects on the board; no command here changes a project or what its sessions
get. ``rm`` never deletes a project: its projects become unassigned.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import NoReturn

import typer

from rubban.cli.common import JSON_OPTION, Exit, fail, locations, ready_all, say
from rubban.cli.project import space_params
from rubban.config import models as cfg
from rubban.config import spaces
from rubban.messages import msg
from rubban.paths import Locations

HELP = {"help_option_names": ["-h", "--help"]}

space_app = typer.Typer(context_settings=HELP, no_args_is_help=True, help=msg("cli:help.space"))

_EXITS = {"space_exists": Exit.CONFLICT, "project_in_two_spaces": Exit.CONFLICT,
          "spaces_invalid": Exit.PRECONDITION}  # fmt: skip


def _refused(exc: spaces.SpacesError) -> NoReturn:
    fail(_EXITS.get(exc.code, Exit.USAGE), f"cli:space.error.{exc.code}", **space_params(exc))


def _run[T](change: Callable[[Locations], T]) -> tuple[Locations, T]:
    locs, _names = ready_all(locations())  # Rubban's folders checked against every project
    try:
        return locs, change(locs)
    except spaces.SpacesError as exc:
        _refused(exc)


@space_app.command("list", help=msg("cli:help.space_list"))
def space_list(as_json: bool = JSON_OPTION) -> None:
    locs, found = _run(spaces.load)
    view = spaces.view(found, cfg.list_workspaces(locs))
    if as_json:
        typer.echo(json.dumps(view, ensure_ascii=False, indent=2))
        return
    known = cfg.list_workspaces(locs)
    if not found:
        say("cli:space.none")
    for s in found:
        listed = [p for p in s.projects if p in known]
        missing = [p for p in s.projects if p not in known]
        projects = ", ".join(listed) or msg("cli:space.empty")
        say("cli:space.row", name=s.name, title=s.title, projects=projects)
        if missing:
            say("cli:space.missing", projects=", ".join(missing))
    placed = {p for s in found for p in s.projects}
    unassigned = [p for p in known if p not in placed]
    if unassigned:
        say("cli:space.unassigned", projects=", ".join(unassigned))


@space_app.command("add", help=msg("cli:help.space_add"))
def space_add(
    name: str = typer.Argument(..., help=msg("cli:help.arg_space")),
    title: str | None = typer.Option(None, "--title", help=msg("cli:help.option_space_title")),
) -> None:
    _locs, made = _run(lambda locs: spaces.add(locs, name, title))
    say("cli:space.added", name=made.name, title=made.title)


@space_app.command("rename", help=msg("cli:help.space_rename"))
def space_rename(
    name: str = typer.Argument(..., help=msg("cli:help.arg_space")),
    title: str = typer.Argument(..., help=msg("cli:help.arg_space_title")),
) -> None:
    _locs, changed = _run(lambda locs: spaces.update(locs, name, title=title))
    say("cli:space.renamed", name=changed.name, title=changed.title)


@space_app.command("rm", help=msg("cli:help.space_rm"))
def space_rm(name: str = typer.Argument(..., help=msg("cli:help.arg_space"))) -> None:
    _run(lambda locs: spaces.remove(locs, name))
    say("cli:space.removed", name=name)


@space_app.command("move", help=msg("cli:help.space_move"))
def space_move(
    project: str = typer.Argument(..., help=msg("cli:help.arg_project")),
    space: str | None = typer.Argument(None, help=msg("cli:help.arg_space")),
    none: bool = typer.Option(False, "--none", help=msg("cli:help.option_space_none")),
) -> None:
    if (space is None) == (not none):
        fail(Exit.USAGE, "cli:space.choose_space")

    def move(lc: Locations) -> None:
        # A removed project's name stays in its space (shown as missing); --none takes it out.
        listed = space is None and spaces.space_of(spaces.load(lc), project) is not None
        if project not in cfg.list_workspaces(lc) and not listed:
            fail(Exit.USAGE, "cli:space.unknown_project", project=project)
        spaces.move(lc, project, space)

    _run(move)
    if space is None:
        say("cli:space.moved_out", project=project)
    else:
        say("cli:space.moved", project=project, name=space)
