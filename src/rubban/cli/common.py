"""Shared CLI plumbing: exit codes, catalogue output, workspace resolution."""

from __future__ import annotations

import re
from enum import IntEnum
from pathlib import Path
from typing import NoReturn

import typer

from rubban import paths
from rubban.config import models as cfg
from rubban.messages import msg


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
    locs: paths.Locations, *, skip_unreadable: bool = False
) -> tuple[paths.Locations, list[str]]:
    """For commands that span projects: check Rubban's folders against every project's root
    and members, then create them. Returns the project names (Constitution II). With
    ``skip_unreadable`` a definition that cannot be read is left out instead of refused (its
    roots are unknown either way)."""
    names = cfg.list_workspaces(locs)
    roots: list[Path] = []
    for name in names:
        if skip_unreadable:
            try:
                roots += cfg.load_workspace(workspace_file(locs, name)).protected_roots()
            except cfg.ConfigError:
                continue
        else:
            roots += load_workspace(locs, name).protected_roots()
    try:
        return paths.prepare(locs, roots), names
    except paths.UnsafeLocationError as exc:
        fail(Exit.PRECONDITION, f"cli:errors.location.{exc.code}", path=exc.path)


def workspace_file(locs: paths.Locations, name: str) -> Path:
    return locs.workspaces / f"{name}.toml"


def resolve_workspace_name(locs: paths.Locations, name: str | None) -> str:
    if name:
        if not re.fullmatch(cfg.SLUG, name):  # never a path: "-w ../elsewhere" reads nothing
            fail(
                Exit.USAGE,
                "cli:errors.choose_workspace",
                names=", ".join(cfg.list_workspaces(locs)),
            )
        return name
    names = cfg.list_workspaces(locs)
    if len(names) == 1:
        return names[0]
    if not names:
        fail(Exit.PRECONDITION, "cli:errors.no_workspaces")
    fail(Exit.USAGE, "cli:errors.choose_workspace", names=", ".join(names))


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


WORKSPACE_OPTION = typer.Option(None, "--workspace", "-w", help=msg("cli:help.option_workspace"))
JSON_OPTION = typer.Option(False, "--json", help=msg("cli:help.option_json"))
