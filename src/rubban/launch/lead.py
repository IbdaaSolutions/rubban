"""The lead session (FR-012, FR-012a; research R10; 012 research R2, R6).

The lead runs in Rubban's own folder (``<state>/workspaces/<ws>/lead``) or, when the owner chose
one (``[lead] folder``), in that folder. Either way Rubban writes nothing in it: the roster
(member names, roles and paths, how to use native messaging), the project brief (inlined) and
the conversation's own section go into the launch's one appended prompt file, in Rubban's state
folder (``write_prompt``). It loads no member's instruction files (Constitution III). The
roster text is model-facing instructions, kept as an English template asset rather than UI
catalogue text.
"""

from __future__ import annotations

import hashlib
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

_PLACEHOLDER = re.compile(r"\{\{(workspace|members|brief|plan|folder)\}\}")
_BRIEF = re.compile(r"\{\{(revision|import|docs)\}\}")
_TICKET = re.compile(r"\{\{(ref|address|title)\}\}")
_TICKET_LEAD = re.compile(r"\{\{(ref|roster|rub)\}\}")

LEAD = argv_mod.LEAD_NAME


def lead_dir(locs: paths.Locations, workspace: str) -> Path:
    return locs.lead_dir(workspace)


def _asset(name: str) -> str:
    return resources.files("rubban.launch").joinpath(name).read_text("utf-8")


# Files earlier versions wrote in Rubban's own lead folder; removed at the lead's next start
# (012 research R2: everything now travels in the launch's appended prompt).
STALE_FILES = ("CLAUDE.md", "brief.md")

_OWN_FOLDER = (
    "- Make changes through the members, in their own folders. This lead folder is Rubban's; it "
    "is\n  not a project."
)
_CHOSEN_FOLDER = (
    "- You run in a folder the user chose for you: `{path}`. Its own instructions apply to you as"
    "\n  well. Changes in a member's folder are still made by that member."
)


def _member_lines(ws: cfg.Workspace) -> str:
    """The members part of the roster: active members, then archived ones marked as such
    (FR-015: they cannot be brought in)."""
    lines = [f"- **{m.name}** — {m.role or '-'}\n  Folder: `{m.path}`"
             for m in ws.members if m.archived_at is None]  # fmt: skip
    lines += [f"- **{m.name}** (archived: it cannot be brought in) — {m.role or '-'}"
              for m in ws.members if m.archived_at is not None]  # fmt: skip
    return "\n".join(lines) or "- (none)"


def roster_hash(ws: cfg.Workspace) -> str:
    """The roster's fingerprint (FR-036, research R2): who the members are, their roles, folders
    and archive state, and the lead's folder. Recorded on a lead's launch, so the board can say
    when the roster changed since that lead started."""
    lead_folder = str(ws.lead.folder) if ws.lead.folder is not None else ""
    text = _member_lines(ws) + "\n" + lead_folder
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def roster(
    ws: cfg.Workspace,
    plan_members: Sequence[str] = (),
    brief_given: brief.Delivered | None = None,
) -> str:
    """``plan_members``: the member plan conversations that belong to this lead plan
    conversation (FR-041); ``brief_given``: the project brief this launch gets (FR-051), its
    text inlined (012 research R2: nothing resolves against the lead's folder). Each section is
    left out when there is nothing for it."""
    plan = ""
    if plan_members:
        names = "\n".join(f"- **{name}**" for name in plan_members)
        plan = _asset("lead_plan_template.md").replace("{{plan_members}}", names)
    brief_section = ""
    if brief_given is not None:
        docs = ""
        if brief_given.docs is not None:
            docs = f"\nIts reference documents are in `{brief_given.docs}`.\n"
        text = brief_given.text.decode("utf-8", errors="replace").rstrip("\n")
        parts = {"revision": str(brief_given.revision),
                 "import": f"{text}\n" if text else "", "docs": docs}  # fmt: skip
        brief_section = _BRIEF.sub(lambda m: parts[m[1]], _asset("lead_brief_template.md"))
    folder = (_OWN_FOLDER if ws.lead.folder is None
              else _CHOSEN_FOLDER.format(path=ws.lead.folder))  # fmt: skip
    # One pass: text put in (a member's role, the brief) is never read for further placeholders.
    values = {"workspace": ws.name, "members": _member_lines(ws), "brief": brief_section,
              "plan": plan, "folder": folder}  # fmt: skip
    return _PLACEHOLDER.sub(lambda m: values[m[1]], _asset("lead_template.md"))


def clear_folder(locs: paths.Locations, ws: cfg.Workspace) -> Path:
    """Rubban's own lead folder, with the roster and brief copy earlier versions wrote in it
    removed (012 research R2). Only ever Rubban's own folder: a chosen lead folder is never
    written to or deleted from (Constitution II)."""
    folder = lead_dir(locs, ws.name)
    for name in STALE_FILES:
        (folder / name).unlink(missing_ok=True)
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
    locs: paths.Locations, workspace: str, launch_id: str, ticket: TicketPrompt | None,
    brief_text: bytes | None, lead_text: str | None = None,
) -> Path:  # fmt: skip
    """One launch's appended system prompt (Claude Code applies only the last
    ``--append-system-prompt-file`` it is given, MEASURED 2026-10-22): for a lead its roster
    (with the brief inlined, ``lead_text``); for a member the brief's instructions when it gets
    them; then the conversation's own section. Owner-only, beside its settings file, in
    Rubban's state folder: never in a member's or a lead's folder (012 research R2)."""
    parts = [lead_text.encode("utf-8")] if lead_text else []
    if brief_text:
        parts.append(brief_text)
    if ticket is not None:
        parts.append(ticket_text(ticket).encode("utf-8"))
    target = locs.workspace_state(workspace) / "launch" / f"{launch_id}.prompt.md"
    paths.write_private_file(target, b"\n\n".join(parts))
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
