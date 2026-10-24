"""``rub folders add|rm|list``: the folders Rubban may scan (012 FR-004, research R7).

The same rules as the board's ``/scan-folders`` routes, through the same ``service.manage``
functions; each change is recorded as made from the CLI. A path is taken as the shell gives it
(``~`` expanded, relative to the current folder) and stored resolved.
"""

from __future__ import annotations

import json
from pathlib import Path

import typer

from rubban import paths
from rubban.cli.common import JSON_OPTION, Exit, fail, ready_all, refused, say
from rubban.messages import msg
from rubban.service import manage

HELP = {"help_option_names": ["-h", "--help"]}

folders_app = typer.Typer(context_settings=HELP, no_args_is_help=True, help=msg("cli:help.folders"))


def _locations() -> paths.Locations:
    """Scan folders are host-wide: Rubban's folders are checked against every project's root
    and members before anything is created (Constitution II), as for ``rub user``."""
    return ready_all(paths.resolve())[0]


def _absolute(path: Path) -> Path:
    path = path.expanduser()
    return path if path.is_absolute() else Path.cwd() / path


@folders_app.command("add", help=msg("cli:help.folders_add"))
def folders_add(path: Path = typer.Argument(..., help=msg("cli:help.arg_folder"))) -> None:
    try:
        stored = manage.add_scan_folder(_locations(), _absolute(path), source="cli")
    except manage.ManageError as exc:
        if exc.code == "refused_by_system" and not exc.params.get("hint_app"):
            fail(Exit(exc.exit_code), "cli:folders.refused_no_app", path=exc.params.get("path"))
        refused(exc)
    say("cli:folders.added", path=stored)


@folders_app.command("rm", help=msg("cli:help.folders_rm"))
def folders_rm(path: Path = typer.Argument(..., help=msg("cli:help.arg_folder"))) -> None:
    try:
        stored = manage.remove_scan_folder(_locations(), str(_absolute(path)), source="cli")
    except manage.ManageError as exc:
        refused(exc)
    say("cli:folders.removed", path=stored)


@folders_app.command("list", help=msg("cli:help.folders_list"))
def folders_list(as_json: bool = JSON_OPTION) -> None:
    found = manage.scan_folders(_locations())
    if as_json:
        rows = [{"path": f.path, "added_at": f.added_at, "source": f.source} for f in found]
        typer.echo(json.dumps({"folders": rows}))
        return
    if not found:
        say("cli:folders.none")
        return
    for f in found:
        say(f"cli:folders.item_{f.source}", path=f.path, at=f.added_at)
