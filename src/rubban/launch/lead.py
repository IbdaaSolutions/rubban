"""The lead session (FR-012, FR-012a; research R10).

The lead runs in a Rubban-owned folder (``<state>/workspaces/<ws>/lead``) whose CLAUDE.md is the
roster: member names, roles and paths, and how to use native messaging. It loads no member's
instruction files (Constitution III). The roster text is model-facing instructions, kept as an
English template asset rather than UI catalogue text.
"""

from __future__ import annotations

import re
import shlex
import shutil
import sqlite3
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Literal

from rubban import paths
from rubban.config import brief
from rubban.config import models as cfg
from rubban.launch import argv as argv_mod
from rubban.store import repo

_PLACEHOLDER = re.compile(r"\{\{(workspace|members|brief|plan)\}\}")
_TICKET = re.compile(r"\{\{(ref|address|title)\}\}")
_TICKET_LEAD = re.compile(r"\{\{(ref|roster|rub)\}\}")

LEAD = argv_mod.LEAD_NAME


def lead_dir(locs: paths.Locations, workspace: str) -> Path:
    return locs.lead_dir(workspace)


def _asset(name: str) -> str:
    return resources.files("rubban.launch").joinpath(name).read_text("utf-8")


BRIEF_COPY = "brief.md"  # the brief's instructions, imported by the roster (``@brief.md``)


def roster(
    ws: cfg.Workspace,
    plan_members: Sequence[str] = (),
    brief_given: brief.Delivered | None = None,
) -> str:
    """``plan_members``: the member plan conversations that belong to this lead plan
    conversation (FR-041); ``brief_given``: the project brief this launch gets (FR-051). Each
    section is left out when there is nothing for it."""
    lines = [f"- **{m.name}** — {m.role or '-'}\n  Folder: `{m.path}`" for m in ws.members]
    plan = ""
    if plan_members:
        names = "\n".join(f"- **{name}**" for name in plan_members)
        plan = _asset("lead_plan_template.md").replace("{{plan_members}}", names)
    brief_section = ""
    if brief_given is not None:
        docs = ""
        if brief_given.docs is not None:
            docs = f"\nIts reference documents are in `{brief_given.docs}`.\n"
        brief_section = (
            _asset("lead_brief_template.md")
            .replace("{{revision}}", str(brief_given.revision))
            .replace("{{import}}", f"@{BRIEF_COPY}\n" if brief_given.text else "")
            .replace("{{docs}}", docs)
        )
    # One pass: text put in (a member's role, the brief) is never read for further placeholders.
    values = {"workspace": ws.name, "members": "\n".join(lines), "brief": brief_section,
              "plan": plan}  # fmt: skip
    return _PLACEHOLDER.sub(lambda m: values[m[1]], _asset("lead_template.md"))


def write_folder(
    locs: paths.Locations,
    ws: cfg.Workspace,
    plan_members: Sequence[str] = (),
    brief_given: brief.Delivered | None = None,
) -> Path:
    """The lead's own folder: its roster and, when there is one, a copy of the brief it imports
    (a relative import, so a state path with spaces still works). The copy is written from the
    verified bytes, never read back from a folder a session could change."""
    folder = lead_dir(locs, ws.name)
    if brief_given is not None and brief_given.text:
        paths.write_private_file(folder / BRIEF_COPY, brief_given.text)
    else:
        (folder / BRIEF_COPY).unlink(missing_ok=True)
    text = roster(ws, plan_members, brief_given)
    paths.write_private_file(folder / "CLAUDE.md", text.encode("utf-8"))
    return folder


