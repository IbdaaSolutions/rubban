"""One project's summary (data-model "Project summary", FR-022), without the board.

The board's Home (``live.project_summary``) and the CLI (``rub status --all``, ``rub project
list``) compute it here, so both report the same state and needs-you count.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime

from rubban.config import models as cfg
from rubban.service import auth, usage
from rubban.service.composer import retry_block
from rubban.service.ingest import from_board
from rubban.service.state import Card, Obs, derive
from rubban.store import repo, tickets

NEEDS_YOU = ("waiting_on_me", "ready_to_review")


def public_origin(origin: str | None) -> str | None:
    """A turn's origin as the board sees it: ``user``, ``message:<name>`` for a sender Rubban
    named (the lead or a member), else ``message:``. A sender's socket path never leaves."""
    if origin is None or not origin.startswith("message:"):
        return origin
    name = origin.removeprefix("message:")
    return origin if name == "lead" or cfg.SLUG_RE.fullmatch(name) else "message:"


def turn_from(
    conn: sqlite3.Connection, launch: repo.Launch, card: Card, obs: list[Obs]
) -> dict[str, str | None] | None:
    """Who the turn the session is on answers: ``board`` (a message delivered from the board),
    ``session`` (typed in the session: its terminal or the Claude app), ``lead``, ``member``
    (with its name) or ``other`` (another session Rubban cannot name). A prompt a board message
    produced is the board's whatever its text says: a board user typing a cross-session wrapper
    never makes it the lead's (akhiq review E2). ``obs``: the launch's observations, as loaded
    for its card. Null unless the card is Working or Waiting on me. Shared by cards and
    summaries (005), so both always say the same."""
    if card.lane.value not in ("working", "waiting_on_me"):
        return None
    origin = public_origin(card.origin)
    if origin is None:
        return None
    asked = max((o.at for o in obs if o.kind == "prompt_submitted"), default=None)
    if asked is not None and from_board(conn, launch.id, asked):
        return {"kind": "board", "name": None}
    if origin.startswith("message:"):
        name = origin.removeprefix("message:")
        if not name:
            return {"kind": "other", "name": None}
        return (
            {"kind": "lead", "name": None} if name == "lead" else {"kind": "member", "name": name}
        )
    return None if asked is None else {"kind": "session", "name": None}


def needs_you(card: Card) -> bool:
    """The one "needs you" rule, the same as the board header's (``live.tsx`` needsYou):
    waiting, ready to review, a failed turn, or a session with no signal (not merely starting)."""
    return (
        card.lane.value in NEEDS_YOU
        or card.error
        or (card.lane.value == "unknown" and card.reason != "starting")
    )


# The session control a surface offers for a launch: the web terminal's state and its Remote
# Control link (``live.session_control``). Only the service knows them; the CLI passes none.
Control = Callable[[repo.Launch, Card], tuple[str, str | None]]


def lock_json(
    conn: sqlite3.Connection,
    conversation_id: str | None,
    names: dict[str, tuple[str, bool]] | None = None,
) -> dict[str, object] | None:
    """Who locked the conversation against typing from the board, and when (006 FR-008); null
    while it is not locked. ``by`` is the user's display name; ``names``
    (``auth.display_names``) lets a list read them once. Cards and summaries share it."""
    lock = repo.open_lock(conn, conversation_id) if conversation_id else None
    if lock is None:
        return None
    names = auth.display_names(conn) if names is None else names
    name, removed = names.get(lock.locked_by, (None, False))
    return {"by": name, "by_removed": removed, "at": lock.locked_at}


def _when(at: datetime | None) -> str | None:
    return at.isoformat() if at else None


UNKNOWN_MODE: dict[str, object] = {"value": None, "source": None, "at": None, "age_seconds": None}


def launch_permission_mode(launch: repo.Launch, now: datetime) -> dict[str, object]:
    """A launch's mode as its own hooks last reported it (``permission_mode``: every hook but
    SessionStart and SessionEnd, 010 T060 MEASURED), with when; unknown before one. Shown only:
    nothing reads it to press a key or switch a mode (Constitution IV)."""
    if not launch.permission_mode or not launch.permission_mode_at:
        return dict(UNKNOWN_MODE)
    at = datetime.fromisoformat(launch.permission_mode_at)
    age = max(0, int((now - at).total_seconds()))
    # Named like every other state's source ("hook:Stop"); "hook" alone for a mode recorded
    # before the event was kept (schema v17).
    event = launch.permission_mode_event
    source = f"hook:{event}" if event else "hook"
    return {"value": launch.permission_mode, "source": source, "at": launch.permission_mode_at,
            "age_seconds": age}  # fmt: skip


