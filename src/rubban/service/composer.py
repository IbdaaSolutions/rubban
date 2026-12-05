"""Board composer: type into the real session from the board (FR-052, FR-065; research R7, E16).

Measured (E16): a bracketed paste never answers a permission dialog; a bare Enter approves it.
So delivery is: the session must be idle (Ready to review / Idle — an idle session starts no
tool calls of its own), or for a board message Working (014: Claude Code queues it) with no
request pending -> per-session lock -> one bracketed paste -> look at the screen: the
pasted text newly appears in the input box at the bottom of the visible screen (positive
evidence, research R7: scrollback never counts) and no
permission/trust dialog is showing -> re-check the state -> exactly one Enter. An unreadable or
unrecognised screen refuses. Text with control characters is refused before anything is sent:
an Escape could end the bracketed paste early and turn the rest into keystrokes. Off unless
``[composer] enabled`` (the maintainer's decision, G002). The record keeps who, where, when and
the outcome, never the text.

006: a conversation locked on the board (research R3) is never typed into from here. Every
public method that presses a key or pastes asks ``_lock_block`` first, and again under the
conversation's mutex, before anything reaches tmux (tests/safety/test_enter_is_guarded.py).
Two mutexes, always taken in this order: the LAUNCH's own (``launch_locks``, stable while a
``/clear`` or ``/resume`` moves the launch to another conversation), then the conversation's
(``lock_key``: the conversation a launch works in now, its launch id while it has none). Every
typing action, lock and unlock, and Restart for its whole stop and relaunch take both; nothing
waits for a launch mutex while holding a conversation one, so they cannot deadlock. So a paste
already in flight finishes before a lock is written, also on the conversation its launch was
moved to meanwhile; the binding and the lock are read again (on the loop thread) right before
each paste and key (``_guard``), so no key is pressed after a lock is recorded or into a
conversation the action was not checked for; and an action queued behind a Restart finds its
launch ended and refuses ``not_running`` instead of typing into the new session as the old one.
The conversation an action is for is chosen BEFORE it waits for the launch's mutex, so one
queued behind another action whose launch a ``/clear`` or ``/resume`` moved meanwhile finds the
launch elsewhere once both mutexes are held and refuses ``not_running``: its text was written
for the conversation the launch has left, and it is never typed into the new one.

This module is the only place allowed to press Enter or Escape in a session
(tests/safety/test_enter_is_guarded.py), and the only one to press Up, in Claude Code's Remote
Control panel only (tests/safety/test_launch_modes.py). Answering a permission request from the
board is the one narrow, opt-in exception to Constitution IV (``Composer.answer``).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import re
import sqlite3
import time
from collections import defaultdict
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from rubban.launch import tmux
from rubban.service.remote import RemoteControl
from rubban.service.state import (
    BOARD_ALLOWED,
    BOARD_DENIED,
    BOARD_INTERRUPTED,
    Card,
    Lane,
    derive,
)
from rubban.store import repo
from rubban.store.db import new_id, now

MAX_CHARS = 8000
# What a Retry press types into a Rate-limited session (006 R4). Wire text for Claude Code, not
# copy the board shows: the board shows its own translated label.
RETRY_TEXT = "continue"
# What a Compact press types (006 R2): Claude Code's own command, the one slash command a board
# message or saved prompt may be (FR-003). Wire text, not copy.
COMPACT_TEXT = "/compact"
SETTLE_SECONDS = 0.4
# How long a worker waits for the event loop to re-check a launch right before its key.
GUARD_TIMEOUT_SECONDS = 5.0
# How many times ``Composer.holding`` takes a launch's and a conversation's mutexes again when
# what they guard moved while it waited for them.
HOLD_TRIES = 3
# Any of these on screen means a dialog is open: never press Enter (research E8, E16).
_DIALOG = re.compile(
    r"Do you want to proceed\?|Esc to cancel|Yes, I trust this folder|Do you want to make this edit"
)
SENDABLE = {Lane.READY_TO_REVIEW, Lane.IDLE}
# 014: a board message may also go to a Working session. Claude Code takes text submitted
# mid-turn as a queued message, held in the session itself (never by the board), and reads it at
# the next point it can. Retry and Compact still wait for idle. Residual risk, accepted
# (Constitution IV v1.8.0, D-35): a working session starts tool calls, and a permission dialog
# drawn between the last screen read and the Enter is answered "Yes" by it. MEASURED 2026-11-02:
# the dialog is drawn before its PermissionRequest hook starts, so the screen read is the
# earliest sign there is.
# C0 controls except tab and newline, DEL, and C1 controls (e.g. ESC, which ends a paste).
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
_PASTE_PLACEHOLDER = "[Pasted text"  # how Claude Code shows a long paste in its input box


def text_problem(text: str) -> str | None:
    """A stable error code when ``text`` must not be sent, else None."""
    if not text.strip():
        return "empty_text"
    if len(text) > MAX_CHARS:
        return "text_too_long"
    if _CONTROL.search(text):
        return "control_characters"
    return None


INPUT_REGION_LINES = 12  # the bottom of the visible screen, where Claude Code's input box sits


def _bottom(screen: str) -> str:
    """The last non-empty lines of the visible screen: where the input box (or a dialog) is.
    Old dialog text further up has already been answered and never counts."""
    return "\n".join([ln for ln in screen.splitlines() if ln.strip()][-INPUT_REGION_LINES:])


def _input_region(screen: str) -> str:
    """Claude Code's input box: from the last line holding its prompt marker to the bottom of
    the visible screen, whitespace removed (the terminal wraps). Empty when there is no prompt
    on screen, so new output elsewhere is never taken for the paste."""
    lines = [ln for ln in screen.splitlines() if ln.strip()][-INPUT_REGION_LINES:]
    start = max((i for i, ln in enumerate(lines) if "\u276f" in ln), default=None)
    if start is None:
        return ""
    return "".join("".join(lines[start:]).split())


_BORDER = re.compile(r"^[\s\u2500-\u257f]+$")  # a line of box drawing: the input box's edge


def _box(screen: str) -> str | None:
    """What Claude Code's input box holds, whitespace removed: from its prompt marker (the last
    one on the bottom of the visible screen: a slash menu's cursor above the box never counts)
    to the box's bottom edge. None when no prompt is on screen."""
    lines = [ln for ln in screen.splitlines() if ln.strip()][-INPUT_REGION_LINES:]
    start = max((i for i, ln in enumerate(lines) if "\u276f" in ln), default=None)
    if start is None:
        return None
    box = [lines[start].split("\u276f", 1)[1]]
    for ln in lines[start + 1 :]:
        if _BORDER.match(ln):
            break
        box.append(ln)
    return "".join("".join(box).split())


def holds_only(screen: str, text: str) -> bool:
    """Whether Claude Code's input box starts with ``text`` (whitespace aside). False when
    something typed before is in it: a command pasted after a draft would be sent as part of
    that draft, as a prompt (review W4). What the box may show after ``/remote-control <name>``
    (an argument hint) was not measured, so anything after that command is allowed (research
    F-rc)."""
    box = _box(screen)
    return box is not None and box.startswith("".join(text.split()))


