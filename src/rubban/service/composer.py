"""Board composer: type into the real session from the board (FR-052, FR-065; research R7, E16).

Measured (E16): a bracketed paste never answers a permission dialog; a bare Enter approves it.
So delivery is: the session must be idle (Ready to review / Idle — an idle session starts no
tool calls of its own) -> per-session lock -> one bracketed paste -> look at the screen: the
pasted text newly appears in the input box at the bottom of the visible screen (positive
evidence, research R7: scrollback never counts) and no
permission/trust dialog is showing -> re-check the state -> exactly one Enter. An unreadable or
unrecognised screen refuses. Text with control characters is refused before anything is sent:
an Escape could end the bracketed paste early and turn the rest into keystrokes. Off unless
``[composer] enabled`` (the maintainer's decision, G002). The record keeps who, where, when and
the outcome, never the text.

This module is the only place allowed to press Enter or Escape in a session
(tests/safety/test_enter_is_guarded.py). Answering a permission request from the board is the
one narrow, opt-in exception to Constitution IV (``Composer.answer``).
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import sqlite3
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from rubban.launch import tmux
from rubban.service.state import BOARD_ALLOWED, BOARD_DENIED, Lane, derive
from rubban.store import repo
from rubban.store.db import new_id, now

MAX_CHARS = 8000
SETTLE_SECONDS = 0.4
# Any of these on screen means a dialog is open: never press Enter (research E8, E16).
_DIALOG = re.compile(
    r"Do you want to proceed\?|Esc to cancel|Yes, I trust this folder|Do you want to make this edit"
)
SENDABLE = {Lane.READY_TO_REVIEW, Lane.IDLE}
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
_RULE = re.compile(r"^\u2500{10,}\s*$")  # the dialog's own rule: column 0
_DASHED = re.compile(r"^\s*\u254c{10,}\s*$")
_FOOTER_LINE = re.compile(r"^\s*Esc to cancel\b")
_QUESTION_LINE = re.compile(r"^\s*Do you want to proceed\?\s*$")
_OPTION = re.compile(r"^\s*(\u276f\s*)?(\d+)\.\s+(\S.*?)\s*$")
_ASKING = re.compile(r"Do you want to proceed\?")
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


def remember_dialog(conn: sqlite3.Connection, launch: repo.Launch) -> None:
    """Bind the pending request to the dialog showing its command (called by the reconciler).
    Answering later requires that same dialog, so a request never answers another one."""
    pending = repo.pending_request(conn, launch.id)
    # Only the request pending now keeps its command; nothing else is kept (VI v1.4.0).
    repo.forget_dialogs(conn, launch.id, keep=pending[0] if pending else None)
    if pending is None or pending[1] is None:
        return
    command = repo.dialog_command(conn, pending[0])
    if command is None or repo.dialog_fingerprint(conn, pending[0]) is not None:
        return
    screen = tmux.capture(launch.tmux_session, launch.tmux_window, history=0)
    dialog = parse_dialog(screen, pending[1], command) if screen is not None else None
    if dialog is not None:
        repo.remember_dialog(conn, pending[0], dialog.fingerprint)


@dataclass(frozen=True)
class Result:
    outcome: str
    code: str  # stable error/result code for the board's catalogue


@dataclass
class Composer:
    conn: sqlite3.Connection
    enabled: bool
    locks: dict[str, asyncio.Lock] = field(default_factory=lambda: defaultdict(asyncio.Lock))
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep

    def lane_of(self, launch: repo.Launch) -> Lane:
        return derive(
            repo.observations(self.conn, launch.id),
            launched_at=launch.started_at,
            ended_at=launch.ended_at,
            last_opened_at=None,
            now=datetime.now(UTC),
        ).lane

    def _record(self, user_id: str, launch_id: str, outcome: str, text: str) -> None:
        self.conn.execute(
            "INSERT INTO composer_entry (id, user_id, launch_id, sent_at, outcome, text, chars)"
            " VALUES (?, ?, ?, ?, ?, '', ?)",
            (new_id(), user_id, launch_id, now(), outcome, len(text)),
        )

    @staticmethod
    def _blocked(lane: Lane) -> Result | None:
        if lane in SENDABLE:
            return None
        if lane is Lane.WAITING_ON_ME:
            return Result(Outcome.REFUSED_WAITING, "waiting_on_me")
        if lane is Lane.OFFLINE:
            return Result(Outcome.REFUSED_OFFLINE, "offline")
        if lane is Lane.WORKING:
            return Result(Outcome.REFUSED_UNKNOWN, "working")
        return Result(Outcome.REFUSED_UNKNOWN, "unknown")

    async def deliver(self, user_id: str, launch: repo.Launch, text: str) -> Result:
        if not self.enabled:
            self._record(user_id, launch.id, Outcome.REFUSED_DISABLED, text)
            return Result(Outcome.REFUSED_DISABLED, "composer_disabled")
        async with self.locks[launch.id]:
            blocked = self._blocked(self.lane_of(launch))
            if blocked is not None:
                self._record(user_id, launch.id, blocked.outcome, text)
                return blocked
            try:
                before = tmux.capture(launch.tmux_session, launch.tmux_window, history=0)
                tmux.paste(launch.tmux_session, text, launch.tmux_window)
                await self.sleep(SETTLE_SECONDS)
                screen = tmux.capture(launch.tmux_session, launch.tmux_window, history=0)
                if (
                    before is None
                    or screen is None
                    or _DIALOG.search(_bottom(screen))  # a dialog where the input box should be
                    or not shows_pasted(before, screen, text)
                ):
                    # The text sits in the input box unsent; the user can review it in the session.
                    self._record(user_id, launch.id, Outcome.FAILED, text)
                    return Result(Outcome.FAILED, "not_submitted_dialog")
                blocked = self._blocked(self.lane_of(launch))
                if blocked is not None:
                    self._record(user_id, launch.id, Outcome.FAILED, text)
                    return Result(Outcome.FAILED, "not_submitted_state_changed")
                tmux.press_enter(launch.tmux_session, launch.tmux_window)
            except tmux.TmuxError:
                self._record(user_id, launch.id, Outcome.FAILED, text)
                return Result(Outcome.FAILED, "tmux_failed")
            self._record(user_id, launch.id, Outcome.DELIVERED, text)
            return Result(Outcome.DELIVERED, "delivered")

    async def answer(
        self, user_id: str, launch: repo.Launch, request: str, decision: str, digest: str,
        *, enabled: bool,
    ) -> Result:  # fmt: skip
        """Constitution IV, the explicit-answer exception (FR-100 to FR-102): deliver one user's
        "Allow once" (Enter, E16) or "Deny" (Escape, E27) to ONE pending request, only if it is
        still the request they saw, for the exact command they were shown (``digest``), and the
        screen shows the very dialog that asked it (same fingerprint), read twice right before
        the key with "Yes" selected. Residual risk (stated in the constitution): a person
        pressing keys in the same terminal at the same instant."""
        if not enabled:
            return Result("refused", "answering_disabled")
        if decision not in ("allow", "deny"):
            return Result("refused", "bad_request")
        if launch.hook_token_hash is None:
            return Result("refused", "unverified_session")  # its events are not proven
        async with self.locks[launch.id]:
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

            try:
                if not (same_dialog() and same_dialog()):  # two reads, then at once the key
                    self.conn.execute(
                        "DELETE FROM permission_answer WHERE request_id = ?", (request,)
                    )
                    return Result("refused", "dialog_unclear")  # nothing sent: may be retried
                if decision == "allow":
                    tmux.press_enter(launch.tmux_session, launch.tmux_window)
                else:
                    tmux.press_escape(launch.tmux_session, launch.tmux_window)
                await self.sleep(SETTLE_SECONDS)
                after = tmux.capture(launch.tmux_session, launch.tmux_window, history=0)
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
            return Result("answered" if gone else "uncertain", "answered" if gone else "uncertain")


def block_reason(enabled: bool, lane: Lane) -> str | None:
    """Why the composer is unavailable for a card, or None when it can be used."""
    if not enabled:
        return "composer_disabled"
    blocked = Composer._blocked(lane)  # pyright: ignore[reportPrivateUsage]  # same module
    return blocked.code if blocked else None