def card_permission_mode(launch: repo.Launch, card: Card, now: datetime) -> dict[str, object]:
    """As a card, the queue and a project's sessions show it (010 FR-021): unknown once the
    session is not running, since nothing then vouches for any mode (Constitution V)."""
    if card.lane.value == "offline":
        return dict(UNKNOWN_MODE)
    return launch_permission_mode(launch, now)


def _state(
    conn: sqlite3.Connection,
    launch: repo.Launch,
    card: Card,
    obs: list[Obs],
    now: datetime,
    control: Control | None,
    *,
    composer_enabled: bool,
    names: dict[str, tuple[str, bool]],
) -> dict[str, object]:
    """What a summary says about one running session: its state with source and age
    (Constitution V), who its turn answers, and its session control. Never a command, a digest
    or any tool input (Principle VI): the tool is named only while a request waits on it. 006:
    its conversation's lock and why Retry cannot be pressed, computed as its card does."""
    terminal, link = control(launch, card) if control else (None, None)
    request = repo.pending_request(conn, launch.id)  # once: the tool and Retry both read it
    pending = request if card.lane.value == "waiting_on_me" else None
    lock = lock_json(conn, repo.launch_conversation_of(conn, launch.id), names)
    asking = request is not None
    retry = retry_block(
        composer_enabled, card.lane, locked=lock is not None, waiting=asking,
        rate_limited=card.error and card.reason == "rate_limit",
    )  # fmt: skip
    return {
        "name": launch.name, "lane": card.lane.value, "card": launch.id, "kind": launch.kind,
        "reason": card.reason, "error": card.error, "source": card.source,
        "observed_at": _when(card.observed_at), "age_seconds": card.age_seconds(now),
        "tool": pending[1] if pending else None, "turn_from": turn_from(conn, launch, card, obs),
        "terminal_state": terminal, "remote_control_url": link,
        "session_lock": lock, "retry_block_reason": retry,
        # 008, as on the card: when a Rate-limited session's full plan window resets.
        "rate_limit_resets_at": usage.session_reset(conn, launch, card),
        # 010 FR-021, as on the card: the mode its own hooks last reported, with source and age.
        "permission_mode": card_permission_mode(launch, card, now),
    }  # fmt: skip


_NEVER = datetime.min.replace(tzinfo=UTC)


def _queue_order(item: dict[str, object]) -> tuple[bool, bool, datetime]:
    """Waiting on me first, then oldest first; no observation last (005 data-model). Compared
    as instants, never as ISO text: offsets and fractional digits differ between writers."""
    at = item["observed_at"]
    when = datetime.fromisoformat(at) if isinstance(at, str) else None
    return item["lane"] != "waiting_on_me", when is None, when or _NEVER