def holds_exactly(screen: str, text: str) -> bool:
    """Whether the input box holds ``text`` and nothing else (whitespace aside). Measured for
    ``/compact`` on 2.1.306: pasted into an empty box it is all the box shows (its slash menu
    opens above the box); pasted into a draft it lands at the draft's start, so anything after
    it is that draft, never a hint (006 R2)."""
    return _box(screen) == "".join(text.split())


def shows_pasted(before: str, after: str, text: str) -> bool:
    """Positive evidence that THIS paste sits in the input box: in the input region at the bottom
    of the visible screen, the end of the text (or Claude Code's placeholder for long pastes)
    appears more often after the paste than before it. Scrollback and text that was already on
    screen never count (research R7)."""
    was, now = _input_region(before), _input_region(after)
    tail = "".join(text.split())[-24:]
    for mark in (_PASTE_PLACEHOLDER.replace(" ", ""), tail):
        if mark and now.count(mark) > was.count(mark):
            return True
    return False


class Outcome:
    DELIVERED = "delivered"
    REFUSED_WAITING = "refused_waiting"
    REFUSED_OFFLINE = "refused_offline"
    REFUSED_UNKNOWN = "refused_unknown"
    REFUSED_DISABLED = "refused_disabled"
    FAILED = "failed"


# How a Compact refusal is kept in the composer's audit, whose outcomes are a message's: any
# other refusal (working, unknown, too_old) is ``refused_unknown``, as deliver keeps working.
_COMPACT_AUDIT = {
    "composer_disabled": Outcome.REFUSED_DISABLED,
    "waiting_on_me": Outcome.REFUSED_WAITING,
    "offline": Outcome.REFUSED_OFFLINE,
}


# The Bash permission dialog as measured (research E16, E27). The command comes from Claude
# Code's own PermissionRequest hook (Constitution VI v1.4.0), never from reading the screen: the
# screen is CHECKED against it, character for character. Reading upward from the bottom: the
# footer, the options (exactly one cursor, on "1. Yes"), the question, then exactly that
# command, line for line under one indent, then only blank lines up to the "Bash command"
# header, which sits right under the dialog's rule at column 0. Command lines are indented, so
# no text inside the command can pose as that rule, and nothing can sit between the header and
# the command unseen. A command the screen cannot show exactly is never answered from the
# board: one wrapped, multi-line (a terminal never shows trailing spaces, and one after a
# line-ending backslash splits the command: Codex cycle 5), or with anything but printable
# ASCII (invisible and bidi characters reorder what the board shows: akhiq T090 B-1).
# Only Bash is supported: it is the measured dialog.
SUPPORTED_TOOLS = {"Bash": "Bash command"}
# Remote Control's one-time confirmation, as the docs name its choices (002 research F-rc).
_CONFIRM_RC = re.compile(r"Enable Remote Control|Never mind")
# Its status panel, opened by /remote-control while connected (002 research F-rc, measured
# 2026-10-20 on Claude Code 2.1.304), in this order, blank lines aside:
#   Remote Control
#   This session is available in the Claude mobile app and at https://claude.ai/code/session_…
#     Disconnect this session
#     Show QR code   Scan with your phone to open this session
#   > Continue   (">" stands for Claude Code's cursor mark, U+276F)
#   Enter to select · Esc to continue
_RC_PANEL_TITLE = re.compile(r"^\s*Remote Control\s*$")
_RC_PANEL_AVAILABLE = re.compile(
    r"^\s*This session is available in the Claude mobile app and at "
    r"https://claude\.ai/code/session_[A-Za-z0-9]{8,64}\.\s*$"
)
_RC_PANEL_CHOICES = ("Disconnect this session", "Show QR code", "Continue")
_RC_PANEL_OPTION = re.compile(r"^(\s*)(\u276f\s+)?(\S.*?)\s*$")
_RC_PANEL_FOOTER = re.compile(r"^\s*Enter to select \u00b7 Esc to continue\s*$")
KEY_SETTLE_SECONDS = 0.2
# Interrupt (research E27): one Escape, then a pause before any other. Two Escapes in a row open
# Claude Code's rewind picker, so a second interrupt waits this long whatever the card says.
INTERRUPT_COOLDOWN_SECONDS = 3.0
# INFERRED (002 research F-esc): E27 measured "Interrupted · What should Claude do instead?" and
# the input prompt after an Escape that denied a permission dialog, not one that stopped a
# working turn. That an interrupted turn shows the same line is assumed; if it does not, the
# result is "uncertain", never a false "interrupted".
_INTERRUPTED = re.compile(r"Interrupted \u00b7 What should Claude do instead\?")
# A running turn's own line (MEASURED, 2.1.304): an animated symbol, a word ending in "…", and
# later its time and tokens, e.g. "✻ Brewing…", "✻ Jitterbugging… (6s · ↓ 82 tokens)". Claude
# Code's own conversation marks at column 0 (a reply's U+23FA, typed input's U+276F, a tool's
# U+23BF) are never that symbol (review W-A). Escape is pressed only when that line is on
# screen. That it is hidden while an option picker or other question is open is INFERRED, not
# measured (research F-esc): with no such line, nothing is sent.
_WORKING_LINE = re.compile(r"^[^\s\u23fa\u276f\u23bf] \w+\u2026(?: \(.*\))?\s*$")


def shows_working(screen: str) -> bool:
    return any(_WORKING_LINE.match(ln) for ln in _bottom(screen).splitlines())


# A numbered choice under Claude Code's cursor (U+276F, then "1. Yes"), as its permission dialog
# shows one (research E27, measured). Its other pickers (plan approval, questions) are INFERRED
# to number theirs the same way (research F-esc): Escape there would answer ("No, keep planning").
_CHOICE = re.compile(r"^\s*\u276f\s*\d+\.\s", re.MULTILINE)


def shows_choice(screen: str) -> bool:
    return bool(_CHOICE.search(_bottom(screen)))


def may_interrupt(screen: str) -> bool:
    """A running turn on screen and no choice open under it: one Escape only stops the turn."""
    return shows_working(screen) and not shows_choice(screen)


def interrupt_settled(before: str, after: str) -> bool:
    """Positive evidence that an Escape stopped the turn: the measured "Interrupted" line newly
    at the bottom of the visible screen, the input prompt under it and no dialog."""
    was, now = _bottom(before), _bottom(after)
    return (
        len(_INTERRUPTED.findall(now)) > len(_INTERRUPTED.findall(was))
        and bool(_input_region(after))
        and not _DIALOG.search(now)
    )


class _StateChangedError(Exception):
    """The session left a sendable state between the paste and its Enter: nothing was
    submitted."""


class _GuardError(Exception):
    """The launch's binding or lock changed since its action was checked: nothing was sent."""

    def __init__(self, result: Result) -> None:
        super().__init__(result.code)
        self.result = result


class _DraftError(Exception):
    """A command was pasted after text already in the input box: nothing was submitted."""


class UnsettledError(Exception):
    """``Composer.holding``: what was to be held kept moving, ``HOLD_TRIES`` times; nothing is
    held and the caller changes nothing (409 ``launch_busy``, as a start under way is)."""


