"""Human CLI output: aligned tables, states coloured by meaning, readable ages (Constitution V, XI).

Every word comes from the catalogue; colour only backs a word up and never replaces it. Rich's
console turns colour off for ``NO_COLOR`` and when stdout is not a terminal, so piped output and
tests get plain aligned text with no escape codes. Cell text is always a ``Text`` object, never
markup, so a title such as ``[draft]`` prints as written. ``--json`` output never comes here.
"""

from __future__ import annotations

import sys
import zlib
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime

import typer
from rich import box
from rich.console import Console, Group, RenderableType
from rich.padding import Padding
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from rubban.messages import msg

# What a state means, and the one style each meaning gets (the word itself is always printed).
TONES = {
    "active": "green",  # running, working, open
    "needs": "bold yellow",  # waiting on you
    "review": "cyan",  # ready to review
    "idle": "blue",
    "off": "dim",  # offline, stopped, closed, archived
    "unknown": "magenta",  # unknown or stale: never shown as idle (Principle V)
    "bad": "red",  # refused, failed
}
LANE_TONES = {"working": "active", "waiting_on_me": "needs", "ready_to_review": "review",
              "idle": "idle", "offline": "off", "unknown": "unknown"}  # fmt: skip
# The board's identity colours (dark theme), so an agent reads the same in both: the lead its own,
# members by their place in the project, as the board does. The name is always printed beside it.
LEAD_COLOUR = "#a9b8c3"
IDENTITY_COLOURS = ("#8fb0ee", "#b7a4f0", "#e79ac6", "#cfc77a", "#7cc8e3", "#d9a988")
# Every column header, each ``cli:out.col.<name>`` in the catalogue.
COLUMNS = ("agent", "state", "since", "ref", "title", "agents",
           "last_activity", "thread", "added_by", "added", "id", "mode", "resumable", "project",
           "space", "sessions", "needs_you", "requested", "time", "user", "from", "command",
           "result")  # fmt: skip
WINDOW_STATES = ("running", "exited", "unknown")
# Wide enough that piped lines never wrap: a script or grep reads one row per line.
PIPE_WIDTH = 10_000


def console() -> Console:
    """A console on the current stdout (made per call, so a test's captured stdout is used).
    Whether it is a terminal is stdout's own answer, never FORCE_COLOR's, so piped output stays
    plain; no text is read as markup, so a user's ``[x]`` prints as written."""
    tty = sys.stdout.isatty()
    con = Console(highlight=False, soft_wrap=False, emoji=False, markup=False, force_terminal=tty)
    if not tty:
        con.width = PIPE_WIDTH
    return con


def styled(text: object, tone: str | None = None) -> Text:
    """Text in a tone's style (``TONES``), or in a plain rich style such as ``bold``."""
    return Text(str(text), style=TONES.get(tone or "", tone or ""))


def dim(text: object) -> Text:
    return Text(str(text), style="dim")


def table(*headers: str, wrap: Sequence[str] = (), header: bool = True) -> Table:
    """A borderless table with these catalogue column headers. Columns not named in ``wrap``
    never wrap (ids, references, states), so a reference is always one word on one line."""
    t = Table(box=None, show_edge=False, pad_edge=False, header_style="bold", padding=(0, 2, 0, 0),
              show_header=header)  # fmt: skip
    for h in headers:
        # A state is never squeezed out on a narrow terminal (a phone's console): Principle V.
        t.add_column(msg(f"cli:out.col.{h}"), no_wrap=h not in wrap, overflow="fold",
                     min_width=12 if h == "state" else None)  # fmt: skip
    return t


def agent(name: str, members: Sequence[str], label: str | None = None) -> Text:
    """An agent's name in its identity colour (``""`` is the lead); an agent no longer in the
    project keeps a colour of its own from its name."""
    if not name:
        return Text(label or name, style=f"bold {LEAD_COLOUR}")
    i = members.index(name) if name in members else zlib.crc32(name.encode())
    return Text(label or name, style=IDENTITY_COLOURS[i % len(IDENTITY_COLOURS)])


def agents(names: Iterable[str], members: Sequence[str], lead: str) -> Text:
    """Agent names, each in its identity colour, comma-separated."""
    out = Text()
    for i, name in enumerate(names):
        if i:
            out.append(", ", style="dim")
        out.append_text(agent(name, members, lead if not name else None))
    return out


def indent(item: RenderableType, by: int = 2) -> Padding:
    return Padding(item, (0, 0, 0, by))


def show_panel(title: Text | str, *items: RenderableType) -> None:
    """Items in a rounded box with the title in its border, as the help screens look. Off a
    terminal: the title on its own line, then the items, with no box characters."""
    head = title if isinstance(title, Text) else Text(title, style="bold")
    if console().is_terminal:
        show(Panel(Group(*items), title=head, title_align="left", box=box.ROUNDED,
                   border_style="dim", padding=(0, 1)))  # fmt: skip
    else:
        show(head, *items)


def show(*items: RenderableType) -> None:
    """Print tables or lines. Off a terminal, each line's trailing padding is trimmed."""
    con = console()
    if con.is_terminal:
        for item in items:
            con.print(item)
        return
    with con.capture() as cap:
        for item in items:
            con.print(item)
    typer.echo("\n".join(line.rstrip() for line in cap.get().splitlines()))


def heading(*parts: Text | str) -> Text:
    """A bold first part, then the rest as written."""
    out = Text()
    for i, p in enumerate(parts):
        out.append(p if isinstance(p, Text) else Text(p, style="bold" if i == 0 else ""))
    return out


def ago(seconds: int | float | None) -> str:
    """'just now', '5 minutes ago', '2 hours ago', '3 days ago' from the catalogue, plurals
    included; None (never observed) is the caller's to word."""
    if seconds is None:
        return msg("cli:out.age.unknown")
    s = max(0, int(seconds))
    if s < 60:
        return msg("cli:out.age.just_now")
    if s < 3600:
        return msg("cli:out.age.minutes", count=s // 60)
    if s < 86400:
        return msg("cli:out.age.hours", count=s // 3600)
    return msg("cli:out.age.days", count=s // 86400)


def _parse(iso: str | None) -> datetime | None:
    if not iso:
        return None
    try:
        at = datetime.fromisoformat(iso)
    except ValueError:
        return None
    return at if at.tzinfo is not None else at.replace(tzinfo=UTC)


def ago_iso(iso: str | None, now: datetime | None = None) -> str:
    """An ISO time as an age; an unreadable time is shown as written, never dropped."""
    at = _parse(iso)
    if at is None:
        return iso or msg("cli:out.age.unknown")
    return ago(((now or datetime.now(UTC)) - at).total_seconds())


def local_time(iso: str | None) -> str:
    """An ISO time in this computer's time zone, ``2026-10-29 12:13`` (language-neutral)."""
    at = _parse(iso)
    if at is None:
        return iso or "-"
    return at.astimezone().strftime("%Y-%m-%d %H:%M")


def joined(words: Iterable[str]) -> str:
    return ", ".join(words)
