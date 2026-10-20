"""``rub brief show|edit|add-doc|rm-doc`` (002 FR-050, contracts/cli.md).

The brief is edited in Rubban's own config; every change becomes a new revision with an
immutable snapshot (``config/brief.py``). ``edit`` opens ``$VISUAL`` or ``$EDITOR`` on a private
working copy in Rubban's state, never on the brief itself, and saves it only if nobody saved the
brief meanwhile.
"""

from __future__ import annotations

import json
import os
import shlex
import sqlite3
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import NoReturn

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
    say,
)
from rubban.config import brief
from rubban.messages import msg
from rubban.store import db

HELP = {"help_option_names": ["-h", "--help"]}

brief_app = typer.Typer(context_settings=HELP, no_args_is_help=True, help=msg("cli:help.brief"))

_EXITS = {"stale_revision": Exit.CONFLICT, "too_many_docs": Exit.CONFLICT,
          "symlink": Exit.PRECONDITION}  # fmt: skip


def _open(workspace: str | None) -> tuple[paths.Locations, sqlite3.Connection, str]:
    locs = locations()
    ws = load_workspace(locs, workspace)
    locs = ready(locs, ws)  # Rubban's folders are checked against the root and members first
    return locs, db.connect(locs.database), ws.name


def _refused(exc: brief.BriefError) -> NoReturn:
    params = {"name": "", "max": brief.MAX_INSTRUCTIONS, "revision": ""} | dict(exc.params)
    fail(_EXITS.get(exc.code, Exit.USAGE), f"cli:brief.error.{exc.code}", **params)


Change = Callable[[paths.Locations, sqlite3.Connection, str], int]


def _change(workspace: str | None, run: Change) -> None:
    locs, conn, name = _open(workspace)
    try:
        revision = run(locs, conn, name)
    except brief.BriefError as exc:
        _refused(exc)
    finally:
        conn.close()
    say("cli:brief.saved", name=name, revision=revision)


@brief_app.command("show", help=msg("cli:help.brief_show"))
def brief_show(workspace: str | None = WORKSPACE_OPTION, as_json: bool = JSON_OPTION) -> None:
    locs, conn, name = _open(workspace)
    try:
        b = brief.read(locs, conn, name)
    except brief.BriefError as exc:
        _refused(exc)
    finally:
        conn.close()
    if as_json:
        out = {
            "project": name, "revision": b.revision, "instructions": b.instructions,
            "docs": [{"name": d.name, "size": d.size} for d in b.docs],
            "updated_at": b.updated_at,
        }  # fmt: skip
        typer.echo(json.dumps(out, ensure_ascii=False, indent=2))
        return
    if b.revision is None:
        say("cli:brief.none", name=name)
        return
    say("cli:brief.header", name=name, revision=b.revision, at=b.updated_at or "-")
    typer.echo(b.instructions if b.instructions else msg("cli:brief.no_instructions"))
    say("cli:brief.docs_header", count=len(b.docs))
    for d in b.docs:
        say("cli:brief.doc", name=d.name, size=d.size)


def _editor() -> list[str]:
    command = os.environ.get("VISUAL") or os.environ.get("EDITOR")
    if not command:
        fail(Exit.PRECONDITION, "cli:brief.no_editor")
    return shlex.split(command)


@brief_app.command("edit", help=msg("cli:help.brief_edit"))
def brief_edit(
    workspace: str | None = WORKSPACE_OPTION,
    source: str | None = typer.Option(
        None, "--from", metavar="FILE", help=msg("cli:help.option_brief_from")
    ),
) -> None:
    locs, conn, name = _open(workspace)
    try:
        current = brief.read(locs, conn, name)
    except brief.BriefError as exc:
        conn.close()
        _refused(exc)
    if source == "-":
        text = sys.stdin.read()
    elif source is not None:
        try:
            text = Path(source).expanduser().read_text("utf-8")
        except OSError, UnicodeDecodeError:
            conn.close()
            fail(Exit.USAGE, "cli:brief.unreadable", path=source)
    else:
        text = _edit_in_editor(locs, current.instructions)
    if text == current.instructions:
        conn.close()
        say("cli:brief.unchanged")
        return
    try:
        revision = brief.save_instructions(locs, conn, name, text, base_revision=current.revision)
    except brief.BriefError as exc:
        _refused(exc)
    finally:
        conn.close()
    say("cli:brief.saved", name=name, revision=revision)


def _edit_in_editor(locs: paths.Locations, text: str) -> str:
    """A private working copy in Rubban's state, removed afterwards."""
    folder = paths.ensure_private_dir(locs.state / "tmp")
    fd, tmp = tempfile.mkstemp(dir=folder, prefix="brief-", suffix=".md")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        try:
            done = subprocess.run([*_editor(), tmp], check=False)  # noqa: S603 - the user's editor
        except OSError:
            fail(Exit.PRECONDITION, "cli:brief.no_editor")
        if done.returncode != 0:
            fail(Exit.FAILURE, "cli:brief.editor_failed", code=done.returncode)
        try:
            return Path(tmp).read_text("utf-8")
        except UnicodeDecodeError:
            fail(Exit.USAGE, "cli:brief.unreadable", path=tmp)
    finally:
        Path(tmp).unlink(missing_ok=True)


@brief_app.command("add-doc", help=msg("cli:help.brief_add_doc"))
def brief_add_doc(
    path: Path = typer.Argument(..., help=msg("cli:help.arg_brief_doc")),
    workspace: str | None = WORKSPACE_OPTION,
    name: str | None = typer.Option(None, "--name", help=msg("cli:help.option_brief_doc_name")),
) -> None:
    source = path.expanduser()
    if not source.is_file():
        fail(Exit.USAGE, "cli:brief.unreadable", path=path)
    if source.stat().st_size > brief.MAX_DOCS_BYTES:
        _refused(brief.BriefError("docs_too_large"))
    data = source.read_bytes()  # only the bytes are kept, never where they came from
    target = name or source.name

    def run(locs: paths.Locations, conn: sqlite3.Connection, ws: str) -> int:
        return brief.add_doc(locs, conn, ws, target, data)

    _change(workspace, run)


@brief_app.command("rm-doc", help=msg("cli:help.brief_rm_doc"))
def brief_rm_doc(
    name: str = typer.Argument(..., help=msg("cli:help.arg_brief_doc_name")),
    workspace: str | None = WORKSPACE_OPTION,
) -> None:
    def run(locs: paths.Locations, conn: sqlite3.Connection, ws: str) -> int:
        return brief.remove_doc(locs, conn, ws, name)

    _change(workspace, run)
