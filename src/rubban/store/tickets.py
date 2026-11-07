"""Ticket references, thread references and the title marker (011 research R1, R5, R12).

Pure functions: no database, no config. A ticket's reference is its project's prefix and number
(``RB-1083``); a thread's is the ticket's plus the thread's own suffix (``RB-1083-backend-2``).
The thread suffix is fixed when the conversation is created and never recomputed.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection
from dataclasses import dataclass

LEAD_AGENT = ""  # the lead in a roster
LEAD_THREAD = "lead"  # the lead's name in a thread suffix (a member can never be called "lead")
TITLE_MAX = 200
TITLE_REPLIES = 3  # proposals count after the starting thread's first, second and third reply

_REF = re.compile(r"^(?:([A-Za-z]{1,6})-)?([0-9]{1,9})(?:-([a-z0-9][a-z0-9-]{0,40}))?$")
_MARKER = re.compile(r"^\[\[title:\s*(.+?)\s*\]\]$")


@dataclass(frozen=True)
class RefQuery:
    """What a typed reference asks for. ``prefix`` None: a bare number, in the current project.
    ``thread`` None: the ticket itself."""

    prefix: str | None
    number: int
    thread: str | None


def format_ref(prefix: str, number: int) -> str:
    return f"{prefix}-{number}"


def thread_id(prefix: str, number: int, thread_ref: str) -> str:
    """The fixed label of one conversation in a ticket: the bare reference for its first thread."""
    ref = format_ref(prefix, number)
    return ref if thread_ref == "" else f"{ref}-{thread_ref}"


def address(prefix: str, number: int, agent: str, *, first: bool, worktree: str | None) -> str:
    """The session name a thread is launched with, its messaging address (research R4): the
    reference for the ticket's first thread, else the reference and the agent's name, then the
    separate copy's name. It never changes for the life of the process (``/clear`` keeps it)."""
    name = format_ref(prefix, number)
    if not first:
        name = f"{name}-{agent or LEAD_THREAD}"
    return name if worktree is None else f"{name}-{worktree}"


def parse_ref(text: str) -> RefQuery | None:
    """``1083``, ``rb-1083``, ``RB-1083-backend``, ``RB-1083-backend-2``; None for anything else.
    A thread suffix needs a prefix (``1083-api`` is not a reference)."""
    m = _REF.match(text.strip())
    if m is None or (m[3] is not None and m[1] is None):
        return None
    prefix = m[1].upper() if m[1] else None
    return RefQuery(prefix, int(m[2]), m[3])


def next_thread_ref(existing: Collection[str], agent: str, *, first_agent: str) -> str:
    """The suffix of an agent's next thread in a ticket (data-model.md). ``''`` for the ticket's
    very first thread; a member's first thread is its name, then ``name-2``, ``name-3``; the
    agent the ticket started on continues at ``name-2`` (the lead is ``lead``). A suffix already
    taken (a member named like another's numbered thread) moves on to the next number."""
    if not existing:
        return ""
    name = agent or LEAD_THREAD
    if agent != first_agent and name not in existing:
        return name
    n = 2
    while f"{name}-{n}" in existing:
        n += 1
    return f"{name}-{n}"


def without_title_line(reply: str) -> str:
    """A reply without a title proposal on its last non-empty line: the proposal is not its text
    (the thread shows it apart, Messages.tsx)."""
    if title_marker(reply) is None:  # ignored as a proposal, so it is ordinary text
        return reply
    return "\n".join(reply.rstrip().splitlines()[:-1]).rstrip()


def title_marker(reply: str) -> str | None:
    """The title a reply proposes on its last non-empty line, kept exactly as written (FR-034).
    None when there is none, or when it is over the limit or holds a control character: such a
    proposal is ignored, never altered."""
    lines = [line for line in reply.splitlines() if line.strip()]
    if not lines:
        return None
    m = _MARKER.match(lines[-1].strip())
    if m is None:
        return None
    title = m[1]
    if (
        not title.strip()
        or len(title) > TITLE_MAX
        or any(unicodedata.category(c) == "Cc" for c in title)
    ):
        return None
    return title
