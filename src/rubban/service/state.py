"""Observations -> card state -> lane. Pure functions (data-model.md; Constitution V).

Only what was observed counts. Hook events are *activity*; tmux checks are *liveness*, which
decides Offline but never makes activity look fresh. Anything the rules cannot place is Unknown
with a reason, never a guess.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum


class Lane(StrEnum):
    WORKING = "working"
    WAITING_ON_ME = "waiting_on_me"
    READY_TO_REVIEW = "ready_to_review"
    IDLE = "idle"
    OFFLINE = "offline"
    UNKNOWN = "unknown"


LIVENESS = frozenset({"pane_alive", "pane_dead", "trust_dialog"})
REQUESTS = frozenset(
    {
        "permission_requested",
        "notified:permission_prompt",
        "notified:elicitation_dialog",
        "notified:agent_needs_input",
    }
)
# Rubban's own answer from the board, observed by the dialog leaving the screen (Constitution
# IV, explicit-answer exception): allowing resumes the turn; denying interrupts it and the
# session waits at its input prompt (research E27).
BOARD_ALLOWED = "permission_answered"
BOARD_DENIED = "permission_denied_by_board"
# The board's Interrupt, observed by Rubban itself: the screen showed the turn stopped and the
# input prompt back. Claude Code runs no Stop hook on an interrupt (hooks docs, INFERRED for this
# path: research F-esc), so without it the card would stay Working.
BOARD_INTERRUPTED = "turn_interrupted_by_board"
RESUMED = frozenset(
    {"tool_started", "tool_completed", "permission_denied", BOARD_ALLOWED, BOARD_DENIED}
)
TURN_ACTIVITY = frozenset(
    {"prompt_submitted", "tool_started", "tool_completed", BOARD_ALLOWED, "permission_denied",
     "subagent_started", "subagent_stopped"}
)  # fmt: skip
TURN_END = frozenset({"turn_ended", "turn_failed", BOARD_DENIED, BOARD_INTERRUPTED})

NO_SIGNAL_GRACE = timedelta(seconds=20)
STALE_WORKING = timedelta(minutes=30)
STALE_TOOL = timedelta(minutes=120)


@dataclass(frozen=True)
class Obs:
    kind: str
    source: str
    at: datetime
    prompt_id: str | None = None
    origin: str | None = None
    detail: str | None = None  # e.g. notification type, end reason, error class
    tool: str | None = None  # the tool a tool or permission event is about, when reported


@dataclass(frozen=True)
class Card:
    lane: Lane
    reason: str | None
    source: str | None
    observed_at: datetime | None
    error: bool = False
    origin: str | None = None  # what started the current turn: user / message:<sender>

    def acting_lane(self) -> Lane:
        """The lane actions go by: a stale session is taken as still working, so a message
        can still be sent to it (as to a working one) instead of no way to reach it."""
        return Lane.WORKING if self.lane is Lane.UNKNOWN and self.reason == "stale" else self.lane

    def age_seconds(self, now: datetime) -> int | None:
        return (
            None
            if self.observed_at is None
            else max(0, int((now - self.observed_at).total_seconds()))
        )


def _card(
    lane: Lane, reason: str | None, o: Obs | None, *, error: bool = False, origin: str | None = None
) -> Card:
    return Card(lane, reason, o.source if o else None, o.at if o else None, error, origin)


def moves_past(kind: str, tool: str | None, request_tool: str | None) -> bool:
    """Whether an event after a permission request means that request is no longer pending.
    Another tool's events (parallel tools, subagents) do not; anything else does. The one rule
    for both the lane and the request the board offers to answer (akhiq T090 cycles 4-5)."""
    if kind not in ("tool_started", "tool_completed"):
        return True
    return request_tool is None or tool is None or tool == request_tool


def derive(
    obs: list[Obs],
    *,
    launched_at: datetime,
    ended_at: datetime | None,
    last_opened_at: datetime | None,
    now: datetime,
) -> Card:
    """The card for one session as seen by one user."""
    ordered = sorted(obs, key=lambda o: o.at)
    liveness = [o for o in ordered if o.kind in LIVENESS]
    activity = [o for o in ordered if o.kind not in LIVENESS]
    last_live = liveness[-1] if liveness else None

    # 1. Offline: the process is gone, whatever the last hook said.
    ended = next((o for o in reversed(activity) if o.kind == "session_ended"), None)
    if ended_at is not None:
        return Card(Lane.OFFLINE, "stopped", "rubban", ended_at)
    if last_live is not None and last_live.kind == "pane_dead":
        return _card(Lane.OFFLINE, "pane_not_running", last_live)
    if ended is not None and not any(
        o.at > ended.at and o.kind == "session_started" for o in activity
    ):
        return _card(Lane.OFFLINE, ended.detail or "session_ended", ended)

    started = [o for o in activity if o.kind == "session_started"]
    if started:
        # A new conversation in the same session (/clear, resume) starts with SessionStart;
        # only what happened since then describes the current conversation.
        current_start = started[-1].at
        activity = [o for o in activity if o.at >= current_start]
    if not activity:
        if last_live is not None and last_live.kind == "trust_dialog":
            return _card(Lane.WAITING_ON_ME, "trust_dialog", last_live)
        if now - launched_at > NO_SIGNAL_GRACE:
            return Card(Lane.UNKNOWN, "no_signal", last_live.source if last_live else None,
                        last_live.at if last_live else None)  # fmt: skip
        return Card(Lane.UNKNOWN, "starting", None, None)

    # Turn boundaries. Where events carry a prompt_id, a turn is matched by id, never by
    # arrival time: async hooks can deliver Stop(A) after prompt B, or Stop(X) before prompt X.
    ends = [o for o in activity if o.kind in TURN_END]
    ended_ids = {o.prompt_id for o in ends if o.prompt_id}
    last_end = ends[-1] if ends else None
    last_end_at = last_end.at if last_end else None

    # Turns run one at a time, so a turn that ended closes every prompt submitted before its own:
    # Claude Code may take two queued prompts as one turn and end only the later id.
    asked_at = {
        o.prompt_id: o.at
        for o in reversed(activity)
        if o.kind == "prompt_submitted" and o.prompt_id
    }
    last_ended_ask = max((asked_at[i] for i in ended_ids if i in asked_at), default=None)

    def is_open(o: Obs) -> bool:
        if o.prompt_id:
            asked = asked_at.get(o.prompt_id, o.at)
            later = last_ended_ask is None or asked > last_ended_ask
            return o.prompt_id not in ended_ids and later
        return last_end_at is None or o.at > last_end_at

    def counts(o: Obs) -> bool:
        # A subagent's event under a prompt never submitted here (a background subagent of a
        # turn that already ended) opens no turn (MEASURED: SubagentStop 2 s after Stop, its
        # prompt_id seen nowhere else, left a finished lead "working", then stale).
        return not (o.kind.startswith("subagent_") and o.prompt_id and o.prompt_id not in asked_at)

    open_acts = [o for o in activity if o.kind in TURN_ACTIVITY and is_open(o) and counts(o)]
    last_prompt = next((o for o in reversed(activity) if o.kind == "prompt_submitted"), None)
    origin = last_prompt.origin if last_prompt else None

    # 2. Waiting on me: a request after the turn began, not yet answered.
    requests = [o for o in activity if o.kind in REQUESTS and is_open(o)]
    if requests:
        req = requests[-1]
        # Another tool finishing (parallel tools, subagents) does not answer this request: only
        # its own tool's events, or an explicit answer, do (akhiq T090 cycle 4 E1).
        answered = any(
            o.kind in RESUMED and o.at > req.at and moves_past(o.kind, o.tool, req.tool)
            for o in activity
        )
        if not answered:
            return _card(Lane.WAITING_ON_ME, req.kind.removeprefix("notified:"), req, origin=origin)

    # 3. Working: turn activity after the last end.
    if open_acts:
        latest = open_acts[-1]
        running_tool = latest.kind == "tool_started"
        limit = STALE_TOOL if running_tool else STALE_WORKING
        if now - latest.at > limit:
            return _card(Lane.UNKNOWN, "stale", latest, origin=origin)
        reason = "tool_running" if running_tool else None
        return _card(Lane.WORKING, reason, latest, origin=origin)

    # 4/5. The last turn ended (or failed).
    if last_end is not None:
        failed = last_end.kind == "turn_failed"
        seen = last_opened_at is not None and last_opened_at >= last_end.at
        lane = Lane.IDLE if seen else Lane.READY_TO_REVIEW
        reason = (last_end.detail or "turn_failed") if failed else None
        return _card(lane, reason, last_end, error=failed, origin=origin)

    # Started, no turn yet: idle and waiting for its first instruction.
    if started:
        return _card(Lane.IDLE, "no_turn_yet", started[-1])

    return _card(Lane.UNKNOWN, "conflict", activity[-1])