def start(
    locs: paths.Locations,
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    origin: str = "cli",
    resume: str | None = None,
    bootstrap: bool = False,
) -> LeadStart:
    """Start (or keep) the lead's conversation, or resume the conversation ``resume``. The
    outcome is a key under ``cli:up.lead.`` (a refusal keeps its code: "failed:<code>"); for
    ``folder_held`` the detail names the holding conversation (Codex review E3)."""
    from rubban.launch import conversation as conv  # it uses this module's folder helpers

    if conv.running_in_window(conn, ws, None) is not None:
        return LeadStart("running")
    try:
        if resume is not None:
            conv.resume(locs, conn, ws, resume, origin=origin)
        else:
            conv.start(locs, conn, ws, member=None, origin=origin, bootstrap=bootstrap)
    except conv.LaunchRefusedError as exc:
        if exc.code == "name_clash":
            return LeadStart("clash")
        holder = exc.params.get("conversation")
        if exc.code == "folder_held" and isinstance(holder, str):
            c = repo.get_conversation(conn, holder)
            project = c.workspace if c is not None else None
            return LeadStart("folder_held", {"conversation": holder, "project": project})
        return LeadStart(f"failed:{exc.code}")
    return LeadStart("resumed" if resume is not None else "started")


@dataclass(frozen=True)
class TicketPrompt:
    """What one ticketed launch is told about its conversation (011 contracts/
    session-instructions.md). ``roster``: (address, member) of the other agents, for a lead."""

    ref: str
    address: str
    starting: bool  # the ticket's first thread: it proposes the title
    lead: bool
    roster: Sequence[tuple[str, str]] = ()
    rub: str = ""


def ticket_text(p: TicketPrompt) -> str:
    """The ticket section of a launch's appended system prompt (English, model-facing, as the
    roster is). Values put in are never read for further placeholders."""
    title = _asset("ticket_title_template.md") if p.starting else ""
    text = _TICKET.sub(lambda m: {"ref": p.ref, "address": p.address, "title": title}[m[1]],
                       _asset("ticket_template.md"))  # fmt: skip
    if p.lead:
        lines = "\n".join(f"- `{a}` — {m}" for a, m in p.roster) or "- (none yet)"
        values = {"ref": p.ref, "roster": lines, "rub": p.rub}
        text += _TICKET_LEAD.sub(lambda m: values[m[1]], _asset("ticket_lead_template.md"))
    return text


def rub_command() -> str:
    """How a session runs ``rub`` on this host, shell-quoted: the ``rub`` beside the running
    Python (a tool install), else the one on PATH, else this Python's module. Filled in at
    launch only, never written into the repository (Constitution X)."""
    beside = Path(sys.executable).parent / "rub"
    if beside.is_file():
        return shlex.quote(str(beside))
    found = shutil.which("rub")
    if found:
        return shlex.quote(found)
    return f"{shlex.quote(sys.executable)} -m rubban.cli"


def write_prompt(
    locs: paths.Locations, workspace: str, launch_id: str, ticket: TicketPrompt,
    brief_text: bytes | None,
) -> Path:  # fmt: skip
    """One launch's appended system prompt (Claude Code applies only the last
    ``--append-system-prompt-file`` it is given, MEASURED 2026-10-22): the brief's instructions
    when it gets them, then its ticket section. Owner-only, beside its settings file."""
    body = (brief_text + b"\n\n" if brief_text else b"") + ticket_text(ticket).encode("utf-8")
    target = locs.workspace_state(workspace) / "launch" / f"{launch_id}.prompt.md"
    paths.write_private_file(target, body)
    return target


@dataclass(frozen=True)
class LeadStart:
    outcome: str
    detail: dict[str, object] = field(default_factory=dict[str, object])


# Every outcome key the lead's start can report (the catalogue test reads this list).
LEAD_OUTCOMES = ("started", "running", "resumed", "started_new", "skipped", "clash",
                 "folder_held", "failed")  # fmt: skip


def stop(
    conn: sqlite3.Connection,
    ws: cfg.Workspace,
    locs: paths.Locations | None = None,
    origin: Literal["cli", "board"] = "cli",
) -> bool:
    """End the lead's sessions as a project stop does: its conversation is stopped, with a
    lifecycle event, and its folder released (Codex review E1). ``origin`` is the surface that
    asked (``cli`` or ``board``), recorded as who stopped it."""
    from rubban.launch import project as project_mod  # it imports this module

    result = project_mod.ProjectStop()
    project_mod.stop_sessions(conn, ws.name, LEAD, origin, locs, result)
    return bool(result.killed)
