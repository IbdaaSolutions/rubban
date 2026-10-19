"""Board composer: type into the real session from the board (FR-052, FR-065; research R7, E16).

Measured (E16): a bracketed paste never answers a permission dialog; a bare Enter approves it.
So delivery is: the session must be idle (Ready to review / Idle — an idle session starts no
tool calls of its own) -> per-session lock -> one bracketed paste -> look at the screen: no
permission/trust dialog showing -> re-check the state -> exactly one Enter. Anything else
refuses and says why. Off unless ``[composer] enabled`` (the maintainer's decision, G002).

This module is the only place allowed to press Enter in a session
(tests/safety/test_enter_is_guarded.py).
"""

from __future__ import annotations

import asyncio
import re
import sqlite3
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from rubban.launch import tmux
from rubban.service.state import Lane, derive
from rubban.store import repo
from rubban.store.db import new_id, now

MAX_CHARS = 8000
SETTLE_SECONDS = 0.4
# Any of these on screen means a dialog is open: never press Enter (research E8, E16).
_DIALOG = re.compile(
    r"Do you want to proceed\?|Esc to cancel|Yes, I trust this folder|Do you want to make this edit"
)
SENDABLE = {Lane.READY_TO_REVIEW, Lane.IDLE}


class Outcome:
    DELIVERED = "delivered"
    REFUSED_WAITING = "refused_waiting"
    REFUSED_OFFLINE = "refused_offline"
    REFUSED_UNKNOWN = "refused_unknown"
    REFUSED_DISABLED = "refused_disabled"
    FAILED = "failed"


@dataclass(frozen=True)
class Result:
    outcome: str
    code: str  # stable error/result code for the board's catalogue


@dataclass
class Composer:
    conn: sqlite3.Connection
    enabled: bool
    locks: dict[str, asyncio.Lock] = field(default_factory=lambda: defaultdict(asyncio.Lock))
    sleep: Callable[[float], object] = asyncio.sleep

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
            "INSERT INTO composer_entry (id, user_id, launch_id, sent_at, outcome, text)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (new_id(), user_id, launch_id, now(), outcome, text),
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
                tmux.paste(launch.tmux_session, text, launch.tmux_window)
                await self.sleep(SETTLE_SECONDS)  # type: ignore[misc]
                screen = tmux.capture(launch.tmux_session, launch.tmux_window, history=40)
                if screen is None or _DIALOG.search(screen):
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


def block_reason(enabled: bool, lane: Lane) -> str | None:
    """Why the composer is unavailable for a card, or None when it can be used."""
    if not enabled:
        return "composer_disabled"
    blocked = Composer._blocked(lane)  # pyright: ignore[reportPrivateUsage]
    return blocked.code if blocked else None
