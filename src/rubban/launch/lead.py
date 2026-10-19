"""The lead session (FR-012, FR-012a; research R10).

The lead runs in a Rubban-owned folder (``<state>/workspaces/<ws>/lead``) whose CLAUDE.md is the
roster: member names, roles and paths, and how to use native messaging. It loads no member's
instruction files (Constitution III). The roster text is model-facing instructions, kept as an
English template asset rather than UI catalogue text.
"""

from __future__ import annotations

import sqlite3
from importlib import resources
from pathlib import Path

from rubban import paths
from rubban.config import models as cfg
from rubban.launch import argv as argv_mod
from rubban.launch import settings, tmux
from rubban.store import repo

LEAD = argv_mod.LEAD_NAME


def lead_dir(locs: paths.Locations, workspace: str) -> Path:
    return locs.workspace_state(workspace) / "lead"


def roster(ws: cfg.Workspace) -> str:
    template = resources.files("rubban.launch").joinpath("lead_template.md").read_text("utf-8")
    lines = [f"- **{m.name}** — {m.role or '-'}\n  Folder: `{m.path}`" for m in ws.members]
    return template.replace("{{workspace}}", ws.name).replace("{{members}}", "\n".join(lines))


def write_folder(locs: paths.Locations, ws: cfg.Workspace) -> Path:
    folder = lead_dir(locs, ws.name)
    paths.write_private_file(folder / "CLAUDE.md", roster(ws).encode("utf-8"))
    return folder


def start(locs: paths.Locations, conn: sqlite3.Connection, ws: cfg.Workspace) -> str:
    """Start the lead (or keep it). Returns an outcome key under ``cli:up.lead.``."""
    name = tmux.session_name(ws.name, LEAD)
    existing = tmux.find(name)
    if existing is not None and not existing.owned:
        return "clash"
    if existing is not None and tmux.claude_dead(name):
        tmux.kill_session(name, ws.name)  # the lead exited: restart it rather than report "running"
        existing = None
    folder = write_folder(locs, ws)
    settings_file = locs.workspace_state(ws.name) / "launch" / f"{LEAD}.settings.json"
    argv = argv_mod.build(name=LEAD, settings_file=settings_file, model=ws.lead.model)
    outcome = "running"
    token_hash: str | None = None  # unknown for a lead that was already running
    if existing is None:
        token = settings.new_token()  # a new process gets a new hook secret
        token_hash = settings.token_hash(token)
        settings.write(locs, workspace=ws.name, member=LEAD, excludes=[], token=token)
        old = repo.find_session_launch(conn, ws.name, None, "lead_session")
        if old is not None:
            repo.end_launch(conn, old.id)  # its process is gone; never carry its state over
        tmux.create_session(
            name=name, workspace=ws.name, member=LEAD, cwd=folder,
            window=tmux.CLAUDE_WINDOW, argv=argv,
        )  # fmt: skip
        outcome = "started"
    if repo.find_session_launch(conn, ws.name, None, "lead_session") is None:
        repo.record_launch(
            conn, workspace=ws.name, member=None, kind="lead_session", tmux_session=name,
            tmux_window=tmux.CLAUDE_WINDOW, argv=argv, settings_path=str(settings_file),
            cwd=str(folder), hook_token_hash=token_hash,
        )  # fmt: skip
    return outcome


def stop(conn: sqlite3.Connection, ws: cfg.Workspace) -> bool:
    stopped = tmux.kill_session(tmux.session_name(ws.name, LEAD), ws.name)
    launch = repo.find_session_launch(conn, ws.name, None, "lead_session")
    if launch is not None:
        repo.end_launch(conn, launch.id)
    return stopped