def rc_panel_cursor(screen: str) -> str | None:
    """Which choice the cursor is on in Claude Code's Remote Control panel at the bottom of the
    visible screen, or None unless the panel is there exactly as measured: its title, the
    available line, the three choices in order with one cursor, and its footer."""
    lines = [ln.rstrip() for ln in screen.splitlines() if ln.strip()]
    if len(lines) < 6:
        return None
    title, available, *options, footer = lines[-6:]
    if not (
        _RC_PANEL_TITLE.match(title)
        and _RC_PANEL_AVAILABLE.match(available)
        and _RC_PANEL_FOOTER.match(footer)
    ):
        return None
    cursor: list[str] = []
    for line, choice in zip(options, _RC_PANEL_CHOICES, strict=True):
        m = _RC_PANEL_OPTION.match(line)
        if m is None:
            return None
        text = m.group(3)
        if not (text == choice or (choice == "Show QR code" and text.startswith(choice + " "))):
            return None
        if "\u276f" in text:
            return None
        if m.group(2):
            cursor.append(choice)
    return cursor[0] if len(cursor) == 1 else None


_RULE = re.compile(r"^\u2500{10,}\s*$")  # the dialog's own rule: column 0
_DASHED = re.compile(r"^\s*\u254c{10,}\s*$")
_FOOTER_LINE = re.compile(r"^\s*Esc to cancel\b")
_QUESTION_LINE = re.compile(r"^\s*Do you want to proceed\?\s*$")
_OPTION = re.compile(r"^\s*(\u276f\s*)?(\d+)\.\s+(\S.*?)\s*$")
_HEADER_GAP = 2  # blank lines Claude may leave between the header and the command
# Only printable ASCII, no trailing space: anything else (bidi controls, zero-width or other
# invisible characters, right-to-left text) can make the board show a command that reads
# differently from what Enter approves (akhiq T090 B-1).
_SHOWABLE = re.compile(r"[\x20-\x7e]*[\x21-\x7e]")


@dataclass(frozen=True)
class Dialog:
    fingerprint: str  # this dialog: its command and its options
    yes_selected: bool  # exactly one cursor, on "1. Yes", with nothing else on that option


def _command_at(lines: list[str], end: int, command: list[str]) -> int | None:
    """Where ``command`` starts if it ends on line ``end``, shown exactly under one indent."""
    top = end - len(command) + 1
    if top < 0 or not command[0]:
        return None
    first = lines[top]
    if not first.endswith(command[0]):
        return None
    indent = first[: len(first) - len(command[0])]
    if not indent or indent.strip():
        return None  # command lines are always indented: nothing in them reaches column 0
    for got, want in zip(lines[top : end + 1], command, strict=True):
        if got != (indent + want if want else ""):
            return None
    return top


def answerable(command: str) -> bool:
    """Whether the screen can show ``command`` exactly, so the board may ever answer it."""
    return bool(command.strip()) and _SHOWABLE.fullmatch(command) is not None


def parse_dialog(screen: str, tool: str, command: str) -> Dialog | None:
    """The permission dialog for ``tool`` asking to run exactly ``command``, at the bottom of the
    visible screen, or None if what is there is not exactly that (Constitution IV)."""
    header = SUPPORTED_TOOLS.get(tool)
    want = command.split("\n")
    if header is None or not answerable(command):
        return None
    lines = [ln.rstrip() for ln in screen.splitlines()]
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines or not _FOOTER_LINE.match(lines[-1]):
        return None
    k = len(lines) - 2
    while k >= 0 and not lines[k].strip():
        k -= 1
    options: list[tuple[int, str, bool, bool]] = []  # (number, text, cursor, wrapped), bottom-up
    wrapped = False
    while k >= 0 and not _QUESTION_LINE.match(lines[k]):
        m = _OPTION.match(lines[k])
        if m:
            options.append((int(m.group(2)), m.group(3), bool(m.group(1)), wrapped))
            wrapped = False
        elif "\u276f" in lines[k] or not lines[k].startswith("    ") or not lines[k].strip():
            return None  # only wrapped option text may sit between options
        else:
            wrapped = True  # belongs to the option above it
        k -= 1
    if k < 0 or not options or wrapped:
        return None
    options.reverse()
    numbers = [n for n, _, _, _ in options]
    if numbers != list(range(1, len(options) + 1)) or options[0][1] != "Yes":
        return None
    if not options[-1][1].startswith("No"):
        return None
    cursors = [n for n, _, c, _ in options if c]
    yes_selected = cursors == [1] and not options[0][3]  # nothing wrapped under "1. Yes"
    # Above the question: blank lines and dashed rules, then the command, which may itself end
    # in such lines, so every place it could end is tried; each must match it whole.
    ends = [k - 1]
    while ends[-1] >= 0 and (not lines[ends[-1]].strip() or _DASHED.match(lines[ends[-1]])):
        ends.append(ends[-1] - 1)
    for end in ends:
        top = _command_at(lines, end, want)
        if top is None:
            continue
        j = top - 1
        while j >= 0 and top - 1 - j < _HEADER_GAP and not lines[j]:
            j -= 1  # only blank lines between the header and the command
        if j > 0 and lines[j].strip() == header and _RULE.match(lines[j - 1]):
            block = command + "\n" + "\n".join(text for _, text, _, _ in options)
            return Dialog(
                fingerprint=hashlib.sha256(block.encode("utf-8")).hexdigest(),
                yes_selected=yes_selected,
            )
    return None


def command_digest(command: str) -> str:
    """What the board shows and the browser sends back: the answer is for exactly this."""
    return hashlib.sha256(command.encode("utf-8")).hexdigest()


def dialog_wanted(conn: sqlite3.Connection, launch: repo.Launch) -> str | None:
    """The pending request whose dialog is still to be bound, if any: the reconciler reads the
    screen for it off the event loop, then calls bind_dialog with what it saw."""
    pending = repo.pending_request(conn, launch.id)
    if pending is None or pending[1] is None:
        return None
    if repo.dialog_command(conn, pending[0]) is None:
        return None
    return None if repo.dialog_fingerprint(conn, pending[0]) is not None else pending[0]


def bind_dialog(
    conn: sqlite3.Connection, launch: repo.Launch, screen: str | None, request_id: str | None
) -> None:
    """Bind the pending request to the dialog showing its command. ``screen`` was read for
    ``request_id``; if another request is pending by now, it waits for the next read. Answering
    later requires that same dialog, so a request never answers another one."""
    pending = repo.pending_request(conn, launch.id)
    # Only the request pending now keeps its command; nothing else is kept (VI v1.4.0).
    repo.forget_dialogs(conn, launch.id, keep=pending[0] if pending else None)
    if screen is None or pending is None or pending[1] is None or pending[0] != request_id:
        return
    command = repo.dialog_command(conn, pending[0])
    if command is None or repo.dialog_fingerprint(conn, pending[0]) is not None:
        return
    dialog = parse_dialog(screen, pending[1], command)
    if dialog is not None:
        repo.remember_dialog(conn, pending[0], dialog.fingerprint)


