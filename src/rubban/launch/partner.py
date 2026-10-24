"""The partner shell: the owner's own login shell in a member's folder (007 research W6, W9.3,
W9.4).

One per member, in its own tmux session ``rub_<ws>_<member>_partner``, never a window of the
member's session, so stopping or restarting the member never touches it. Every partner session
lives on tmux's partner server (``tmux.partner_server``), never the main one, so no client of a
member's session can switch to it (007 review P1); every tmux call here goes there. It is
reached only through the web terminal, behind the board's sign-in, while ``[terminal] enabled``
and the project's partner tool are both on. Rubban starts it and ends it, and never types into
it: what the owner runs there is theirs (SC-003 covers Rubban's own writes).
"""

from __future__ import annotations

import contextlib
import os
import pwd
import sqlite3
from dataclasses import dataclass

from rubban import paths
from rubban.config import models as cfg
from rubban.launch import conversation as conv
from rubban.launch import tmux
from rubban.store import repo

KIND = "partner_shell"
WINDOW = "shell"
SUFFIX = "_partner"  # slugs hold no "_": never a member's own session name or lock


class PartnerError(RuntimeError):
    """A partner shell that cannot be opened, with a stable code (missing_path, no_shell,
    name_clash, and the launch guard's: agent_archived, agent_removed, project_archived,
    resetting, not_found)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Opened:
    card: str  # the launch id the terminal route serves
    reused: bool


def session_name(workspace: str, member: str) -> str:
    return tmux.session_name(workspace, member) + SUFFIX


def shell() -> str | None:
    """The owner's login shell: ``$SHELL``, else the account's shell; an absolute path to an
    executable, or None."""
    found: list[str] = [os.environ.get("SHELL", "")]
    with contextlib.suppress(KeyError, OSError):
        found.append(pwd.getpwuid(os.getuid()).pw_shell)
    return next((s for s in found if s and os.path.isabs(s) and os.access(s, os.X_OK)), None)


def live_launch(conn: sqlite3.Connection, workspace: str, member: str) -> repo.Launch | None:
    return next(
        (lch for lch in repo.active_launches(conn, workspace)
         if lch.kind == KIND and lch.member == member),
        None,
    )  # fmt: skip


def open_shell(
    locs: paths.Locations, conn: sqlite3.Connection, ws: cfg.Workspace, member: cfg.Member
) -> Opened:
    """The member's partner shell, reused while its shell runs, else started afresh: a dead
    pane (the shell exited) is replaced. Under a creation lock of its own, so two opens never
    start two (WorkspaceLockedError past the wait). The caller checked the switches.

    A launch like any other (012 FR-015, research R9): under the launch guard, with the project
    file read again inside it, so an archived or removed agent, an archived project or a reset
    under way refuses it (``agent_archived``, ``agent_removed``, ``project_archived``,
    ``resetting``)."""
    if not member.path.is_dir():
        raise PartnerError("missing_path")
    try:
        with conv.launch_guard(locs, ws.name, member.name + SUFFIX):
            # The member as the project file says now (012 review ERROR-1): its folder there.
            fresh = conv.fresh_workspace(locs, ws, member.name)
            current = fresh.member(member.name)
            assert current is not None  # require_active found it
            if not current.path.is_dir():
                raise PartnerError("missing_path")
            return _open_locked(conn, fresh, current)
    except conv.LaunchRefusedError as exc:
        raise PartnerError(exc.code) from exc


def _open_locked(conn: sqlite3.Connection, ws: cfg.Workspace, member: cfg.Member) -> Opened:
    with tmux.partner_server():
        name = session_name(ws.name, member.name)
        found = tmux.find(name)
        if found is not None and (found.workspace, found.member) != (ws.name, member.name):
            raise PartnerError("name_clash")  # never adopt or kill someone else's session
        current = live_launch(conn, ws.name, member.name)
        alive = found is not None and any(
            w.name == WINDOW and not w.dead for w in tmux.windows(name)
        )
        if current is not None and alive and current.tmux_session == name:
            return Opened(current.id, reused=True)
        if current is not None:
            repo.end_launch(conn, current.id)
        if found is not None:
            tmux.kill_session(name, ws.name)  # its shell exited, or no launch describes it
        argv = shell()
        if argv is None:
            raise PartnerError("no_shell")
        cmd = [argv, "-l"]
        tmux.create_session(name=name, workspace=ws.name, member=member.name, cwd=member.path,
                            window=WINDOW, argv=cmd)  # fmt: skip
        lid = repo.record_launch(
            conn, workspace=ws.name, member=member.name, kind=KIND, tmux_session=name,
            tmux_window=WINDOW, argv=cmd, settings_path=None, cwd=str(member.path),
            board_origin=True,
        )  # fmt: skip
        return Opened(lid, reused=False)


def kill(launch: repo.Launch) -> None:
    """End a partner launch's tmux session (only one Rubban started for its project). tmux
    only: the caller ends the launch record, on its own connection."""
    if launch.kind == KIND:
        with tmux.partner_server():
            tmux.kill_session(launch.tmux_session, launch.workspace)


def windows(launch: repo.Launch) -> list[tmux.Window]:
    """A partner launch's windows, read on the partner server (TmuxError when unreadable)."""
    with tmux.partner_server():
        return tmux.windows(launch.tmux_session)


def view_argv(launch: repo.Launch) -> list[str]:
    """The web terminal's viewer of a partner launch, a client of the partner server only."""
    with tmux.partner_server():
        return tmux.view_argv(launch.tmux_session, launch.tmux_window)


def gone(launch: repo.Launch, windows: list[tmux.Window]) -> bool:
    """Its shell is no longer there: the session or window is gone, or the shell exited."""
    w = next((w for w in windows if w.name == launch.tmux_window), None)
    return w is None or w.dead


def unwanted(ws: cfg.Workspace | None, launch: repo.Launch) -> bool:
    """A partner launch that must end: its tool is off or its member was removed from config.
    A project whose config cannot be read keeps it (None): never a guess that ends a shell."""
    if ws is None:
        return False
    return not ws.board.tools.on("partner") or ws.member(launch.member or "") is None
