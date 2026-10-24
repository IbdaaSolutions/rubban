"""``rub doctor``, ``rub purge-removed`` and ``rub reset`` (012 FR-025, FR-031 to FR-034).

``rub doctor`` is the board's readiness check (``service.readiness``) on the host: it reports and
never gates (exit 0). Its JSON is the readiness report itself, codes only (Principle XI); the
text wording comes from the catalogue, one key per code.

``rub purge-removed`` and ``rub reset`` ask for the typed confirmation word only: running as the
host user is the authority, as for ``rub user add`` (FR-033). Neither touches an agent's or a
lead's chosen folder (FR-034, Principle II): they delete inside Rubban's own folders only.
"""

from __future__ import annotations

import contextlib
import json
import unicodedata
from typing import Any, cast

import typer

from rubban import paths
from rubban.cli.common import (
    Exit,
    fail,
    locations,
    ready_all,
    refuse_while_resetting,
    refused,
    resolve_workspace_name,
    say,
    workspace_file,
)
from rubban.config import models as cfg
from rubban.launch import lock
from rubban.messages import msg
from rubban.service import manage
from rubban.service import runner as runner_mod
from rubban.store import db
from rubban.store import reset as reset_mod

# --- rub doctor ----------------------------------------------------------------------------------


def _projects(locs: paths.Locations, workspace: str | None) -> list[cfg.Workspace]:
    names = [resolve_workspace_name(locs, workspace)] if workspace else cfg.list_workspaces(locs)
    out: list[cfg.Workspace] = []
    for name in names:
        try:
            out.append(cfg.load_workspace(workspace_file(locs, name)))
        except cfg.ConfigError as exc:
            if workspace:
                fail(Exit.PRECONDITION, "cli:errors.config_invalid", code=exc.code,
                     detail=exc.detail)  # fmt: skip
    return out


def _service(locs: paths.Locations) -> cfg.Service:
    try:
        return cfg.load_service(locs.service_config)
    except cfg.ConfigError as exc:
        fail(Exit.PRECONDITION, "cli:errors.config_invalid", code=exc.code, detail=exc.detail)


def _check_line(check: dict[str, Any]) -> str:
    if check["id"] == "listen":
        return msg("cli:doctor.listen", address=check["address"],
                   mode=msg(f"cli:doctor.mode.{check['mode']}"),
                   source=msg(f"cli:doctor.source.{check['source']}"),
                   at=check["checked_at"])  # fmt: skip
    return msg(f"cli:doctor.tool.{check['result']}", tool=check["id"],
               found=check.get("found", ""), needed=check.get("needed", ""),
               source=check["source"], at=check["checked_at"])  # fmt: skip


def _folder_line(f: dict[str, Any]) -> str:
    who = msg("cli:conv.lead") if f["kind"] == "lead" else f["agent"]
    return msg("cli:doctor.folder", project=f["project"], agent=who,
               state=msg(f"cli:doctor.state.{f['state']}"),
               seen=msg(f"cli:doctor.seen.{f['seen_before']}"),
               source=msg(f"cli:doctor.source.{f['source']}"),
               at=f["checked_at"])  # fmt: skip


def doctor(workspace: str | None, as_json: bool) -> None:
    from rubban.service import readiness  # here: it reaches the service runner

    locs, _names = ready_all(locations(), skip_unreadable=True, create=False)
    report = readiness.readiness(locs, _service(locs), _projects(locs, workspace))
    if as_json:
        typer.echo(json.dumps(report))
        return
    say("cli:doctor.checked_at", at=report["checked_at"])
    for group in cast(list[dict[str, Any]], report["groups"]):
        say(f"cli:doctor.group.{group['group']}")
        for check in cast(list[dict[str, Any]], group["checks"]):
            typer.echo(_check_line(check))
    folders = cast(list[dict[str, Any]], report["folders"])
    say("cli:doctor.group.folders")
    if not folders:
        say("cli:doctor.no_folders")
    for f in folders:
        typer.echo(_folder_line(f))


# --- the typed word ------------------------------------------------------------------------------


def _confirmed(explain: str) -> None:
    """What will and will not be deleted, then the word typed exactly; anything else: exit 4,
    nothing deleted."""
    word = msg("cli:danger.confirm_word")
    say(explain)
    typed = typer.prompt(msg("cli:danger.type_word", word=word), default="", show_default=False)
    if unicodedata.normalize("NFC", typed).strip() != unicodedata.normalize("NFC", word):
        fail(Exit.CONFLICT, "cli:danger.not_confirmed")


# --- rub purge-removed ---------------------------------------------------------------------------


def purge_removed() -> None:
    locs, _names = ready_all(locations(), skip_unreadable=True, include_archived=True)
    refuse_while_resetting(locs)
    _confirmed("cli:danger.purge_explain")
    try:
        with manage.barrier(locs):
            conn = db.connect(locs.database)
            try:
                deleted = reset_mod.purge(conn, locs).counts()
            finally:
                conn.close()
    except manage.ManageError as exc:
        refused(exc)
    say("cli:danger.purged", **deleted)


# --- rub reset -----------------------------------------------------------------------------------


def reset() -> None:
    """R11 on the host: the board stops first (as ``rub down --board``) and stays stopped; then
    the same reset the board runs, in this process. ``rub up`` then starts at first start."""
    locs, _names = ready_all(locations(), skip_unreadable=True, include_archived=True)
    refuse_while_resetting(locs)
    _confirmed("cli:danger.reset_explain")
    # The service lock is held from the stop to the end of the reset, so a ``rub up`` meanwhile
    # waits instead of starting the board again in between (it starts at first start after).
    with lock.service(locs):
        runner_mod.stop(locs)
        if runner_mod.running_pid(locs) is not None:
            fail(Exit.PARTIAL, "cli:down.service_still_running")
        conn = db.connect(locs.database)
        try:
            reset_mod.run(conn, locs, by=None, origin="cli")
        except reset_mod.ResetBlockedError as exc:
            if exc.unknown:
                fail(Exit.CONFLICT, "cli:danger.reset_unknown")
            fail(Exit.CONFLICT, "cli:danger.reset_blocked",
                 sessions=msg("cli:manage.list_separator").join(exc.sessions))  # fmt: skip
        except reset_mod.ResetBusyError:
            fail(Exit.PRECONDITION, "cli:manage.resetting")
        finally:
            with contextlib.suppress(Exception):
                conn.close()
    say("cli:danger.reset_done", kept=msg("cli:manage.list_separator").join(reset_mod.KEPT))