def remember_dialog(conn: sqlite3.Connection, launch: repo.Launch) -> None:
    """dialog_wanted, its screen read and bind_dialog in one call, all on this thread."""
    wanted = dialog_wanted(conn, launch)
    screen = None
    if wanted is not None:
        screen = tmux.capture(launch.tmux_session, launch.tmux_window, history=0)
    bind_dialog(conn, launch, screen, wanted)


@dataclass(frozen=True)
class Result:
    outcome: str
    code: str = ""  # stable error/result code for the board's catalogue; left out, the outcome

    def __post_init__(self) -> None:
        if not self.code:
            object.__setattr__(self, "code", self.outcome)


@dataclass
class Composer:
    conn: sqlite3.Connection
    enabled: bool
    locks: dict[str, asyncio.Lock] = field(default_factory=lambda: defaultdict(asyncio.Lock))
    # Per launch, taken before its conversation's mutex (``locks``), see the module docstring.
    launch_locks: dict[str, asyncio.Lock] = field(default_factory=lambda: defaultdict(asyncio.Lock))
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    clock: Callable[[], float] = time.monotonic
    # In memory only, per launch: when Rubban last pressed Escape in it.
    escaped: dict[str, float] = field(default_factory=dict[str, float])
    # Per launch, the conversation key its action was last checked for under the mutexes; the
    # launch's mutex makes it that action's alone (``_guard``).
    checked: dict[str, str] = field(default_factory=dict[str, str])

    def keep_only(self, live: set[str]) -> None:
        """Forget what is kept per launch for every launch not in ``live`` (it has ended), as
        Remote Control's link is: its mutex, Escape cooldown and checked key, and every
        conversation mutex no live launch works in now. One held, or waited for, stays: memory
        only, so it never grows with past launches and conversations."""
        for launch_id in [k for k in self.launch_locks if k not in live]:
            if not self.launch_locks[launch_id].locked():
                del self.launch_locks[launch_id]
        for kept in (self.escaped, self.checked):
            for launch_id in [k for k in kept if k not in live]:
                del kept[launch_id]
        keys = {self.lock_key(launch_id) for launch_id in live}
        for key in [k for k in self.locks if k not in keys]:
            if not self.locks[key].locked():
                del self.locks[key]

    def card_of(self, launch: repo.Launch) -> Card:
        return derive(
            repo.observations(self.conn, launch.id),
            launched_at=launch.started_at,
            ended_at=launch.ended_at,
            last_opened_at=None,
            now=datetime.now(UTC),
        )

    def lane_of(self, launch: repo.Launch) -> Lane:
        return self.card_of(launch).acting_lane()

    def lock_key(self, launch_id: str) -> str:
        """The key of the conversation mutex a launch's actions take (``locks``): the
        conversation it works in now, else (not bound to one) the launch itself."""
        return repo.launch_conversation_of(self.conn, launch_id) or launch_id

    @contextlib.asynccontextmanager
    async def holding(
        self, resolve: Callable[[], tuple[str | None, str | None]]
    ) -> AsyncGenerator[str | None]:
        """For lock, unlock and Restart: ``resolve`` names the (launch, conversation) to hold,
        either None for none, and they are taken in the one order (the launch's mutex, then the
        conversation's). Asked again once both are held: moved meanwhile (a ``/clear`` or
        ``/resume`` in the terminal, a relaunch), both are let go and the new pair is taken, at
        most ``HOLD_TRIES`` times. Yields the conversation held, or None when there is none;
        UnsettledError, before anything is yielded, when it never settled. Either way short of
        a conversation the caller changes nothing."""
        for _ in range(HOLD_TRIES):
            launch_id, cid = resolve()
            async with contextlib.AsyncExitStack() as stack:
                if launch_id is not None:
                    await stack.enter_async_context(self.launch_locks[launch_id])
                if cid is not None:
                    await stack.enter_async_context(self.locks[cid])
                if resolve() == (launch_id, cid):
                    yield cid
                    return
        raise UnsettledError

    def _lock_block(self, launch: repo.Launch, key: str | None = None) -> Result | None:
        """006 R3: refused while the conversation this launch works in now is locked on the
        board. Read first, and again under the conversation's mutex (``key``, the one held),
        before any tmux call. Under the mutex the launch is read afresh too: ended (a Restart
        ran first) or moved to another conversation since the mutex was chosen, it is no longer
        the one to type into, and nothing is sent (``not_running``). Passed under the mutexes,
        ``key`` is remembered for ``_guard``."""
        if key is not None:
            fresh = repo.get_launch(self.conn, launch.id)
            if fresh is None or fresh.ended_at is not None or self.lock_key(launch.id) != key:
                return Result("refused", "not_running")
        cid = repo.launch_conversation_of(self.conn, launch.id)
        if cid is not None and repo.open_lock(self.conn, cid) is not None:
            return Result("refused", "locked")
        if key is not None:
            self.checked[launch.id] = key
        return None

    def _guard(self, launch: repo.Launch) -> None:
        """Right before a paste or a key: the launch still works in the conversation its action
        was checked for under the mutexes, still running and not locked, else ``_GuardError``
        and nothing goes. A ``/clear`` or ``/resume`` in the terminal moves a launch without the
        board's mutexes (006 review). Runs on the event loop's thread, the one that uses
        ``conn``; a worker asks for it with ``_guard_from``."""
        key = self.checked.get(launch.id)
        blocked = Result("refused", "not_running") if key is None else self._lock_block(launch, key)
        if blocked is not None:
            raise _GuardError(blocked)

    def _guard_from(self, loop: asyncio.AbstractEventLoop, launch: repo.Launch) -> None:
        """``_guard``, asked for from a worker thread right before its paste or key, run on the
        event loop's thread and waited for: the one sqlite connection is never used from two
        threads at once (sqlite3 ``InterfaceError``: bad parameter or other API misuse). The
        loop is free meanwhile: it awaits this very worker. Not answered within
        ``GUARD_TIMEOUT_SECONDS`` (the loop stopping, say), nothing is sent: ``not_running``."""

        async def guard() -> None:
            self._guard(launch)

        asked = asyncio.run_coroutine_threadsafe(guard(), loop)
        try:
            asked.result(timeout=GUARD_TIMEOUT_SECONDS)
        except TimeoutError:
            asked.cancel()
            raise _GuardError(Result("refused", "not_running")) from None

    def _record(self, user_id: str, launch_id: str, outcome: str, text: str) -> None:
        self.conn.execute(
            "INSERT INTO composer_entry (id, user_id, launch_id, sent_at, outcome, text, chars)"
            " VALUES (?, ?, ?, ?, ?, '', ?)",
            (new_id(), user_id, launch_id, now(), outcome, len(text)),
        )

    @staticmethod
    def _blocked(lane: Lane, *, message: bool = False) -> Result | None:
        if lane in SENDABLE or (message and lane is Lane.WORKING):
            return None
        if lane is Lane.WAITING_ON_ME:
            return Result(Outcome.REFUSED_WAITING, "waiting_on_me")
        if lane is Lane.OFFLINE:
            return Result(Outcome.REFUSED_OFFLINE, "offline")
        if lane is Lane.WORKING:
            return Result(Outcome.REFUSED_UNKNOWN, "working")
        return Result(Outcome.REFUSED_UNKNOWN, "unknown")

    async def deliver(
        self, user_id: str, launch: repo.Launch, text: str, *, conversation: str | None = None
    ) -> Result:
        """Type a board message. ``conversation``: the one it was written for (read by the
        caller before any wait), else the launch's now; moved elsewhere by the time both
        mutexes are held, it is refused ``not_running`` and nothing is typed."""
        if (locked := self._lock_block(launch)) is not None:
            return locked
        # Chosen before any wait (see ``lock_key``): never the conversation a launch moves to.
        key = conversation if conversation is not None else self.lock_key(launch.id)
        if not self.enabled:
            self._record(user_id, launch.id, Outcome.REFUSED_DISABLED, text)
            return Result(Outcome.REFUSED_DISABLED, "composer_disabled")
        async with self.launch_locks[launch.id], self.locks[key]:
            if (locked := self._lock_block(launch, key)) is not None:
                return locked
            return await self._deliver(user_id, launch, text, message=True)

    async def retry(self, user_id: str, launch: repo.Launch) -> Result:
        """006 R4: type RETRY_TEXT, exactly, into a session Rate-limited now, as a board message
        is typed (same guards). Refused ``not_rate_limited`` otherwise, read under the
        session's lock; never while a request is pending."""
        if (locked := self._lock_block(launch)) is not None:
            return locked
        # The conversation this action is for, chosen before any wait: one queued behind
        # another action never follows a /clear or /resume into a new conversation.
        key = self.lock_key(launch.id)
        if not self.enabled:
            self._record(user_id, launch.id, Outcome.REFUSED_DISABLED, RETRY_TEXT)
            return Result(Outcome.REFUSED_DISABLED, "composer_disabled")
        async with self.launch_locks[launch.id], self.locks[key]:
            if (locked := self._lock_block(launch, key)) is not None:
                return locked
            card = self.card_of(launch)
            if not (card.error and card.reason == "rate_limit"):
                return Result("refused", "not_rate_limited")
            if repo.pending_request(self.conn, launch.id) is not None:
                return Result(Outcome.REFUSED_WAITING, "waiting_on_me")
            return await self._deliver(user_id, launch, RETRY_TEXT)

    async def _deliver(
        self, user_id: str, launch: repo.Launch, text: str, *, message: bool = False
    ) -> Result:
        """``deliver`` under the session's lock, already held. A board ``message`` may go to a
        Working session too, never while a request is pending (Constitution IV)."""
        blocked = self._blocked(self.lane_of(launch), message=message)
        if blocked is None and message and repo.pending_request(self.conn, launch.id) is not None:
            blocked = Result(Outcome.REFUSED_WAITING, "waiting_on_me")
        if blocked is not None:
            self._record(user_id, launch.id, blocked.outcome, text)
            return blocked
        # Off the event loop (review W2): the paste, then the screen read that shows it in the
        # input box with no dialog, and the Enter together with that read.
        try:
            before = await self._screen(launch)
            if before is None:  # the session's screen cannot be read: nothing is pasted
                self._record(user_id, launch.id, Outcome.FAILED, text)
                return Result(Outcome.FAILED, "tmux_failed")
            if not await self._type_and_enter(launch, before, text, command=False, message=message):
                # The text sits in the input box unsent; the user can review it in the session.
                self._record(user_id, launch.id, Outcome.FAILED, text)
                return Result(Outcome.FAILED, "not_submitted_dialog")
        except _StateChangedError:
            self._record(user_id, launch.id, Outcome.FAILED, text)
            return Result(Outcome.FAILED, "not_submitted_state_changed")
        except _GuardError as exc:
            self._record(user_id, launch.id, Outcome.FAILED, text)
            return exc.result
        except tmux.TmuxError:
            self._record(user_id, launch.id, Outcome.FAILED, text)
            return Result(Outcome.FAILED, "tmux_failed")
        self._record(user_id, launch.id, Outcome.DELIVERED, text)
        return Result(Outcome.DELIVERED)

    async def interrupt(self, launch: repo.Launch) -> Result:
        """Stop the turn a working session is on: one Escape, as in the session itself. Escape
        also denies a permission dialog (research E27), so it is sent only while the session is
        Working with no request pending and no dialog at the bottom of the visible screen, read
        right before the key under the session's lock (Constitution IV). It types into the
        session, so it is off whenever the composer is. One Escape per launch per
        ``INTERRUPT_COOLDOWN_SECONDS``: a second one in a row would open Claude Code's rewind
        picker. Then the screen is read again: ``interrupted`` only when it shows the turn
        stopped and the input prompt back, else ``uncertain``."""
        if (locked := self._lock_block(launch)) is not None:
            return locked
        # The conversation this action is for, chosen before any wait: one queued behind
        # another action never follows a /clear or /resume into a new conversation.
        key = self.lock_key(launch.id)
        if not self.enabled:
            return Result("refused", "composer_disabled")
        async with self.launch_locks[launch.id], self.locks[key]:
            if (locked := self._lock_block(launch, key)) is not None:
                return locked
            reason = interrupt_block(True, self.lane_of(launch))
            if reason is None and repo.pending_request(self.conn, launch.id) is not None:
                reason = "waiting_on_me"
            if reason is None and self._escaped_recently(launch.id):
                reason = "already_interrupting"
            if reason is not None:
                return Result("refused", reason)
            try:
                try:
                    # Working by its hooks, but no running turn on screen: it may be asking
                    # something there. Never "had finished" (review W-B, Principle V).
                    before, sent = await self._press_if(launch, may_interrupt, tmux.press_escape)
                finally:
                    self.escaped[launch.id] = self.clock()  # sent or not known: wait anyway
                if not sent:
                    self.escaped.pop(launch.id, None)  # nothing was sent: no wait
                    dialog = (
                        before is None or _DIALOG.search(_bottom(before)) or shows_choice(before)
                    )
                    return Result("refused", "dialog_showing" if dialog else "no_working_line")
                await self.sleep(SETTLE_SECONDS)
                after = await self._screen(launch)
            except _GuardError as exc:
                self.escaped.pop(launch.id, None)  # nothing was sent: no wait
                return exc.result
            except tmux.TmuxError:
                return Result("failed", "tmux_failed")
            if before is not None and after is not None and interrupt_settled(before, after):
                # Observed by Rubban itself: the turn stopped on screen. Claude Code sends no
                # Stop hook for an interrupt, so the card moves on now (Principle V).
                repo.add_observation(
                    self.conn, launch_id=launch.id, source="board:interrupt",
                    kind=BOARD_INTERRUPTED, prompt_id=repo.latest_prompt(self.conn, launch.id),
                )  # fmt: skip
                return Result("interrupted")
            return Result("uncertain")

    def _escaped_recently(self, launch_id: str) -> bool:
        at = self.escaped.get(launch_id)
        return at is not None and self.clock() - at < INTERRUPT_COOLDOWN_SECONDS

    async def remote_control_on(
        self, launch: repo.Launch, *, remote: RemoteControl, name: str
    ) -> Result:
        """Turn Claude Code's Remote Control on in a running session: its documented in-session
        command, ``/remote-control <name>`` (002 research F-rc, measured), typed like a board
        message, so under the same guards: only while the session is idle with no request
        pending, never with a dialog on screen, the paste seen in the input box before Enter
        (research E16, R7). Refused when its latest hook says it is on, or a change the board
        asked for has no answer yet, read under the session's lock so a second click never types
        it again; allowed while unknown. Claude Code may ask once to confirm Remote Control; that
        question is answered in the session, never from here. If it was on after all, the command
        opens its status panel instead: that panel is closed (verified, Escape) and nothing else
        is pressed. Otherwise the card says "requested" until the session's next hook reports
        the connection. ``name`` is checked by the caller (argv.remote_control_name_problem)."""
        if (locked := self._lock_block(launch)) is not None:
            return locked
        # The conversation this action is for, chosen before any wait: one queued behind
        # another action never follows a /clear or /resume into a new conversation.
        key = self.lock_key(launch.id)
        if not self.enabled:
            return Result("refused", "composer_disabled")
        text = f"/remote-control {name.strip()}"
        async with self.launch_locks[launch.id], self.locks[key]:
            if (locked := self._lock_block(launch, key)) is not None:
                return locked
            if remote.requested(launch.id) is not None:
                return Result("refused", "rc_requested")
            state = remote.state(launch.id).state
            if state == "on":
                return Result("refused", "already_on")
            if state == "unknown" and launch.remote_control:
                return Result("refused", "rc_unknown")  # started with it: most likely on already
            blocked = self._idle_block(launch)
            if blocked is not None:
                return blocked
            try:
                before = await self._screen(launch)
                if before is not None and _CONFIRM_RC.search(_bottom(before)):
                    # Its one-time question is already open (an earlier command): a paste and an
                    # Enter would land in it. Nothing is sent; it is answered in the session.
                    return Result("confirm", "confirm_in_session")
                if before is None or _DIALOG.search(_bottom(before)):
                    return Result("refused", "dialog_showing")  # nothing sent
                if rc_panel_cursor(before) is not None:
                    return Result("refused", "already_on")  # its status panel is open
                if not await self._type_and_enter(launch, before, text):
                    return Result("failed", "not_submitted_dialog")  # left unsent in the box
                after = await self._screen(launch)
                if after is not None and rc_panel_cursor(after) is not None:
                    await self._leave_panel(launch)  # it was on: the command opened its panel
                    return Result("unexpected", "already_on")
                remote.request(launch.id, "on", datetime.now(UTC), title=name.strip())
            except tmux.TmuxError:
                return Result("failed", "tmux_failed")
            except _StateChangedError:
                return Result("failed", "not_submitted_state_changed")
            except _DraftError:
                return Result("failed", "not_submitted_draft")  # it follows the draft, unsent
            except _GuardError as exc:
                return exc.result
            if after is not None and _CONFIRM_RC.search(_bottom(after)):
                return Result("confirm", "confirm_in_session")  # Claude Code's one-time question
            return Result("requested")

    async def remote_control_off(self, launch: repo.Launch, *, remote: RemoteControl) -> Result:
        """Disconnect Remote Control in a running session. Claude Code has no one-line command
        for it: ``/remote-control`` while connected opens its status panel, whose first choice
        is "Disconnect this session" (002 research F-rc, measured). Only while its latest hook
        says it is on and no change the board asked for is unanswered, read under the session's
        lock. The command is typed like a board message (same guards), unless that very panel is
        already open, then the panel must be on screen exactly as measured, with the cursor on
        "Continue", before any other key. Each key after that (Up, Up, Enter) is sent together
        with the screen read that shows the cursor where it must be ("Continue", then "Show QR
        code", then "Disconnect this session") and no dialog at the bottom. The result is
        "requested": the session's next hook says whether it is off. If the panel does not
        show, Escape only when the verified panel is there and no permission dialog is (Escape
        would deny one: E27), else nothing, and the state is unknown until the next hook (the
        typed command may have turned it on, if it had been off since the last hook). The panel
        is not a permission dialog: no permission, mode or plan is ever answered here
        (Constitution IV). Up is pressed here only (tests/safety/test_launch_modes.py)."""
        if (locked := self._lock_block(launch)) is not None:
            return locked
        # The conversation this action is for, chosen before any wait: one queued behind
        # another action never follows a /clear or /resume into a new conversation.
        key = self.lock_key(launch.id)
        if not self.enabled:
            return Result("refused", "composer_disabled")
        async with self.launch_locks[launch.id], self.locks[key]:
            if (locked := self._lock_block(launch, key)) is not None:
                return locked
            if remote.requested(launch.id) is not None:
                return Result("refused", "rc_requested")
            state = remote.state(launch.id).state
            if state != "on":
                return Result("refused", "not_on" if state == "off" else "rc_unknown")
            blocked = self._idle_block(launch)
            if blocked is not None:
                return blocked

            def at(choice: str) -> Callable[[str], bool]:
                return lambda screen: rc_panel_cursor(screen) == choice

            try:
                before = await self._screen(launch)
                if before is None or _DIALOG.search(_bottom(before)):
                    return Result("refused", "dialog_showing")  # nothing sent
                if rc_panel_cursor(before) is None:
                    if not await self._type_and_enter(launch, before, "/remote-control"):
                        return Result("failed", "not_submitted_dialog")
                    if not await self._panel_at(launch, "Continue"):
                        await self.sleep(SETTLE_SECONDS)  # it may open late: one more look
                        if not await self._panel_at(launch, "Continue"):
                            remote.doubt(launch.id)  # the command may have turned it on
                            return await self._leave_panel(launch)
                elif not await self._panel_at(launch, "Continue"):
                    return await self._leave_panel(launch)
                for choice in ("Continue", "Show QR code"):
                    if not (await self._press_if(launch, at(choice), tmux.press_up))[1]:
                        return await self._leave_panel(launch)
                    await self.sleep(KEY_SETTLE_SECONDS)
                disconnect = at("Disconnect this session")
                if not (await self._press_if(launch, disconnect, tmux.press_enter))[1]:
                    return await self._leave_panel(launch)
                remote.request(launch.id, "off", datetime.now(UTC))
            except tmux.TmuxError:
                return Result("failed", "tmux_failed")
            except _StateChangedError:
                return Result("failed", "not_submitted_state_changed")
            except _DraftError:
                return Result("failed", "not_submitted_draft")  # it follows the draft, unsent
            except _GuardError as exc:
                return exc.result
            return Result("requested", "requested_off")

    async def compact(self, user_id: str, launch: repo.Launch, *, capable: bool) -> Result:
        """006 R2: type Claude Code's ``/compact`` as 002 types ``/remote-control``: only while
        the session is Idle or Ready to review with no request pending, never with a dialog on
        screen, and only when the input box then holds exactly the command (``holds_exactly``;
        a draft refuses with ``not_submitted_draft``, left unsent). ``capable``: the installed
        CLI was measured to run a pasted ``/compact`` (``typed_compact``), else ``too_old``, as
        ``compact_block`` says. "sent" means typed and entered, never that the compaction
        finished (V). Each press past the lock is audited as a message is (who, when, outcome;
        never the text): ``delivered`` when sent."""
        if (locked := self._lock_block(launch)) is not None:
            return locked
        # The conversation this action is for, chosen before any wait: one queued behind
        # another action never follows a /clear or /resume into a new conversation.
        key = self.lock_key(launch.id)
        if not self.enabled:
            return self._audited(user_id, launch, Result("refused", "composer_disabled"))
        if not capable:
            return self._audited(user_id, launch, Result("refused", "too_old"))
        async with self.launch_locks[launch.id], self.locks[key]:
            if (locked := self._lock_block(launch, key)) is not None:
                return locked
            return self._audited(user_id, launch, await self._compact(launch))

    async def _compact(self, launch: repo.Launch) -> Result:
        """``compact`` under the conversation's mutex, already held."""
        blocked = self._idle_block(launch)
        if blocked is not None:
            return blocked
        try:
            before = await self._screen(launch)
            if before is None or _DIALOG.search(_bottom(before)) or shows_choice(before):
                return Result("refused", "dialog_showing")  # nothing sent
            if not await self._type_and_enter(launch, before, COMPACT_TEXT, exact=True):
                return Result("failed", "not_submitted_dialog")  # left unsent in the box
        except tmux.TmuxError:
            return Result("failed", "tmux_failed")
        except _StateChangedError:
            return Result("failed", "not_submitted_state_changed")
        except _DraftError:
            return Result("failed", "not_submitted_draft")  # it follows the draft, unsent
        except _GuardError as exc:
            return exc.result
        return Result("sent")

    def _audited(self, user_id: str, launch: repo.Launch, result: Result) -> Result:
        if result.outcome == "sent":
            outcome = Outcome.DELIVERED
        elif result.outcome == "failed" or result.code == "dialog_showing":
            outcome = Outcome.FAILED
        else:
            outcome = _COMPACT_AUDIT.get(result.code, Outcome.REFUSED_UNKNOWN)
        self._record(user_id, launch.id, outcome, COMPACT_TEXT)
        return result

    def _idle_block(self, launch: repo.Launch) -> Result | None:
        blocked = self._blocked(self.lane_of(launch))
        if blocked is None and repo.pending_request(self.conn, launch.id) is not None:
            blocked = Result(Outcome.REFUSED_WAITING, "waiting_on_me")
        return Result("refused", blocked.code) if blocked is not None else None

    async def _screen(self, launch: repo.Launch) -> str | None:
        """The visible screen (no scrollback), read off the event loop."""
        return await asyncio.to_thread(
            tmux.capture, launch.tmux_session, launch.tmux_window, history=0
        )

    async def _press_if(
        self,
        launch: repo.Launch,
        check: Callable[[str], bool],
        press: Callable[[str, str], None],
    ) -> tuple[str | None, bool]:
        """The last screen read and its key, together, off the event loop: ``press`` only when
        the screen is readable, shows no dialog at its bottom and passes ``check``. Returns that
        screen and whether the key went."""
        s, w = launch.tmux_session, launch.tmux_window
        loop = asyncio.get_running_loop()

        def look_then_press() -> tuple[str | None, bool]:
            screen = tmux.capture(s, w, history=0)
            if screen is None or _DIALOG.search(_bottom(screen)) or not check(screen):
                return screen, False
            self._guard_from(loop, launch)  # binding and lock, read again right before the key
            press(s, w)
            return screen, True

        return await asyncio.to_thread(look_then_press)

    async def _type_and_enter(
        self,
        launch: repo.Launch,
        before: str,
        text: str,
        *,
        command: bool = True,
        exact: bool = False,
        message: bool = False,
    ) -> bool:
        """Text typed like a board message: one bracketed paste, seen in the input box with no
        dialog showing, the session still idle, then one Enter. A ``command`` must start the
        box (``holds_only``), an ``exact`` one must be all it holds (``holds_exactly``), else
        ``_DraftError``: it would join what was typed there. False: left unsent. The tmux calls
        run off the event loop; the last screen read and the Enter run together."""
        s, w = launch.tmux_session, launch.tmux_window
        loop = asyncio.get_running_loop()

        def guarded_paste() -> None:
            self._guard_from(loop, launch)
            tmux.paste(s, text, w)

        await asyncio.to_thread(guarded_paste)
        await self.sleep(SETTLE_SECONDS)
        if self._blocked(self.lane_of(launch), message=message) is not None:
            raise _StateChangedError
        draft: list[bool] = []

        def ready(screen: str) -> bool:
            if not shows_pasted(before, screen, text):
                return False
            alone = holds_exactly(screen, text) if exact else holds_only(screen, text)
            if (command or exact) and not alone:
                draft.append(True)
                return False
            return True

        _, entered = await self._press_if(launch, ready, tmux.press_enter)
        if draft:
            raise _DraftError
        if not entered:
            return False
        if command or exact:
            await self.sleep(SETTLE_SECONDS)
        return True

    async def _panel_at(self, launch: repo.Launch, choice: str) -> bool:
        screen = await self._screen(launch)
        return screen is not None and rc_panel_cursor(screen) == choice

    async def _leave_panel(self, launch: repo.Launch) -> Result:
        """Not the panel as expected: close it with Escape only if what sits at the bottom is the
        verified panel itself (its title, its three choices with one cursor, its footer) and no
        permission dialog shows (an Escape would deny it, E27), else press nothing."""
        if repo.pending_request(self.conn, launch.id) is not None:
            return Result("refused", "rc_panel_unexpected")
        _, escaped = await self._press_if(
            launch, lambda screen: rc_panel_cursor(screen) is not None, tmux.press_escape
        )
        if escaped:
            self.escaped[launch.id] = self.clock()
        return Result("refused", "rc_panel_unexpected")

    async def answer(
        self, user_id: str, launch: repo.Launch, request: str, decision: str, digest: str,
        *, enabled: bool,
    ) -> Result:  # fmt: skip
        """Constitution IV, the explicit-answer exception (FR-100 to FR-102): deliver one user's
        "Allow once" (Enter, E16) or "Deny" (Escape, E27) to ONE pending request, only if it is
        still the request they saw, for the exact command they were shown (``digest``), and the
        screen shows the very dialog that asked it (same fingerprint), read twice right before
        the key with "Yes" selected. Residual risk (stated in the constitution): a person
        pressing keys in the same terminal at the same instant. Refused first while the
        conversation is locked on the board (006 R3): it is then answered in the session."""
        if (locked := self._lock_block(launch)) is not None:
            return locked
        # The conversation this action is for, chosen before any wait: one queued behind
        # another action never follows a /clear or /resume into a new conversation.
        key = self.lock_key(launch.id)
        if not enabled:
            return Result("refused", "answering_disabled")
        if decision not in ("allow", "deny"):
            return Result("refused", "bad_request")
        if launch.hook_token_hash is None:
            return Result("refused", "unverified_session")  # its events are not proven
        async with self.launch_locks[launch.id], self.locks[key]:
            if (locked := self._lock_block(launch, key)) is not None:
                return locked
            if self.lane_of(launch) is not Lane.WAITING_ON_ME:
                return Result("refused", "not_waiting")
            pending = repo.pending_request(self.conn, launch.id)
            if pending is None or pending[0] != request:
                return Result("refused", "request_changed")
            command = repo.dialog_command(self.conn, request)
            expected = repo.dialog_fingerprint(self.conn, request)
            if command is None or expected is None or pending[1] is None:
                return Result("refused", "dialog_unseen")
            if digest != command_digest(command):
                return Result("refused", "request_changed")  # not what this user was shown
            tool = pending[1]
            # Reserve this request's one answer first, so nothing slow (the database) can sit
            # between the last screen read and the key. A refusal below gives it back.
            try:
                self.conn.execute(
                    "INSERT INTO permission_answer (id, request_id, launch_id, user_id, decision,"
                    " outcome, answered_at) VALUES (?, ?, ?, ?, ?, 'sending', ?)",
                    (new_id(), request, launch.id, user_id, decision, now()),
                )
            except sqlite3.IntegrityError:
                return Result("refused", "already_answered")

            def outcome(value: str) -> None:
                self.conn.execute(
                    "UPDATE permission_answer SET outcome = ? WHERE request_id = ?",
                    (value, request),
                )

            def same_dialog() -> bool:
                screen = tmux.capture(launch.tmux_session, launch.tmux_window, history=0)
                dialog = parse_dialog(screen, tool, command) if screen is not None else None
                return dialog is not None and dialog.fingerprint == expected and dialog.yes_selected

            loop = asyncio.get_running_loop()

            def reads_then_key() -> bool:
                """Two reads, then at once the key, together on a worker thread (review W2)."""
                if not (same_dialog() and same_dialog()):
                    return False
                self._guard_from(loop, launch)  # binding and lock, read again before the key
                if decision == "allow":
                    tmux.press_enter(launch.tmux_session, launch.tmux_window)
                else:
                    self.escaped[launch.id] = self.clock()
                    tmux.press_escape(launch.tmux_session, launch.tmux_window)
                return True

            try:
                if not await asyncio.to_thread(reads_then_key):
                    self.conn.execute(
                        "DELETE FROM permission_answer WHERE request_id = ?", (request,)
                    )
                    return Result("refused", "dialog_unclear")  # nothing sent: may be retried
                await self.sleep(SETTLE_SECONDS)
                after = await self._screen(launch)
            except _GuardError as exc:
                self.conn.execute("DELETE FROM permission_answer WHERE request_id = ?", (request,))
                return exc.result  # nothing sent: the request's one answer is given back
            except tmux.TmuxError:
                outcome("failed")
                return Result("failed", "tmux_failed")
            still = parse_dialog(after, tool, command) if after is not None else None
            gone = after is not None and (still is None or still.fingerprint != expected)
            outcome("answered" if gone else "uncertain")
            if gone:
                # Observed by Rubban itself: the dialog left the screen after its answer. The
                # card moves on now, instead of waiting for a hook that may not come (E27).
                repo.add_observation(
                    self.conn, launch_id=launch.id, source="board:answer",
                    kind=BOARD_ALLOWED if decision == "allow" else BOARD_DENIED,
                    prompt_id=repo.request_prompt(self.conn, request),
                )  # fmt: skip
                repo.forget_dialogs(self.conn, launch.id, keep=None)  # the command goes now
            return Result("answered" if gone else "uncertain")


