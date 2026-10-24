"""Readiness: what Rubban needs, checked now (012 research R8; FR-025, FR-026).

One function, :func:`readiness`, behind ``rub doctor`` and ``GET /api/v1/readiness``. It works
with no project at all (a board-only start): the project list is a parameter.

- **board**: the board's address and listening mode, from ``[listen]`` or, when the service is
  running, from the addresses it recorded binding.
- **agents**: ``claude`` and tmux found, with their version against the measured minimum.
- **terminal**: ttyd, only when ``[terminal] enabled``.
- **folders**: per active agent and the lead, whether the folder is present, missing, unreadable
  or refused by the system, and whether Claude Code has run there before.

Principle I: nothing under Claude Code's folder is opened or listed. "Seen before" only checks
that ``<claude home>/projects/<encoded folder>`` exists, the same rule as ``rub init``'s
``opened_before``. A folder Claude Code ran in was trusted at that time, so the answer carries its
source and age and is never called "trusted" (Principle V). Whatever cannot be checked is
``unknown``, never a pass. Every value is a language-neutral code (Principle XI); the board and
``rub doctor`` word them from the catalogue.
"""

from __future__ import annotations

import ipaddress
import os
import shutil
import stat
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from rubban import paths
from rubban import versioncheck as vc
from rubban.config import models as cfg
from rubban.discovery import candidates as disc
from rubban.service import runner

PROBE_TIMEOUT = 3.0  # seconds per version probe; a hung tool reads "unknown"

# Sources (codes, worded by the board and `rub doctor`).
SOURCE_SETTINGS = "settings"  # `[listen]` in the service settings
SOURCE_SERVICE = "service"  # the addresses the running service recorded binding
SOURCE_HISTORY = "claude_project_history"  # Claude Code's project history (existence only)
SOURCE_FOLDER = "filesystem"


class Result(StrEnum):
    FOUND = "found"
    TOO_OLD = "too_old"
    MISSING = "missing"
    UNKNOWN = "unknown"


class FolderState(StrEnum):
    PRESENT = "present"
    MISSING = "missing"
    UNREADABLE = "unreadable"  # the folder's own permissions do not let Rubban in
    REFUSED = "refused"  # the permissions allow it but the system said no (macOS privacy)


class Seen(StrEnum):
    YES = "yes"
    NO = "no"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Folder:
    project: str
    agent: str  # "" for the lead, as ``folder_observation``
    path: Path


Clock = Callable[[], datetime]


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _stamp(clock: Clock) -> str:
    return clock().astimezone(UTC).isoformat(timespec="seconds")


def _dotted(v: tuple[int, ...]) -> str:
    return ".".join(str(n) for n in v)