def project_summary(
    conn: sqlite3.Connection,
    name: str,
    ws: cfg.Workspace | None,
    user_id: str | None,
    space: str | None = None,
    control: Control | None = None,
    composer_enabled: bool = False,
) -> dict[str, object]:
    """Whether a project's sessions run, how many need ``user_id``, and when anything last
    happened. ``ws`` is None when the project's definition cannot be read; ``space`` is the space
    it is in (None: none), so a board groups without another call (FR-061). ``control`` says
    each session's terminal state and Remote Control link (null without it).
    ``composer_enabled``: the service's ``[composer] enabled``; the CLI, which types into no
    session, leaves it off, so Retry reads ``composer_disabled`` there.

    ``sessions`` (005) has one row per session: each running launch, and each configured
    session Rubban stopped since (with no card); the lead first, then members in workspace
    order."""
    active = [lch for lch in repo.active_launches(conn, name) if not lch.side]
    # An exited session stays recorded (Offline card) but is not running.
    launches = [lch for lch in active if repo.last_liveness(conn, lch.id) != "pane_dead"]
    expected = (len(ws.members) + (1 if ws.lead.enabled else 0)) if ws is not None else 0
    running = len({lch.name for lch in launches})
    # 011 FR-015: members start when a conversation calls them, so the lead (when enabled) is
    # what a running project needs; "partly" says it is down while something else runs.
    lead_down = ws is not None and ws.lead.enabled and all(
        lch.kind != "lead_session" for lch in launches)  # fmt: skip
    state = "stopped" if running == 0 else "partly" if lead_down else "running"
    needs: list[dict[str, object]] = []
    rows: dict[str, list[dict[str, object]]] = {}
    if ws is not None:
        now = datetime.now(UTC)
        names = auth.display_names(conn)
        alive = {lch.id for lch in launches}
        for launch in active:
            obs = repo.observations(conn, launch.id)
            card = derive(
                obs,
                launched_at=launch.started_at,
                ended_at=launch.ended_at,
                last_opened_at=repo.last_opened(conn, user_id, launch.id) if user_id else None,
                now=now,
            )
            item = _state(conn, launch, card, obs, now, control,
                          composer_enabled=composer_enabled, names=names)  # fmt: skip
            item["ref"] = _thread_ref(conn, ws, launch)  # 011 FR-018: which conversation
            if launch.id in alive and needs_you(card):
                needs.append(item)
            row = {k: v for k, v in item.items() if k not in ("tool", "ref")}
            rows.setdefault(launch.name, []).append(row | {"stopped": None, "model": launch.model})
        needs.sort(key=_queue_order)
        needs += [_request_item(conn, ws, r) for r in repo.pending_agent_requests(conn, name)]
    sessions: list[dict[str, object]] = []
    if ws is not None:
        configured = [("lead", "lead_session")] if ws.lead.enabled else []
        configured += [(m.name, "member_session") for m in ws.members]
        for session, kind in configured:
            if session in rows:
                sessions += rows.pop(session)
            elif (stop := repo.last_stop(conn, name, session, kind)) is not None:
                sessions.append({
                    "name": session, "kind": kind, "card": None, "lane": None, "reason": None,
                    "error": False, "source": None, "observed_at": None, "age_seconds": None,
                    "turn_from": None, "stopped": {"source": stop[0], "at": stop[1]},
                    "model": None, "terminal_state": None, "remote_control_url": None,
                    # Not running: nothing to lock against typing, nothing to retry.
                    "session_lock": None, "retry_block_reason": "not_rate_limited",
                    "rate_limit_resets_at": None, "permission_mode": dict(UNKNOWN_MODE),
                })  # fmt: skip
        sessions += [r for other in sorted(rows) for r in rows[other]]  # removed, still running
    last = conn.execute(
        "SELECT MAX(last_activity_at) AS at FROM conversation WHERE workspace = ?", (name,)
    ).fetchone()["at"]
    return {
        "project": name, "space": space, "state": state, "configured": ws is not None,
        "needs_you": len(needs), "needs_you_items": needs, "sessions": sessions,
        "running_sessions": running, "expected_sessions": expected, "last_activity_at": last,
    }  # fmt: skip


def _thread_ref(conn: sqlite3.Connection, ws: cfg.Workspace, launch: repo.Launch) -> str | None:
    """The thread id of the conversation a launch works in now (011), None before tickets."""
    current = repo.current_session(conn, launch.id)
    c = repo.get_conversation(conn, current[0]) if current else None
    t = repo.get_ticket(conn, c.ticket_id) if c is not None and c.ticket_id else None
    return tickets.thread_id(ws.ticket_prefix, t.number, c.thread_ref) if c and t else None


def _request_item(
    conn: sqlite3.Connection, ws: cfg.Workspace, r: repo.AgentRequest
) -> dict[str, object]:
    """A lead's pending request for a member (011 FR-014), as a Needs you item: not a card's,
    so it says what it is (``kind``), which conversation, and who holds the member now."""
    t = repo.require_ticket(conn, r.ticket_id)
    holders: list[dict[str, object]] = []
    for c in repo.running_threads(conn, ws.name, r.agent):
        if c.ticket_id != t.id and c.worktree is None:
            other = repo.get_ticket(conn, c.ticket_id) if c.ticket_id else None
            ref = tickets.thread_id(ws.ticket_prefix, other.number, c.thread_ref) if other else None
            holders.append({"conversation": c.id, "ref": ref, "title": c.title})
    m = ws.member(r.agent)
    full = m is not None and len(repo.folder_holders(conn, str(m.path))) >= ws.tickets.folder_limit
    code = "folder_held" if full else "busy_elsewhere" if holders else None
    return {
        "kind": "agent_request", "request": r.id, "ticket": t.id, "code": code,
        "ref": tickets.format_ref(ws.ticket_prefix, t.number), "title": t.title,
        "agent": r.agent, "requested_at": r.requested_at, "holders": holders,
    }  # fmt: skip