def block_reason(enabled: bool, lane: Lane, *, locked: bool = False) -> str | None:
    """Why the composer is unavailable for a card, or None when it can be used. A locked
    conversation (006) says so first, as on every action that types into it."""
    if locked:
        return "locked"
    if not enabled:
        return "composer_disabled"
    blocked = Composer._blocked(lane, message=True)  # pyright: ignore[reportPrivateUsage]
    return blocked.code if blocked else None


def remote_control_block(
    enabled: bool,
    lane: Lane,
    *,
    state: str,
    waiting: bool,
    turn_on: bool = True,
    requested: bool = False,
    started_on: bool = False,
    locked: bool = False,
) -> str | None:
    """Why Remote Control cannot be turned on (or, ``turn_on=False``, off) from the board now, or
    None when it can. ``state`` is what the session's latest hook said: on, off or unknown (on is
    allowed while unknown, unless the session was ``started_on`` with it: then it is most likely
    on, and the command would only open its panel; off only while on); ``requested``: a change
    the board asked for has no later hook yet (RemoteControl.requested)."""
    if locked:
        return "locked"
    if not enabled:
        return "composer_disabled"
    if requested:
        return "rc_requested"
    if turn_on and state == "on":
        return "already_on"
    if turn_on and state == "unknown" and started_on:
        return "rc_unknown"
    if not turn_on and state != "on":
        return "not_on" if state == "off" else "rc_unknown"
    if waiting:
        return "waiting_on_me"
    blocked = Composer._blocked(lane)  # pyright: ignore[reportPrivateUsage]  # same module
    return blocked.code if blocked else None