def probe_version(tool: str) -> tuple[Result, str | None]:
    """``(missing, None)`` when the tool is not on PATH, ``(unknown, None)`` when it did not
    answer in time, could not run or printed no version; else the found version text. Never
    raises. Argument list, no shell."""
    exe = shutil.which(tool)
    if exe is None:
        return Result.MISSING, None
    try:
        r = subprocess.run(  # noqa: S603 — fixed argv, no shell
            [exe, *vc.VERSION_ARGS[tool]],
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired, OSError, ValueError:
        return Result.UNKNOWN, None
    return Result.FOUND, (r.stdout or r.stderr or "").strip()


def tool_check(tool: str, clock: Clock = _utc_now) -> dict[str, Any]:
    probed, output = probe_version(tool)
    needed = vc.MINIMUMS[tool]
    line: dict[str, Any] = {
        "id": tool,
        "result": probed.value,
        "needed": _dotted(needed),
        "source": " ".join([tool, *vc.VERSION_ARGS[tool]]),
    }
    if probed is Result.FOUND:
        check = vc.evaluate(tool, output)
        if check.found is None:  # printed something that is not a version
            line["result"] = Result.UNKNOWN.value
        else:
            line["found"] = _dotted(check.found)
            line["result"] = (
                Result.FOUND if check.status is vc.Status.OK else Result.TOO_OLD
            ).value
    line["checked_at"] = _stamp(clock)
    return line


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False


def listening_mode(listen: cfg.Listen) -> str:
    """``loopback`` (this machine only), ``private`` (loopback and every private address this
    machine has) or ``addresses`` (the listed private addresses)."""
    if listen.host == cfg.PRIVATE:
        return "private"
    hosts = (listen.host,) if isinstance(listen.host, str) else listen.host
    return "loopback" if all(_is_loopback(h) for h in hosts) else "addresses"


def board_check(locs: paths.Locations, service: cfg.Service, clock: Clock) -> dict[str, Any]:
    recorded = runner.listening_url(locs)
    return {
        "id": "listen",
        "result": Result.FOUND.value,
        "mode": listening_mode(service.listen),
        "address": recorded or runner.board_url(service.listen),
        "source": SOURCE_SERVICE if recorded else SOURCE_SETTINGS,
        "checked_at": _stamp(clock),
    }


def folder_state(path: Path) -> FolderState:
    """Opens the folder (closing it at once) so a system refusal shows; reads nothing in it."""
    try:
        st = os.stat(path)
    except FileNotFoundError, NotADirectoryError:
        return FolderState.MISSING
    except PermissionError:
        return FolderState.REFUSED
    except OSError, ValueError:
        return FolderState.UNREADABLE
    if not stat.S_ISDIR(st.st_mode):
        return FolderState.MISSING
    if not os.access(path, os.R_OK | os.X_OK):
        return FolderState.UNREADABLE
    try:
        with os.scandir(path):
            pass
    except PermissionError:
        return FolderState.REFUSED
    except FileNotFoundError:
        return FolderState.MISSING
    except OSError:
        return FolderState.UNREADABLE
    return FolderState.PRESENT


def seen_before(path: Path, claude_dir: Path | None = None) -> Seen:
    """Whether Claude Code has run in ``path``: ``discovery.candidates.seen_state``, the one rule
    (``rub init``'s ``opened_before``), as a ``Seen``."""
    return Seen(disc.seen_state(path, claude_dir))


def project_folders(locs: paths.Locations, projects: Sequence[cfg.Workspace]) -> list[Folder]:
    """Every active agent's folder, then the lead's (its chosen folder, else Rubban's own)."""
    out: list[Folder] = []
    for ws in projects:
        if ws.archived_at is not None:
            continue
        out += [Folder(ws.name, m.name, m.path) for m in ws.members if m.archived_at is None]
        if ws.lead.enabled:
            out.append(Folder(ws.name, "", ws.lead.folder or locs.lead_dir(ws.name)))
    return out


def folder_line(folder: Folder, claude_dir: Path | None, clock: Clock) -> dict[str, Any]:
    state = folder_state(folder.path)
    seen = seen_before(folder.path, claude_dir)
    at = _stamp(clock)
    return {
        "project": folder.project,
        "agent": folder.agent,
        "kind": "lead" if folder.agent == "" else "agent",
        "state": state.value,
        "state_source": SOURCE_FOLDER,
        "seen_before": seen.value,
        "source": SOURCE_HISTORY,
        "observed_at": at,
        "checked_at": at,
    }


def readiness(
    locs: paths.Locations,
    service: cfg.Service,
    projects: Sequence[cfg.Workspace] = (),
    *,
    claude_dir: Path | None = None,
    clock: Clock = _utc_now,
) -> dict[str, Any]:
    """The readiness report of contracts/api.md (``GET /readiness``). ``projects`` is every
    project to look at (one for ``?project=``, none on a board-only start)."""
    checked_at = _stamp(clock)
    groups: list[dict[str, Any]] = [
        {"group": "board", "checks": [board_check(locs, service, clock)]},
        {"group": "agents", "checks": [tool_check("claude", clock), tool_check("tmux", clock)]},
    ]
    if service.terminal.enabled:
        groups.append({"group": "terminal", "checks": [tool_check("ttyd", clock)]})
    folders = [folder_line(f, claude_dir, clock) for f in project_folders(locs, projects)]
    return {"checked_at": checked_at, "groups": groups, "folders": folders}
