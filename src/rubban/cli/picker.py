"""Tick-box list for interactive prompts: arrows move, space ticks, Enter confirms.

Used only when both stdin and stdout are terminals; scripts, pipes and tests keep the typed
numbers prompt. Nothing is ticked at the start (FR-007).
"""

from __future__ import annotations

import os
import select
import shutil
import sys
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TextIO

UP = frozenset({"\x1b[A", "\x1bOA", "k"})
DOWN = frozenset({"\x1b[B", "\x1bOB", "j"})
TOGGLE = frozenset({" ", "x"})
ALL = frozenset({"a"})
DONE = frozenset({"\r", "\n"})


def interactive() -> bool:
    if os.name != "posix" or os.environ.get("TERM", "") in {"", "dumb"}:
        return False
    return sys.stdin.isatty() and sys.stdout.isatty()


@dataclass
class Ticks:
    size: int
    cursor: int = 0
    ticked: set[int] = field(default_factory=set[int])

    def press(self, key: str) -> bool:
        """Apply one key. True once the list is confirmed. An empty list can only be confirmed."""
        if not self.size:
            return key in DONE
        if key in UP:
            self.cursor = (self.cursor - 1) % self.size
        elif key in DOWN:
            self.cursor = (self.cursor + 1) % self.size
        elif key in TOGGLE:
            self.ticked ^= {self.cursor}
        elif key in ALL:
            everything = set(range(self.size))
            self.ticked = set() if self.ticked == everything else everything
        return key in DONE


def columns(text: str) -> int:
    """Terminal columns ``text`` takes: wide and fullwidth characters (CJK) two, combining
    marks and format characters none, anything else one."""
    return sum(_char_columns(ch) for ch in text)


def _char_columns(ch: str) -> int:
    if unicodedata.combining(ch) or unicodedata.category(ch) in {"Mn", "Me", "Cf"}:
        return 0
    return 2 if unicodedata.east_asian_width(ch) in {"W", "F"} else 1


def _cut(line: str, room: int) -> str:
    """``line`` within ``room`` columns, ending in "…" when it had to be cut."""
    if columns(line) <= room:
        return line
    kept: list[str] = []
    used = 0
    for ch in line:
        w = _char_columns(ch)
        if used + w > room - 1:
            break
        kept.append(ch)
        used += w
    return "".join(kept) + "…"


def frame(
    labels: Sequence[str], state: Ticks, hint: str | None, width: int, height: int
) -> list[str]:
    """The lines to draw. A label's extra lines (notes) sit under it, unselectable.

    ``hint`` None draws the confirmed list: no pointer, no hint. Long lists scroll to keep the
    pointer in view; while live, lines are cut to the terminal width so redrawing stays in step.
    """
    rows: list[str] = []
    at = 0
    for i, label in enumerate(labels):
        first, *notes = label.split("\n")
        if i == state.cursor:
            at = len(rows)
        pointer = ">" if hint is not None and i == state.cursor else " "
        rows.append(f"{pointer} [{'x' if i in state.ticked else ' '}] {first}")
        rows.extend(f"      {n.strip()}" for n in notes)
    if hint is None:
        return rows  # drawn once and left in scrollback: keep every line whole
    room = max(1, height - 2)
    if len(rows) > room:
        start = min(max(0, at - room // 2), len(rows) - room)
        rows = rows[start : start + room]
    rows.append(hint)
    # Cut by display columns, not characters: a wide label that wrapped would add a screen line
    # the redraw does not move back over.
    cut = max(1, width - 1)
    return [_cut(r, cut) for r in rows]


def _read_key(fd: int) -> str:
    first = os.read(fd, 1)
    if first != b"\x1b":
        return first.decode(errors="ignore")
    seq = first
    while len(seq) < 3 and select.select([fd], [], [], 0.05)[0]:
        seq += os.read(fd, 1)
    return seq.decode(errors="ignore")


def tick(
    labels: Sequence[str], hint: str, *, fd: int | None = None, out: TextIO | None = None
) -> list[int]:
    """Show the list and return the ticked indexes, in list order. Ctrl-C aborts as usual.
    An empty list has nothing to tick: it returns at once and leaves the terminal alone."""
    if not labels:
        return []
    import termios
    import tty

    keys = sys.stdin.fileno() if fd is None else fd
    sink = out or sys.stdout
    saved = termios.tcgetattr(keys)
    state = Ticks(len(labels))
    drawn = 0

    def draw(current_hint: str | None) -> None:
        nonlocal drawn
        size = shutil.get_terminal_size()
        lines = frame(labels, state, current_hint, size.columns, size.lines)
        if drawn:
            sink.write(f"\x1b[{drawn}F")
        sink.write("\x1b[J" + "\n".join(lines) + "\n")
        sink.flush()
        drawn = len(lines)

    try:
        # Keys arrive one by one, unechoed; Ctrl-C still interrupts. TCSANOW keeps keys typed early.
        tty.setcbreak(keys, termios.TCSANOW)
        sink.write("\x1b[?25l")
        while True:
            draw(hint)
            if state.press(_read_key(keys)):
                draw(None)
                return sorted(state.ticked)
    finally:
        sink.write("\x1b[?25h")
        sink.flush()
        termios.tcsetattr(keys, termios.TCSANOW, saved)