def interrupt_block(enabled: bool, lane: Lane, *, locked: bool = False) -> str | None:
    """Why Interrupt is unavailable for a card, or None when it can be used."""
    if locked:
        return "locked"
    if not enabled:
        return "composer_disabled"
    if lane is Lane.WAITING_ON_ME:
        return "waiting_on_me"  # Escape would deny the pending request (E27)
    if lane is Lane.OFFLINE:
        return "offline"
    return None if lane is Lane.WORKING else "not_working"


# 006: why each new action is unavailable for a card, or None. Block precedence, as the board
# reads it (006 data-model "Block precedence"): locked > composer_disabled > the action's own
# fixed precondition (not_rate_limited for Retry, too_old for Compact and Attach) >
# waiting_on_me > lane reasons. Restart is a lifecycle action and ignores the first two.


def retry_block(
    enabled: bool, lane: Lane, *, locked: bool, waiting: bool, rate_limited: bool
) -> str | None:
    """Retry sends "continue" only to a Rate-limited session, through the composer's guards."""
    if locked:
        return "locked"
    if not enabled:
        return "composer_disabled"
    if not rate_limited:
        return "not_rate_limited"
    if waiting:
        return "waiting_on_me"
    blocked = Composer._blocked(lane)  # pyright: ignore[reportPrivateUsage]  # same module
    return blocked.code if blocked else None


def compact_block(
    enabled: bool, lane: Lane, *, locked: bool, waiting: bool, capable: bool
) -> str | None:
    """Compact types `/compact` only while idle with nothing asked, on a CLI measured to run it
    (``typed_compact``). A dialog or a draft is seen on screen at the press, never here."""
    if locked:
        return "locked"
    if not enabled:
        return "composer_disabled"
    if not capable:
        return "too_old"
    if waiting:
        return "waiting_on_me"
    blocked = Composer._blocked(lane)  # pyright: ignore[reportPrivateUsage]  # same module
    return blocked.code if blocked else None


def attach_block(enabled: bool, *, locked: bool, capable: bool, conversation: bool) -> str | None:
    """An upload needs a conversation to keep it under, and a CLI measured to read an image
    named by path (``image_path_read``). The lane is the send's business, not the upload's."""
    if locked:
        return "locked"
    if not enabled:
        return "composer_disabled"
    if not capable:
        return "too_old"
    return None if conversation else "no_conversation"
