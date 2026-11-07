"""Small typed helpers over the state database."""

from __future__ import annotations

import contextlib
import json
import os
import re
import sqlite3
import unicodedata
from collections.abc import Generator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from typing import Literal, cast

from rubban.service.state import Obs, moves_past
from rubban.store.db import NO_SESSION, clean_detail, new_id, now

# Launches that are not sessions: a member's start-command window and (007) its partner shell.
# Nothing is typed into them, and no session filter counts them (research W6).
SIDE_KINDS = frozenset({"aux_window", "partner_shell"})


@dataclass(frozen=True)
class Launch:
    id: str
    workspace: str
    member: str | None
    kind: str
    tmux_session: str
    tmux_window: str
    started_at: datetime
    ended_at: datetime | None
    claude_session_id: str | None
    argv: list[str]
    settings_path: str | None
    cwd: str | None = None
    hook_token_hash: str | None = None
    bound_at: str | None = None
    launch_mode: str | None = None  # "new" | "resume" | "branch"; None before 002
    permission_mode: str | None = None  # latest reported by a hook, with when
    permission_mode_at: str | None = None
    permission_mode_event: str | None = None  # the hook event that reported it (v17)
    brief_revision: int | None = None
    board_origin: bool = False
    # 008: what its status line was decided to be (installed, too_old, owner_off,
    # owner_unsupported, managed); None for a launch from before v14.
    statusline: str | None = None
    session_name: str | None = None  # 011: the --name it was given (its address); None before
    roster_hash: str | None = None  # 012: a lead's roster at launch (FR-036); None otherwise

    @property
    def name(self) -> str:
        return self.member or "lead"

    @property
    def side(self) -> bool:
        """Not a session: a start-command window or a partner shell (``SIDE_KINDS``)."""
        return self.kind in SIDE_KINDS

    @property
    def remote_control(self) -> bool:
        """Started with Claude Code's Remote Control (D-27), read from its own command line."""
        return any(a == "--remote-control" or a.startswith("--remote-control=") for a in self.argv)

    @property
    def model(self) -> str | None:
        """The model it was started with (``--model=<name>``), read from its own command line."""
        for a in self.argv:
            if a.startswith("--model="):
                return a.removeprefix("--model=") or None
        return None

    @property
    def remote_control_name(self) -> str | None:
        """The Remote Control session title it was started with (``--remote-control=<name>``)."""
        for a in self.argv:
            if a.startswith("--remote-control="):
                return a.removeprefix("--remote-control=") or None
        return None


def _dt(v: str | None) -> datetime | None:
    return datetime.fromisoformat(v) if v else None


def _launch(r: sqlite3.Row) -> Launch:
    return Launch(
        id=r["id"],
        workspace=r["workspace"],
        member=r["member"],
        kind=r["kind"],
        tmux_session=r["tmux_session"],
        tmux_window=r["tmux_window"],
        started_at=datetime.fromisoformat(r["started_at"]),
        ended_at=_dt(r["ended_at"]),
        claude_session_id=r["claude_session_id"],
        argv=json.loads(r["argv"]),
        settings_path=r["settings_path"],
        hook_token_hash=r["hook_token_hash"],
        bound_at=r["bound_at"],
        cwd=r["cwd"],
        launch_mode=r["launch_mode"],
        permission_mode=r["permission_mode"],
        permission_mode_at=r["permission_mode_at"],
        permission_mode_event=r["permission_mode_event"],
        brief_revision=r["brief_revision"],
        board_origin=bool(r["board_origin"]),
        statusline=r["statusline"],
        session_name=r["session_name"],
        roster_hash=r["roster_hash"],
    )


def record_launch(
    conn: sqlite3.Connection,
    *,
    workspace: str,
    member: str | None,
    kind: str,
    tmux_session: str,
    tmux_window: str,
    argv: list[str],
    settings_path: str | None,
    cwd: str | None = None,
    hook_token_hash: str | None = None,
    launch_mode: str | None = None,
    brief_revision: int | None = None,
    board_origin: bool = False,
    session_name: str | None = None,
    roster_hash: str | None = None,
) -> str:
    """``roster_hash``: the roster a lead was given at launch (012 FR-036, research R2), so the
    board can say when it changed since; None for every other launch."""
    lid = new_id()
    conn.execute(
        "INSERT INTO launch_record (id, workspace, member, kind, tmux_session, tmux_window, argv,"
        " settings_path, started_at, cwd, hook_token_hash, launch_mode, brief_revision,"
        " board_origin, session_name, roster_hash)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (lid, workspace, member, kind, tmux_session, tmux_window, json.dumps(argv), settings_path,
         now(), cwd, hook_token_hash, launch_mode, brief_revision, int(board_origin),
         session_name, roster_hash),
    )  # fmt: skip
    return lid


def set_permission_mode(
    conn: sqlite3.Connection,
    launch_id: str,
    mode: str | None,
    at: str | None = None,
    event: str | None = None,
) -> None:
    """The permission mode a hook last reported for this launch (FR-040), and which hook event."""
    conn.execute(
        "UPDATE launch_record SET permission_mode = ?, permission_mode_at = ?,"
        " permission_mode_event = ? WHERE id = ?",
        (mode, at or now(), event, launch_id),
    )


def active_launches(conn: sqlite3.Connection, workspace: str) -> list[Launch]:
    rows = conn.execute(
        "SELECT * FROM launch_record WHERE workspace = ? AND ended_at IS NULL ORDER BY started_at",
        (workspace,),
    ).fetchall()
    return [_launch(r) for r in rows]


def live_launch_ids(conn: sqlite3.Connection) -> set[str]:
    """Every launch, in any project, that has not ended."""
    rows = conn.execute("SELECT id FROM launch_record WHERE ended_at IS NULL").fetchall()
    return {r["id"] for r in rows}


def get_launch(conn: sqlite3.Connection, launch_id: str) -> Launch | None:
    r = conn.execute("SELECT * FROM launch_record WHERE id = ?", (launch_id,)).fetchone()
    return _launch(r) if r else None


def find_session_launch(
    conn: sqlite3.Connection, workspace: str, member: str | None, kind: str
) -> Launch | None:
    if member is None:
        r = conn.execute(
            "SELECT * FROM launch_record WHERE workspace = ? AND kind = ? AND ended_at IS NULL"
            " AND member IS NULL ORDER BY started_at DESC LIMIT 1",
            (workspace, kind),
        ).fetchone()
    else:
        r = conn.execute(
            "SELECT * FROM launch_record WHERE workspace = ? AND kind = ? AND ended_at IS NULL"
            " AND member = ? ORDER BY started_at DESC LIMIT 1",
            (workspace, kind, member),
        ).fetchone()
    return _launch(r) if r else None


def end_launch(
    conn: sqlite3.Connection, launch_id: str, ended_by: Literal["cli", "board"] | None = None
) -> None:
    """End a launch. ``ended_by`` only from a Rubban stop action (``rub down``, the board's
    stop): it is what makes the session read "Stopped" (005 data-model). Any other end leaves
    it NULL."""
    forget_all_dialogs(conn, launch_id)  # an ended session keeps no pending command
    at = now()
    conn.execute(
        "UPDATE launch_record SET ended_at = ?, ended_by = ? WHERE id = ? AND ended_at IS NULL",
        (at, ended_by, launch_id),
    )
    close_launch_sessions(conn, launch_id, at)
    release_claim(conn, launch_id)  # its folder is free again (R4)


def stop_source(origin: str) -> Literal["cli", "board"] | None:
    """What ``ended_by`` a stop action from ``origin`` records: only a rub command or a board
    action is a Rubban stop."""
    return "cli" if origin == "cli" else "board" if origin == "board" else None


def last_stop(
    conn: sqlite3.Connection, workspace: str, name: str, kind: str
) -> tuple[str, str] | None:
    """``(source, at)`` when Rubban stopped this session (a member by name, or the lead) and it
    has not run since: its newest launch ended with ``ended_by`` set and none is active. Never
    inferred from ``ended_at`` alone (Constitution V)."""
    member = None if kind == "lead_session" else name
    r = conn.execute(
        "SELECT ended_at, ended_by FROM launch_record WHERE workspace = ? AND kind = ?"
        " AND member IS ? ORDER BY started_at DESC, id DESC LIMIT 1",
        (workspace, kind, member),
    ).fetchone()
    if r is None or r["ended_at"] is None or r["ended_by"] is None:
        return None
    active = conn.execute(
        "SELECT 1 FROM launch_record WHERE workspace = ? AND kind = ? AND member IS ?"
        " AND ended_at IS NULL LIMIT 1",
        (workspace, kind, member),
    ).fetchone()
    return None if active else (r["ended_by"], r["ended_at"])


def mark_exited(conn: sqlite3.Connection, launch_id: str) -> None:
    """The session's process was seen gone (its pane dead). Not ``ended_at``: the launch keeps
    its Offline card; this only lets its leftovers be cleaned (Codex final-9)."""
    conn.execute(
        "UPDATE launch_record SET exited_at = ? WHERE id = ? AND exited_at IS NULL",
        (now(), launch_id),
    )


def exited(conn: sqlite3.Connection, launch_id: str) -> bool:
    r = conn.execute("SELECT exited_at FROM launch_record WHERE id = ?", (launch_id,)).fetchone()
    return r is not None and r["exited_at"] is not None


def bind_claude_session(
    conn: sqlite3.Connection, launch_id: str, session_id: str, at: str | None = None
) -> None:
    conn.execute(
        "UPDATE launch_record SET claude_session_id = ?, bound_at = ? WHERE id = ?",
        (session_id, at or now(), launch_id),
    )


def add_observation(
    conn: sqlite3.Connection,
    *,
    launch_id: str | None,
    source: str,
    kind: str,
    received_at: str | None = None,
    prompt_id: str | None = None,
    origin: str | None = None,
    detail: dict[str, object] | None = None,
    event_id: str | None = None,
    claude_session_id: str | None = None,
) -> str | None:
    """Record an observation and return its id; None when an event with this id was already
    recorded (a replayed spool)."""
    oid = new_id()
    cur = conn.execute(
        "INSERT OR IGNORE INTO observation (id, launch_id, source, kind, received_at, prompt_id,"
        " origin, detail, event_id, claude_session_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (oid, launch_id, source, kind, received_at or now(), prompt_id, origin,
         clean_detail(detail or {}), event_id, claude_session_id),
    )  # fmt: skip
    return oid if cur.rowcount == 1 else None


def observations(conn: sqlite3.Connection, launch_id: str) -> list[Obs]:
    rows = conn.execute(
        "SELECT kind, source, received_at, prompt_id, origin, detail FROM observation"
        " WHERE launch_id = ? ORDER BY received_at, id",
        (launch_id,),
    ).fetchall()
    out: list[Obs] = []
    for r in rows:
        detail: dict[str, object] = json.loads(r["detail"] or "{}")
        summary = next(
            (
                str(detail[k])
                for k in ("notification_type", "reason", "error", "status")
                if detail.get(k)
            ),
            None,
        )
        out.append(
            Obs(
                kind=r["kind"],
                source=r["source"],
                at=datetime.fromisoformat(r["received_at"]),
                prompt_id=r["prompt_id"],
                origin=r["origin"],
                detail=summary,
                tool=tool if isinstance(tool := detail.get("tool_name"), str) else None,
            )
        )
    return out


# Anything after a permission request that means it is no longer the thing being asked: the
# turn moved on (a tool ran, the turn ended, a new prompt), or the session asks something else.
_SUPERSEDES = (
    "prompt_submitted", "tool_started", "tool_completed", "turn_ended", "turn_failed",
    "session_started", "session_ended", "permission_denied", "notified:elicitation_dialog",
    "notified:agent_needs_input", "notified:idle_prompt", "permission_answered",
    "permission_denied_by_board", "turn_interrupted_by_board",
)  # fmt: skip


def pending_request(conn: sqlite3.Connection, launch_id: str) -> tuple[str, str | None] | None:
    """The permission request a session is waiting on NOW: (observation id, tool name if
    reported). None when nothing is pending, or when anything has happened since the latest
    request (Constitution V: never name a request that is no longer the one being asked)."""
    r = conn.execute(
        "SELECT id, detail, received_at FROM observation WHERE launch_id = ?"
        " AND kind = 'permission_requested' ORDER BY received_at DESC, id DESC LIMIT 1",
        (launch_id,),
    ).fetchone()
    if r is None:
        return None
    request_tool = _tool(r["detail"])
    later = conn.execute(  # (received_at, id) is a total order: UUIDv7 ids break ms ties
        "SELECT kind, detail FROM observation WHERE launch_id = ?"
        " AND (received_at > ? OR (received_at = ? AND id > ?))"
        " AND kind IN (SELECT value FROM json_each(?))",
        (launch_id, r["received_at"], r["received_at"], r["id"], json.dumps(_SUPERSEDES)),
    ).fetchall()
    if any(moves_past(e["kind"], _tool(e["detail"]), request_tool) for e in later):
        return None
    # Two requests open at once (parallel tool calls): which one the dialog on screen belongs to
    # is not known, so none is offered for answering from the board (answer in the terminal).
    # "Open" uses the same moves_past rule as above (akhiq T090 cycle 7).
    others = conn.execute(
        "SELECT id, detail, received_at FROM observation WHERE launch_id = ?"
        " AND kind = 'permission_requested' AND id != ?",
        (launch_id, r["id"]),
    ).fetchall()
    for other in others:
        after = conn.execute(
            "SELECT kind, detail FROM observation WHERE launch_id = ?"
            " AND (received_at > ? OR (received_at = ? AND id > ?))"
            " AND kind IN (SELECT value FROM json_each(?))",
            (launch_id, other["received_at"], other["received_at"], other["id"],
             json.dumps(_SUPERSEDES)),
        ).fetchall()  # fmt: skip
        if not any(
            moves_past(e["kind"], _tool(e["detail"]), _tool(other["detail"])) for e in after
        ):
            return None
    return r["id"], request_tool


def _tool(detail: str | None) -> str | None:
    tool = json.loads(detail or "{}").get("tool_name")
    return tool if isinstance(tool, str) and tool else None


def answered(conn: sqlite3.Connection, request_id: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM permission_answer WHERE request_id = ?", (request_id,)
        ).fetchone()
        is not None
    )


def latest_prompt(conn: sqlite3.Connection, launch_id: str) -> str | None:
    """The prompt id of a launch's latest submitted prompt (its open turn, while it works)."""
    r = conn.execute(
        "SELECT prompt_id FROM observation WHERE launch_id = ? AND kind = 'prompt_submitted'"
        " ORDER BY received_at DESC, id DESC LIMIT 1",
        (launch_id,),
    ).fetchone()
    return r["prompt_id"] if r is not None else None


def request_prompt(conn: sqlite3.Connection, request_id: str) -> str | None:
    r = conn.execute("SELECT prompt_id FROM observation WHERE id = ?", (request_id,)).fetchone()
    return r["prompt_id"] if r is not None else None


def dialog_fingerprint(conn: sqlite3.Connection, request_id: str) -> str | None:
    r = conn.execute(
        "SELECT fingerprint FROM pending_dialog WHERE request_id = ?", (request_id,)
    ).fetchone()
    return r["fingerprint"] if r is not None else None


def remember_command(
    conn: sqlite3.Connection, launch_id: str, request_id: str, command: str
) -> None:
    """The command a permission request asks to run, from Claude Code's own hook (Bash only),
    kept only while that request is pending (Constitution VI v1.4.0)."""
    conn.execute(
        "INSERT OR IGNORE INTO pending_dialog (request_id, launch_id, command, seen_at)"
        " VALUES (?, ?, ?, ?)",
        (request_id, launch_id, command, now()),
    )


def remember_dialog(conn: sqlite3.Connection, request_id: str, fingerprint: str) -> None:
    """Bind the request to the dialog that showed its command (set once, never replaced)."""
    conn.execute(
        "UPDATE pending_dialog SET fingerprint = ? WHERE request_id = ? AND fingerprint IS NULL",
        (fingerprint, request_id),
    )


def dialog_command(conn: sqlite3.Connection, request_id: str) -> str | None:
    r = conn.execute(
        "SELECT command FROM pending_dialog WHERE request_id = ?", (request_id,)
    ).fetchone()
    return r["command"] if r is not None else None


def _wipe(conn: sqlite3.Connection, cur: sqlite3.Cursor) -> None:
    """After deleting kept text (a pending command, thread messages), also clear it out of the
    write-ahead log, where secure_delete does not reach: "deleted" means gone from every file
    (Constitution VI; akhiq T090 cycle 6). Only when something was deleted, and best effort: a
    busy reader postpones it to the next deletion or to SQLite's own checkpoint."""
    if cur.rowcount > 0 and not conn.in_transaction:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def forget_all_dialogs(conn: sqlite3.Connection, launch_id: str) -> None:
    _wipe(conn, conn.execute("DELETE FROM pending_dialog WHERE launch_id = ?", (launch_id,)))


def forget_ended_dialogs(conn: sqlite3.Connection) -> None:
    """No command outlives its session, however the session ended (Constitution VI v1.4.0)."""
    _wipe(
        conn,
        conn.execute(
            "DELETE FROM pending_dialog WHERE launch_id NOT IN"
            " (SELECT id FROM launch_record WHERE ended_at IS NULL)"
        ),
    )


def forget_dialogs(conn: sqlite3.Connection, launch_id: str, keep: str | None) -> None:
    """A request no longer pending keeps nothing: its command is never kept in history."""
    _wipe(
        conn,
        conn.execute(
            "DELETE FROM pending_dialog WHERE launch_id = ? AND request_id IS NOT ?",
            (launch_id, keep),
        ),
    )


def last_liveness(conn: sqlite3.Connection, launch_id: str) -> str | None:
    r = conn.execute(
        "SELECT kind FROM observation WHERE launch_id = ? AND source = 'tmux'"
        " ORDER BY received_at DESC LIMIT 1",
        (launch_id,),
    ).fetchone()
    return r["kind"] if r else None


def last_opened(conn: sqlite3.Connection, user_id: str, launch_id: str) -> datetime | None:
    r = conn.execute(
        "SELECT last_opened_at FROM card_view WHERE user_id = ? AND launch_id = ?",
        (user_id, launch_id),
    ).fetchone()
    return _dt(r["last_opened_at"]) if r else None


def mark_opened(conn: sqlite3.Connection, user_id: str, launch_id: str) -> None:
    conn.execute(
        "INSERT INTO card_view (user_id, launch_id, last_opened_at) VALUES (?, ?, ?)"
        " ON CONFLICT (user_id, launch_id) DO UPDATE SET last_opened_at = excluded.last_opened_at",
        (user_id, launch_id, now()),
    )


def liveness(conn: sqlite3.Connection, launch_id: str) -> tuple[str, dict[str, object]] | None:
    """Latest tmux liveness observation and its detail (used for side windows)."""
    r = conn.execute(
        "SELECT kind, detail FROM observation WHERE launch_id = ? AND source = 'tmux'"
        " ORDER BY received_at DESC LIMIT 1",
        (launch_id,),
    ).fetchone()
    if r is None:
        return None
    detail: dict[str, object] = json.loads(r["detail"] or "{}")
    return r["kind"], detail


# --- threads (Constitution VI v1.2.0, the conversation exception) ----------------------------

ROOM = "room"  # the lead's thread; every member's thread is named after the member
# Default retention per conversation (D-23, config History defaults); a project's own
# ``[history]`` limits are passed in by callers that know the project.
ROOM_KEEP_MAX = 2000
ROOM_KEEP_DAYS = 365


@dataclass(frozen=True)
class RoomMessage:
    id: str
    author: str  # "user" | "lead" | "agent"
    user_id: str | None
    mentions: tuple[str, ...]
    text: str
    truncated: bool
    created_at: str
    missed: bool = False
    origin: str | None = None  # for a reply: where its turn came from (e.g. "message:<sender>")
    kind: str | None = None  # "retry" for the "continue" a Retry press sent (006), else None


def add_room_message(
    conn: sqlite3.Connection,
    *,
    workspace: str,
    launch_id: str | None,
    author: str,
    text: str,
    thread: str = ROOM,
    user_id: str | None = None,
    mentions: tuple[str, ...] = (),
    truncated: bool = False,
    missed: bool = False,
    origin: str | None = None,
    created_at: str | None = None,
    max_age_days: int | None = None,
    max_messages: int | None = None,
    kind: str | None = None,
) -> str:
    """001 thread writer, kept for callers not yet moved to add_conversation_message: the row
    still gets a conversation (thread_conversation), so the record and search stay whole.
    Returns the new row's id (006: a message's attachments are marked sent with it)."""
    mid = new_id()
    conn.execute(
        "INSERT INTO room_message (id, workspace, thread, launch_id, author, user_id, mentions,"
        " text, truncated, missed, origin, created_at, conversation_id, kind)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (mid, workspace, thread, launch_id, author, user_id, json.dumps(list(mentions)),
         text, int(truncated), int(missed), origin, created_at or now(),
         thread_conversation(conn, workspace, thread, launch_id), kind),
    )  # fmt: skip
    prune_room(conn, workspace, thread, max_age_days=max_age_days, max_messages=max_messages)
    return mid


def prune_room(
    conn: sqlite3.Connection,
    workspace: str,
    thread: str = ROOM,
    *,
    max_age_days: int | None = None,
    max_messages: int | None = None,
) -> None:
    """Retention for a 001 thread view, applied per conversation of that member (or the lead)
    with the project's limits (002 D-23, FR-006); never one shared cut across conversations.

    Without limits nothing is removed: only a caller that knows the project's ``[history]`` may
    delete, so a project keeping more than the defaults never loses rows to a default."""
    if max_age_days is None or max_messages is None:
        return
    member = None if thread == ROOM else thread
    for r in conn.execute(
        "SELECT id FROM conversation WHERE workspace = ? AND member IS ?", (workspace, member)
    ).fetchall():
        prune_conversation(conn, r["id"], max_age_days=max_age_days, max_messages=max_messages)


def room_messages(
    conn: sqlite3.Connection,
    workspace: str,
    thread: str = ROOM,
    limit: int = 200,
    *,
    max_age_days: int | None = None,
    max_messages: int | None = None,
) -> list[RoomMessage]:
    # Expiry also applies to a thread nobody writes to.
    prune_room(conn, workspace, thread, max_age_days=max_age_days, max_messages=max_messages)
    rows = conn.execute(
        "SELECT * FROM (SELECT * FROM room_message WHERE workspace = ? AND thread = ?"
        " ORDER BY created_at DESC, id DESC LIMIT ?) ORDER BY created_at, id",
        (workspace, thread, limit),
    ).fetchall()
    return [_room_message(r) for r in rows]


def room_version(
    conn: sqlite3.Connection,
    workspace: str,
    thread: str = ROOM,
    *,
    max_age_days: int | None = None,
    max_messages: int | None = None,
) -> str:
    """Changes whenever a thread's messages change (added, pruned or cleared)."""
    # So expiry alone also reaches open boards.
    prune_room(conn, workspace, thread, max_age_days=max_age_days, max_messages=max_messages)
    r = conn.execute(
        "SELECT COUNT(*) AS n, MAX(id) AS last FROM room_message"
        " WHERE workspace = ? AND thread = ?",
        (workspace, thread),
    ).fetchone()
    return f"{r['n']}:{r['last']}"


def conversation_version(conn: sqlite3.Connection, conversation_id: str) -> str:
    """Changes whenever a conversation's record changes (added, pruned or cleared)."""
    r = conn.execute(
        "SELECT COUNT(*) AS n, MAX(id) AS last FROM room_message WHERE conversation_id = ?",
        (conversation_id,),
    ).fetchone()
    return f"{conversation_id}:{r['n']}:{r['last'] or ''}"


def latest_conversation(conn: sqlite3.Connection, workspace: str, member: str | None) -> str | None:
    """The member's (or lead's) most recently active conversation that is not archived."""
    r = conn.execute(
        "SELECT id FROM conversation WHERE workspace = ? AND member IS ? AND state != 'archived'"
        " ORDER BY last_activity_at DESC, id DESC LIMIT 1",
        (workspace, member),
    ).fetchone()
    return r["id"] if r else None


def conversation_ids(conn: sqlite3.Connection, workspaces: Sequence[str]) -> list[str]:
    """Every conversation id of the given projects, sorted (the CLI's short-id resolution)."""
    rows = conn.execute(
        "SELECT id FROM conversation WHERE workspace IN (SELECT value FROM json_each(?))"
        " ORDER BY id",
        (json.dumps(list(workspaces)),),
    ).fetchall()
    return [r["id"] for r in rows]


# Lifecycle kinds that establish a conversation's state (running / stopped / archived); a
# rename, a clear or a review says nothing about whether a session runs (Codex review G003).
STATE_EVENTS = ("started", "resumed", "branched", "stopped", "ended", "archived", "unarchived",
                "resume_failed", "start_refused")  # fmt: skip


def last_lifecycle(conn: sqlite3.Connection, conversation_id: str) -> tuple[str, str] | None:
    """(source, at) of the newest state-establishing event: where the state came from."""
    r = conn.execute(
        "SELECT source, at FROM lifecycle_event WHERE conversation_id = ?"
        " AND kind IN (SELECT value FROM json_each(?)) ORDER BY at DESC, id DESC LIMIT 1",
        (conversation_id, json.dumps(STATE_EVENTS)),
    ).fetchone()
    return (r["source"], r["at"]) if r else None


def clear_room(conn: sqlite3.Connection, workspace: str, thread: str = ROOM) -> None:
    _wipe(
        conn,
        conn.execute(
            "DELETE FROM room_message WHERE workspace = ? AND thread = ?", (workspace, thread)
        ),
    )


def _room_message(r: sqlite3.Row) -> RoomMessage:
    return RoomMessage(
        id=r["id"],
        author=r["author"],
        user_id=r["user_id"],
        mentions=tuple(json.loads(r["mentions"])),
        text=r["text"],
        truncated=bool(r["truncated"]),
        created_at=r["created_at"],
        missed=bool(r["missed"]),
        origin=r["origin"],
        kind=r["kind"],
    )


# --- conversations (002: data-model "State (SQLite, schema v9)") -----------------------------

TITLE_MAX = 200  # stored titles, including user renames
TITLE_FROM_MESSAGE_MAX = 80  # titles taken from a first message (R17)
LIST_PAGE = 50
# Keys allowed inside lifecycle_event.detail: codes and counts, never conversation text.
LIFECYCLE_DETAIL_KEYS = frozenset(
    {"code", "class", "reason", "title_length", "revision", "mode", "target", "conversation"}
)


class ConversationError(RuntimeError):
    """A refused conversation change; ``code`` is language-neutral (Constitution XI)."""

    def __init__(self, code: str, conversation_id: str | None = None) -> None:
        super().__init__(code if conversation_id is None else f"{code}: {conversation_id}")
        self.code = code
        self.conversation_id = conversation_id


class FolderHeld(ConversationError):
    """The folder already holds as many running conversations as its project allows (R4,
    FR-012; 011 FR-020a, D-30). ``holders`` are every conversation holding it, oldest first."""

    def __init__(self, folder: str, holder: str, holders: Sequence[str] = ()) -> None:
        super().__init__("folder_held", holder)
        self.folder = folder
        self.holder = holder  # the conversation holding the folder (the oldest of several)
        self.holders = tuple(holders) or (holder,)


class AlreadyInTicket(ConversationError):
    """The ticket already has a running thread for this agent (011 FR-020)."""

    def __init__(self, holder: str) -> None:
        super().__init__("already_in_ticket", holder)
        self.holder = holder


@dataclass(frozen=True)
class Conversation:
    id: str
    workspace: str
    member: str | None  # None for the lead
    folder: str | None  # None only for a migrated conversation no launch recorded
    worktree: str | None
    title: str  # "" until known; the lead's migrated one is titled on display
    title_source: str  # "first_message" | "user" | "migrated"
    state: str  # "running" | "stopped" | "archived"
    start_mode: str  # "normal" | "plan"
    origin: str  # "new" | "branch" | "after_clear" | "plan_member" | "related" | "migrated"
    origin_id: str | None
    claude_session_id: str | None
    bound_at: str | None
    bound_source: str | None  # "launch_flag" | "hook"
    brief_revision_started: int | None
    created_at: str
    last_activity_at: str
    pruned_at: str | None
    resume_failed: str | None
    ticket_id: str | None = None  # 011: the ticket it belongs to (None only mid-migration)
    thread_ref: str = ""  # 011: its fixed thread suffix in the ticket ("" for the first)


@dataclass(frozen=True)
class ConversationPage:
    items: list[Conversation]
    next_cursor: str | None


@dataclass(frozen=True)
class MessagePage:
    messages: list[RoomMessage]  # oldest first
    before: str | None  # cursor for the next older page; None when there is none


@dataclass(frozen=True)
class LifecycleEvent:
    id: str
    conversation_id: str
    at: str
    kind: str
    user_id: str | None
    source: str
    detail: dict[str, object]


def _conversation(r: sqlite3.Row) -> Conversation:
    return Conversation(
        id=r["id"],
        workspace=r["workspace"],
        member=r["member"],
        folder=r["folder"],
        worktree=r["worktree"],
        title=r["title"],
        title_source=r["title_source"],
        state=r["state"],
        start_mode=r["start_mode"],
        origin=r["origin"],
        origin_id=r["origin_id"],
        claude_session_id=r["claude_session_id"],
        bound_at=r["bound_at"],
        bound_source=r["bound_source"],
        brief_revision_started=r["brief_revision_started"],
        created_at=r["created_at"],
        last_activity_at=r["last_activity_at"],
        pruned_at=r["pruned_at"],
        resume_failed=r["resume_failed"],
        ticket_id=r["ticket_id"],
        thread_ref=r["thread_ref"],
    )


@contextlib.contextmanager
def transaction(conn: sqlite3.Connection) -> Generator[None]:
    """All or nothing: BEGIN IMMEDIATE at the outermost level, a savepoint when nested (so a
    launch record, its folder claim and its conversation link land together or not at all)."""
    if conn.in_transaction:
        name = "sp_" + new_id().replace("-", "")
        conn.execute(f"SAVEPOINT {name}")
        try:
            yield
        except BaseException:
            conn.execute(f"ROLLBACK TO {name}")
            conn.execute(f"RELEASE {name}")
            raise
        conn.execute(f"RELEASE {name}")
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def create_conversation(
    conn: sqlite3.Connection,
    *,
    workspace: str,
    member: str | None,
    folder: str | None,
    origin: str = "new",
    origin_id: str | None = None,
    start_mode: str = "normal",
    worktree: str | None = None,
    title: str = "",
    title_source: str = "first_message",
    state: str = "running",
    claude_session_id: str | None = None,
    bound_source: str | None = None,
    brief_revision_started: int | None = None,
    at: str | None = None,
    ticket_id: str | None = None,
    thread_ref: str = "",
) -> str:
    """A new conversation (running by default: it is created as it starts). Pass
    ``claude_session_id`` with ``bound_source="launch_flag"`` when Rubban chose the id. With a
    ticket, it takes the ticket's title (011: one title per ticket)."""
    cid, at = new_id(), at or now()
    if ticket_id is not None:
        t = conn.execute("SELECT title FROM ticket WHERE id = ?", (ticket_id,)).fetchone()
        if t is not None and t["title"]:
            title = t["title"]
    conn.execute(
        "INSERT INTO conversation (id, workspace, member, folder, worktree, title, title_source,"
        " state, start_mode, origin, origin_id, claude_session_id, bound_at, bound_source,"
        " brief_revision_started, created_at, last_activity_at, ticket_id, thread_ref)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (cid, workspace, member, folder, worktree, title, title_source, state, start_mode, origin,
         origin_id, claude_session_id, at if claude_session_id else None,
         bound_source if claude_session_id else None, brief_revision_started, at, at,
         ticket_id, thread_ref),
    )  # fmt: skip
    return cid


def get_conversation(conn: sqlite3.Connection, conversation_id: str) -> Conversation | None:
    r = conn.execute("SELECT * FROM conversation WHERE id = ?", (conversation_id,)).fetchone()
    return _conversation(r) if r else None


def _require(conn: sqlite3.Connection, conversation_id: str) -> Conversation:
    c = get_conversation(conn, conversation_id)
    if c is None:
        raise ConversationError("not_found", conversation_id)
    return c


def conversation_by_session(
    conn: sqlite3.Connection, claude_session_id: str
) -> Conversation | None:
    r = conn.execute(
        "SELECT * FROM conversation WHERE claude_session_id = ?", (claude_session_id,)
    ).fetchone()
    return _conversation(r) if r else None


def bind_conversation(
    conn: sqlite3.Connection,
    conversation_id: str,
    claude_session_id: str,
    source: str,
    at: str | None = None,
) -> bool:
    """Bind the Claude session a conversation continues (R1). Binds once: True when it is (now
    or already) bound to this id; False when bound to another id, or when this id is already
    another conversation's."""
    try:
        cur = conn.execute(
            "UPDATE conversation SET claude_session_id = ?, bound_at = ?, bound_source = ?"
            " WHERE id = ? AND claude_session_id IS NULL",
            (claude_session_id, at or now(), source, conversation_id),
        )
    except sqlite3.IntegrityError:
        return False
    if cur.rowcount == 1:
        return True
    c = get_conversation(conn, conversation_id)
    return c is not None and c.claude_session_id == claude_session_id


def thread_conversation(
    conn: sqlite3.Connection, workspace: str, thread: str, launch_id: str | None = None
) -> str:
    """The conversation a 001-style thread write belongs to: the launch's current one, else the
    member's (or lead's) most recently active one that is not archived, else a new ``migrated``
    one (the same shape migration v9 gives a 001 thread)."""
    member = None if thread == ROOM else thread
    if launch_id is not None and (cur := current_session(conn, launch_id)) is not None:
        c = get_conversation(conn, cur[0])
        if c is not None and (c.workspace, c.member) == (workspace, member):
            return c.id
    r = conn.execute(
        "SELECT id FROM conversation WHERE workspace = ? AND member IS ? AND state != 'archived'"
        " ORDER BY last_activity_at DESC, id DESC LIMIT 1",
        (workspace, member),
    ).fetchone()
    if r is not None:
        return r["id"]
    return create_conversation(
        conn, workspace=workspace, member=member, folder=None, origin="migrated",
        title=member or "", title_source="migrated", state="stopped",
    )  # fmt: skip


# --- launch <-> conversation (R2: route every event by its own session id) -------------------


def link_launch(
    conn: sqlite3.Connection,
    launch_id: str,
    conversation_id: str,
    claude_session_id: str | None = None,
    at: str | None = None,
) -> None:
    """Link a new launch to its conversation, with the session id when Rubban chose it, else a
    placeholder that bind_launch_session fills from the first verified SessionStart."""
    conn.execute(
        "INSERT INTO launch_conversation (launch_id, conversation_id, claude_session_id, from_at)"
        " VALUES (?, ?, ?, ?)",
        (launch_id, conversation_id, claude_session_id or NO_SESSION, at or now()),
    )
    if claude_session_id:
        _adopt_usage(conn, launch_id, claude_session_id, conversation_id)


def _adopt_usage(
    conn: sqlite3.Connection, launch_id: str, session_id: str, conversation_id: str
) -> None:
    """Once a launch's session is bound to a conversation, the usage rows recorded for it
    before (with none) join it (review), so the page counts them and its clear removes them.
    A row that already has a conversation keeps it."""
    for table in ("usage_sample", "usage_daily"):
        conn.execute(
            f"UPDATE {table} SET conversation_id = ? WHERE session_id = ?"  # noqa: S608 — fixed names
            " AND launch_id = ? AND conversation_id IS NULL",
            (conversation_id, session_id, launch_id),
        )


def first_launch_session(conn: sqlite3.Connection, launch_id: str) -> tuple[str, str | None] | None:
    """(conversation id, its bound Claude session id or None) of the conversation a launch was
    started in: its first ``launch_conversation`` row."""
    r = conn.execute(
        "SELECT c.id, c.claude_session_id FROM launch_conversation lc"
        " JOIN conversation c ON c.id = lc.conversation_id WHERE lc.launch_id = ?"
        " ORDER BY lc.rowid LIMIT 1",
        (launch_id,),
    ).fetchone()
    return (r["id"], r["claude_session_id"]) if r is not None else None


def session_conversation(conn: sqlite3.Connection, launch_id: str, session_id: str) -> str | None:
    """The conversation an event of this launch and session belongs to; None means the session
    is unknown on this launch (ingest drops it as ``session_mismatch``)."""
    if not session_id:
        return None
    r = conn.execute(
        "SELECT conversation_id FROM launch_conversation"
        " WHERE launch_id = ? AND claude_session_id = ?",
        (launch_id, session_id),
    ).fetchone()
    return r["conversation_id"] if r else None


def current_session(conn: sqlite3.Connection, launch_id: str) -> tuple[str, str | None] | None:
    """(conversation id, session id or None if not reported yet) of a launch now."""
    r = conn.execute(
        "SELECT conversation_id, claude_session_id FROM launch_conversation"
        " WHERE launch_id = ? AND to_at IS NULL ORDER BY from_at DESC LIMIT 1",
        (launch_id,),
    ).fetchone()
    if r is None:
        return None
    return r["conversation_id"], r["claude_session_id"] or None


def bind_launch_session(
    conn: sqlite3.Connection, launch_id: str, session_id: str, at: str | None = None
) -> str | None:
    """Fill a launch's placeholder row with the session id it reported; returns that row's
    conversation, or None when the launch has no open placeholder (or already had this id)."""
    if not session_id or session_conversation(conn, launch_id, session_id) is not None:
        return None
    r = conn.execute(
        "SELECT conversation_id FROM launch_conversation"
        " WHERE launch_id = ? AND claude_session_id = ? AND to_at IS NULL",
        (launch_id, NO_SESSION),
    ).fetchone()
    if r is None:
        return None
    conn.execute(
        "UPDATE launch_conversation SET claude_session_id = ?, from_at = ?"
        " WHERE launch_id = ? AND claude_session_id = ?",
        (session_id, at or now(), launch_id, NO_SESSION),
    )
    _adopt_usage(conn, launch_id, session_id, r["conversation_id"])
    return r["conversation_id"]


def open_launch_session(
    conn: sqlite3.Connection,
    launch_id: str,
    conversation_id: str,
    session_id: str,
    at: str | None = None,
) -> bool:
    """A new session on a running launch (after /clear): the current row closes and a new one
    opens for ``conversation_id``. False, changing nothing, when the launch already had this
    session id: a replayed or late SessionStart never reopens or rebinds. A board lock carries
    over (``_carry_lock``)."""
    if not session_id or session_conversation(conn, launch_id, session_id) is not None:
        return False
    at = at or now()
    before = current_session(conn, launch_id)
    close_launch_sessions(conn, launch_id, at)
    conn.execute(
        "INSERT INTO launch_conversation (launch_id, conversation_id, claude_session_id, from_at)"
        " VALUES (?, ?, ?, ?)",
        (launch_id, conversation_id, session_id, at),
    )
    _adopt_usage(conn, launch_id, session_id, conversation_id)
    _carry_lock(conn, before[0] if before else None, conversation_id, at)
    return True


def reopen_launch_session(
    conn: sqlite3.Connection, launch_id: str, session_id: str, at: str | None = None
) -> str | None:
    """Make an earlier session of this launch current again (``/resume`` back to it); returns
    its conversation. The other rows close."""
    conv = session_conversation(conn, launch_id, session_id)
    if conv is None:
        return None
    at = at or now()
    before = current_session(conn, launch_id)
    close_launch_sessions(conn, launch_id, at)
    conn.execute(
        "UPDATE launch_conversation SET to_at = NULL, from_at = ?"
        " WHERE launch_id = ? AND claude_session_id = ?",
        (at, launch_id, session_id),
    )
    _carry_lock(conn, before[0] if before else None, conv, at)
    return conv


def _carry_lock(conn: sqlite3.Connection, old: str | None, new: str, at: str) -> None:
    """006 review: the board lock is per conversation, and a ``/clear`` or ``/resume`` in the
    terminal moves the launch to another one. Had the one it leaves an open lock, the one it
    now works in is locked too, by the same user, at the time it was bound, so a terminal
    command never silently unlocks the board. Nothing changes when it is locked already."""
    if old is None or old == new or open_lock(conn, new) is not None:
        return
    held = open_lock(conn, old)
    if held is not None:
        conn.execute(
            "INSERT INTO session_lock (id, conversation_id, locked_by, locked_at)"
            " VALUES (?, ?, ?, ?)",
            (new_id(), new, held.locked_by, at),
        )


def add_past_launch_session(
    conn: sqlite3.Connection, launch_id: str, conversation_id: str, session_id: str, at: str
) -> None:
    """Record that this launch carried ``session_id`` at ``at`` without making it current: a
    late announcement of an older switch, so its own events still route correctly."""
    added = conn.execute(
        "INSERT OR IGNORE INTO launch_conversation"
        " (launch_id, conversation_id, claude_session_id, from_at, to_at) VALUES (?, ?, ?, ?, ?)",
        (launch_id, conversation_id, session_id, at, at),
    ).rowcount
    if added:
        _adopt_usage(conn, launch_id, session_id, conversation_id)


def launch_sessions(conn: sqlite3.Connection, launch_id: str) -> list[tuple[str, str, str | None]]:
    """Every (conversation id, from_at, to_at) a launch worked in, oldest first; to_at is None
    while current. A conversation owns what the launch did between its from_at and to_at."""
    rows = conn.execute(
        "SELECT conversation_id, from_at, to_at FROM launch_activation WHERE launch_id = ?"
        " ORDER BY from_at, rowid",
        (launch_id,),
    ).fetchall()
    return [(r["conversation_id"], r["from_at"], r["to_at"]) for r in rows]


def touch_plan_version(
    conn: sqlite3.Connection, conversation_id: str, sha256: str, captured_at: str
) -> None:
    """The same content is current again (A -> B -> A): it becomes the latest version; reviews,
    tied to the content, stay valid."""
    conn.execute(
        "UPDATE plan_version SET captured_at = ? WHERE conversation_id = ? AND sha256 = ?",
        (captured_at, conversation_id, sha256),
    )


def current_session_since(conn: sqlite3.Connection, launch_id: str) -> str | None:
    r = conn.execute(
        "SELECT from_at FROM launch_conversation WHERE launch_id = ? AND to_at IS NULL"
        " ORDER BY from_at DESC LIMIT 1",
        (launch_id,),
    ).fetchone()
    return r["from_at"] if r else None


def close_launch_sessions(conn: sqlite3.Connection, launch_id: str, at: str | None = None) -> None:
    conn.execute(
        "UPDATE launch_conversation SET to_at = ? WHERE launch_id = ? AND to_at IS NULL",
        (at or now(), launch_id),
    )


def conversation_launches(conn: sqlite3.Connection, conversation_id: str) -> list[str]:
    """Launch ids that worked in a conversation, oldest first."""
    rows = conn.execute(
        "SELECT launch_id, MIN(from_at) AS first FROM launch_conversation"
        " WHERE conversation_id = ? GROUP BY launch_id ORDER BY first, launch_id",
        (conversation_id,),
    ).fetchall()
    return [r["launch_id"] for r in rows]


def conversation_sessions(conn: sqlite3.Connection, conversation_id: str) -> list[str]:
    """Claude session ids seen for a conversation, oldest first (its timeline selects
    observations by these)."""
    rows = conn.execute(
        "SELECT DISTINCT claude_session_id FROM launch_conversation"
        " WHERE conversation_id = ? AND claude_session_id != ? ORDER BY from_at",
        (conversation_id, NO_SESSION),
    ).fetchall()
    return [r["claude_session_id"] for r in rows]


def is_live(conn: sqlite3.Connection, conversation_id: str) -> bool:
    """A launch still works in this conversation: it holds a folder claim, or an unended launch
    has it as its current session (the live re-check behind a stored ``running``)."""
    r = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM folder_claim WHERE conversation_id = ?)"
        " OR EXISTS (SELECT 1 FROM launch_conversation lc JOIN launch_record l"
        " ON l.id = lc.launch_id WHERE lc.conversation_id = ? AND lc.to_at IS NULL"
        " AND l.ended_at IS NULL)",
        (conversation_id, conversation_id),
    ).fetchone()
    return bool(r[0])


# --- transitions (data-model "Transitions") ---------------------------------------------------


def mark_running(conn: sqlite3.Connection, conversation_id: str) -> None:
    """Start, resume or branch: an archived conversation is unarchived first (bad_transition)."""
    if _require(conn, conversation_id).state == "archived":
        raise ConversationError("bad_transition", conversation_id)
    conn.execute(
        "UPDATE conversation SET state = 'running', resume_failed = NULL WHERE id = ?",
        (conversation_id,),
    )


def mark_stopped(conn: sqlite3.Connection, conversation_id: str) -> bool:
    """Stop, pane dead, session ended or /clear: True when it was running."""
    cur = conn.execute(
        "UPDATE conversation SET state = 'stopped' WHERE id = ? AND state = 'running'",
        (conversation_id,),
    )
    return cur.rowcount == 1


def archive_conversation(conn: sqlite3.Connection, conversation_id: str) -> None:
    """Archive a stopped conversation. Refused (``conversation_running``) while it runs or a
    live launch still works in it (FR-034). Archiving an archived one changes nothing."""
    c = _require(conn, conversation_id)
    if c.state == "archived":
        return
    if c.state == "running" or is_live(conn, conversation_id):
        raise ConversationError("conversation_running", conversation_id)
    conn.execute(
        "UPDATE conversation SET state = 'archived' WHERE id = ? AND state = 'stopped'",
        (conversation_id,),
    )


def unarchive_conversation(conn: sqlite3.Connection, conversation_id: str) -> None:
    _require(conn, conversation_id)
    conn.execute(
        "UPDATE conversation SET state = 'stopped' WHERE id = ? AND state = 'archived'",
        (conversation_id,),
    )


def set_resume_failed(conn: sqlite3.Connection, conversation_id: str, reason: str | None) -> None:
    """The last failed resume's reason code (cleared by a successful launch)."""
    conn.execute(
        "UPDATE conversation SET resume_failed = ? WHERE id = ?", (reason, conversation_id)
    )


def rename_conversation(conn: sqlite3.Connection, conversation_id: str, title: str) -> None:
    """A user's title (``bad_title`` when empty or over TITLE_MAX characters)."""
    title = title.strip()
    if not title or len(title) > TITLE_MAX:
        raise ConversationError("bad_title", conversation_id)
    c = _require(conn, conversation_id)
    if c.ticket_id is not None:  # one title per ticket (011): the whole ticket is renamed
        set_ticket_title(conn, c.ticket_id, title, "user")
        return
    conn.execute(
        "UPDATE conversation SET title = ?, title_source = 'user' WHERE id = ?",
        (title, conversation_id),
    )


# Code points that continue the grapheme before them (an approximation of UAX #29 with no new
# dependency): combining marks, joiners, variation selectors, emoji modifiers and tags.
def _extends(ch: str) -> bool:
    o = ord(ch)
    return (
        unicodedata.category(ch) in ("Mn", "Me", "Mc")
        or o in (0x200C, 0x200D)
        or 0xFE00 <= o <= 0xFE0F
        or 0xE0100 <= o <= 0xE01EF
        or 0x1F3FB <= o <= 0x1F3FF
        or 0xE0020 <= o <= 0xE007F
    )


def _regional(ch: str) -> bool:
    return 0x1F1E6 <= ord(ch) <= 0x1F1FF


def _boundary(text: str, i: int) -> bool:
    """Whether a cut between text[i - 1] and text[i] keeps every grapheme whole."""
    if i <= 0 or i >= len(text):
        return True
    prev, ch = text[i - 1], text[i]
    if _extends(ch) or prev == "‍":
        return False
    if _regional(prev) and _regional(ch):
        run = 0
        while i - 1 - run >= 0 and _regional(text[i - 1 - run]):
            run += 1
        return run % 2 == 0  # flags are pairs: never split one
    return True


def title_from_text(text: str, limit: int = TITLE_FROM_MESSAGE_MAX) -> str:
    """First non-empty line, at most ``limit`` characters, cut on a grapheme boundary (R17)."""
    line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    if len(line) <= limit:
        return line
    cut = limit
    while cut > 0 and not _boundary(line, cut):
        cut -= 1
    return line[: cut or limit].rstrip()


def title_from_first_message(conn: sqlite3.Connection, conversation_id: str, text: str) -> bool:
    """Title an untitled conversation from its first user message; True when it did."""
    title = title_from_text(text)
    if not title:
        return False
    t = conn.execute(
        "SELECT t.id FROM ticket t JOIN conversation c ON c.ticket_id = t.id"
        " WHERE c.id = ? AND t.title = '' AND t.title_source = 'first_message'",
        (conversation_id,),
    ).fetchone()
    if t is not None:  # 011 FR-030: the ticket's provisional title, on all its threads
        set_ticket_title(conn, t["id"], title, "first_message")
        return True
    cur = conn.execute(
        "UPDATE conversation SET title = ? WHERE id = ? AND title = ''"
        " AND title_source = 'first_message'",
        (title, conversation_id),
    )
    return cur.rowcount == 1


# --- the record of a conversation (Constitution VI, the conversation exception) --------------


def add_conversation_message(
    conn: sqlite3.Connection,
    *,
    conversation_id: str,
    author: str,
    text: str,
    max_age_days: int | None,
    max_messages: int | None,
    launch_id: str | None = None,
    user_id: str | None = None,
    mentions: tuple[str, ...] = (),
    truncated: bool = False,
    missed: bool = False,
    origin: str | None = None,
    created_at: str | None = None,
    kind: str | None = None,
) -> str:
    """Add a row to a conversation's record and apply the project's retention (R10). The 001
    ``thread`` column is filled with the member's name (or "room") so 001 views keep working.
    ``kind`` is "retry" only for the text a Retry press sent (006 R4)."""
    c = _require(conn, conversation_id)
    mid = new_id()
    conn.execute(
        "INSERT INTO room_message (id, workspace, thread, launch_id, author, user_id, mentions,"
        " text, truncated, missed, origin, created_at, conversation_id, kind)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (mid, c.workspace, c.member or ROOM, launch_id, author, user_id,
         json.dumps(list(mentions)), text, int(truncated), int(missed), origin,
         created_at or now(), conversation_id, kind),
    )  # fmt: skip
    if max_age_days is not None and max_messages is not None:  # unknown limits never delete
        prune_conversation(
            conn, conversation_id, max_age_days=max_age_days, max_messages=max_messages
        )
    return mid


def prune_conversation(
    conn: sqlite3.Connection, conversation_id: str, *, max_age_days: int, max_messages: int
) -> int:
    """Retention per conversation: the newest ``max_messages`` rows, none older than
    ``max_age_days``. Marks the conversation pruned when anything went (FR-006); search rows go
    with the messages (triggers). Returns how many rows were removed."""
    cutoff = (datetime.fromisoformat(now()) - timedelta(days=max_age_days)).isoformat()
    cur = conn.execute(
        "DELETE FROM room_message WHERE conversation_id = ? AND (created_at < ? OR id NOT IN"
        " (SELECT id FROM room_message WHERE conversation_id = ?"
        " ORDER BY created_at DESC, id DESC LIMIT ?))",
        (conversation_id, cutoff, conversation_id, max_messages),
    )
    removed = cur.rowcount
    if removed > 0:
        conn.execute("UPDATE conversation SET pruned_at = ? WHERE id = ?", (now(), conversation_id))
    _prune_workbench(conn, conversation_id, cutoff)
    _wipe(conn, cur)
    return removed


def _prune_workbench(conn: sqlite3.Connection, conversation_id: str, cutoff: str) -> None:
    """007: the Files tool's rows follow the conversation's retention. Notes and marks older
    than its age limit expire; then a version whose reply went (or, named by none, first seen
    before the limit) goes once no note or mark keeps it. Nothing is left pointing at nothing.
    A note being sent now stays (its Send marks it sent or gives it back; the next sweep then
    decides), so retention never deletes what is being typed into a session."""
    conn.execute(
        "DELETE FROM file_note WHERE conversation_id = ? AND created_at < ? AND state != 'sending'",
        (conversation_id, cutoff),
    )
    conn.execute(
        "DELETE FROM file_mark WHERE conversation_id = ? AND at < ?", (conversation_id, cutoff)
    )
    conn.execute(
        "DELETE FROM file_version WHERE id IN (SELECT v.id FROM file_version v"  # noqa: S608
        " WHERE v.conversation_id = ? AND CASE WHEN v.message_id IS NULL"
        " THEN v.first_seen_at < ?"
        " ELSE NOT EXISTS (SELECT 1 FROM room_message r WHERE r.id = v.message_id) END"
        f" AND NOT ({_ANNOTATED}))",
        (conversation_id, cutoff),
    )


def clear_plan_versions(conn: sqlite3.Connection, conversation_id: str) -> int:
    """A conversation's captured plan documents go with its record (FR-045, Constitution VI)."""
    cur = conn.execute("DELETE FROM plan_version WHERE conversation_id = ?", (conversation_id,))
    return cur.rowcount


@dataclass(frozen=True)
class PlanVersion:
    conversation_id: str
    sha256: str
    name: str
    captured_at: str
    size: int
    truncated: bool


def add_plan_version(
    conn: sqlite3.Connection,
    conversation_id: str,
    *,
    sha256: str,
    name: str,
    size: int,
    truncated: bool,
    captured_at: str | None = None,
) -> bool:
    """Record one captured plan document; False when this conversation already has that hash."""
    cur = conn.execute(
        "INSERT OR IGNORE INTO plan_version (conversation_id, sha256, name, captured_at, size,"
        " truncated) VALUES (?, ?, ?, ?, ?, ?)",
        (conversation_id, sha256, name, captured_at or now(), size, int(truncated)),
    )
    return cur.rowcount == 1


def plan_versions(conn: sqlite3.Connection, conversation_id: str) -> list[PlanVersion]:
    """A conversation's plan documents, newest first."""
    rows = conn.execute(
        "SELECT * FROM plan_version WHERE conversation_id = ?"
        " ORDER BY captured_at DESC, rowid DESC",
        (conversation_id,),
    ).fetchall()
    return [
        PlanVersion(r["conversation_id"], r["sha256"], r["name"], r["captured_at"], r["size"],
                    bool(r["truncated"]))
        for r in rows
    ]  # fmt: skip


def delete_plan_version(conn: sqlite3.Connection, conversation_id: str, sha256: str) -> None:
    conn.execute(
        "DELETE FROM plan_version WHERE conversation_id = ? AND sha256 = ?",
        (conversation_id, sha256),
    )


def clear_conversation(conn: sqlite3.Connection, conversation_id: str) -> int:
    """Delete a conversation's whole record (and its search rows); returns the count."""
    cur = conn.execute("DELETE FROM room_message WHERE conversation_id = ?", (conversation_id,))
    removed = cur.rowcount
    _wipe(conn, cur)
    return removed


def _page_cursor(at: str, row_id: str) -> str:
    return json.dumps([at, row_id], separators=(",", ":"))


def _parse_page_cursor(cursor: str) -> tuple[str, str]:
    try:
        value = json.loads(cursor)
    except ValueError as e:
        raise ValueError("bad_cursor") from e
    match value:
        case [str() as at, str() as row_id]:
            return at, row_id
        case _:
            raise ValueError("bad_cursor")


def conversation_message(
    conn: sqlite3.Connection, conversation_id: str, message_id: str
) -> RoomMessage | None:
    """One row of a conversation's record, if it is still kept."""
    r = conn.execute(
        "SELECT * FROM room_message WHERE conversation_id = ? AND id = ?",
        (conversation_id, message_id),
    ).fetchone()
    return _room_message(r) if r else None


def conversation_messages(
    conn: sqlite3.Connection,
    conversation_id: str,
    *,
    before: str | None = None,
    limit: int = 200,
    max_age_days: int | None = None,
    max_messages: int | None = None,
) -> MessagePage:
    """One page of a conversation's record, oldest first, ending just before ``before`` (the
    newest page when None). Pass the project's limits to apply retention on read too (R10);
    ValueError("bad_cursor") for a cursor this function did not produce."""
    if max_age_days is not None and max_messages is not None:
        prune_conversation(
            conn, conversation_id, max_age_days=max_age_days, max_messages=max_messages
        )
    where, args = "conversation_id = ?", [conversation_id]
    if before is not None:
        at, row_id = _parse_page_cursor(before)
        where += " AND (created_at < ? OR (created_at = ? AND id < ?))"
        args += [at, at, row_id]
    rows = conn.execute(
        f"SELECT * FROM room_message WHERE {where}"  # noqa: S608 - fixed fragments only
        " ORDER BY created_at DESC, id DESC LIMIT ?",
        (*args, limit + 1),
    ).fetchall()
    page = rows[:limit]
    oldest = page[-1] if page else None
    more = len(rows) > limit and oldest is not None
    return MessagePage(
        [_room_message(r) for r in reversed(page)],
        _page_cursor(oldest["created_at"], oldest["id"]) if more and oldest else None,
    )


def recent_replies(
    conn: sqlite3.Connection, workspace: str, *, limit: int, max_age_days: int | None = None
) -> list[tuple[str, RoomMessage]]:
    """The newest reply of each of a project's most recently active conversations, newest first,
    as (conversation id, reply). Archived ones and replies past the project's retention are left
    out. Read only: it runs on every live refresh, so what retention removes goes on a thread's
    own read (R10). The conversations scanned are capped, each by its index."""
    cutoff = None
    if max_age_days is not None:
        cutoff = (datetime.fromisoformat(now()) - timedelta(days=max_age_days)).isoformat()
    found: list[tuple[str, RoomMessage]] = []
    for c in conn.execute(
        "SELECT id FROM conversation WHERE workspace = ? AND state != 'archived'"
        " ORDER BY last_activity_at DESC LIMIT ?",
        (workspace, limit * 4),
    ).fetchall():
        row = conn.execute(
            "SELECT * FROM room_message WHERE conversation_id = ? AND author != 'user'"
            " ORDER BY created_at DESC, id DESC LIMIT 1",
            (c["id"],),
        ).fetchone()
        if row is not None and (cutoff is None or row["created_at"] >= cutoff):
            found.append((c["id"], _room_message(row)))
    found.sort(key=lambda f: f[1].created_at, reverse=True)
    return found[:limit]


def list_conversations(
    conn: sqlite3.Connection,
    *,
    workspaces: Sequence[str],
    member: str | None = None,
    lead_only: bool = False,
    states: Sequence[str] | None = None,
    include_archived: bool = False,
    cursor: str | None = None,
    limit: int = LIST_PAGE,
    viewer_id: str | None = None,
    outcome: str | None = None,
) -> ConversationPage:
    """Conversations of the given projects (the ones the caller may see): running first, then
    the ones ``viewer_id`` pinned, then most recently active (FR-004), across pages, so neither
    is ever pushed to a later page. Archived ones only with ``include_archived``, or with
    ``outcome`` (013): only the threads of tickets that ended so, archived ones included.
    ValueError("bad_cursor") for a cursor this function did not produce."""
    if not workspaces:
        return ConversationPage([], None)
    where = ["workspace IN (SELECT value FROM json_each(?))"]
    args: list[object] = [json.dumps(list(workspaces))]
    if lead_only:
        where.append("member IS NULL")
    elif member is not None:
        where.append("member = ?")
        args.append(member)
    if states is not None:
        where.append("state IN (SELECT value FROM json_each(?))")
        args.append(json.dumps(list(states)))
    if outcome is not None:
        where.append("ticket_id IN (SELECT id FROM ticket WHERE outcome = ?)")
        args.append(outcome)
    elif not include_archived:
        where.append("state != 'archived'")
    rank = (
        "(CASE WHEN state = 'running' THEN 2 ELSE 0 END + CASE WHEN EXISTS (SELECT 1 FROM pin"
        " WHERE pin.conversation_id = conversation.id AND pin.user_id = ?) THEN 1 ELSE 0 END)"
    )
    after = ""
    after_args: list[object] = []
    if cursor is not None:
        r, at, row_id = _parse_rank_cursor(cursor)
        after = (
            " WHERE (rank < ? OR (rank = ? AND (last_activity_at < ?"
            " OR (last_activity_at = ? AND id < ?))))"
        )
        after_args = [r, r, at, at, row_id]
    # Only the fixed fragments above are joined in; every value is a bound parameter.
    sql = (
        f"SELECT * FROM (SELECT *, {rank} AS rank FROM conversation"  # noqa: S608
        f" WHERE {' AND '.join(where)}){after}"
        " ORDER BY rank DESC, last_activity_at DESC, id DESC LIMIT ?"
    )
    rows = conn.execute(sql, (viewer_id or "", *args, *after_args, limit + 1)).fetchall()
    page = rows[:limit]
    last = page[-1] if page else None
    more = len(rows) > limit
    return ConversationPage(
        [_conversation(r) for r in page],
        json.dumps([last["rank"], last["last_activity_at"], last["id"]], separators=(",", ":"))
        if more and last
        else None,
    )


def _parse_rank_cursor(cursor: str) -> tuple[int, str, str]:
    try:
        value = json.loads(cursor)
    except ValueError as e:
        raise ValueError("bad_cursor") from e
    match value:
        case [int() as r, str() as at, str() as row_id] if not isinstance(r, bool):
            return r, at, row_id
        case _:
            raise ValueError("bad_cursor")


# --- folder claims (R4; 011 D-30: up to the project's limit of running conversations) --------


def claim_folder(
    conn: sqlite3.Connection,
    *,
    folder: str,
    conversation_id: str,
    launch_id: str,
    at: str | None = None,
    limit: int = 1,
) -> None:
    """Claim a real folder for a launch's conversation. Call it inside ``transaction`` with the
    launch record, so both land or neither does: the outermost level is BEGIN IMMEDIATE, so the
    count read here cannot change before the insert. Raises FolderHeld when the folder already
    holds ``limit`` running conversations (or this conversation is running already), and
    AlreadyInTicket when the conversation's ticket already has a running thread for the same
    agent (011 FR-020)."""
    folder = canonical_folder(folder)  # older rows were respelt once (db migration 11)
    holders = folder_holders(conn, folder)
    if conversation_id in holders or len(holders) >= limit:
        raise FolderHeld(folder, holders[0] if holders else conversation_id, holders)
    twin = conn.execute(
        "SELECT f.conversation_id FROM folder_claim f JOIN conversation c"
        " ON c.id = f.conversation_id JOIN conversation me ON me.id = ?"
        " WHERE c.ticket_id = me.ticket_id AND c.member IS me.member AND c.id != me.id",
        (conversation_id,),
    ).fetchone()
    if twin is not None:
        raise AlreadyInTicket(twin["conversation_id"])
    try:
        conn.execute(
            "INSERT INTO folder_claim (folder, conversation_id, launch_id, claimed_at)"
            " VALUES (?, ?, ?, ?)",
            (folder, conversation_id, launch_id, at or now()),
        )
    except sqlite3.IntegrityError as e:  # the conversation holds another folder already
        if "folder_claim.conversation_id" not in str(e):
            raise
        raise FolderHeld(folder, conversation_id, (conversation_id,)) from e


def canonical_folder(folder: str) -> str:
    """One spelling per folder, so a folder reached two ways is still one claim (FR-012):
    links resolved (/tmp and /private/tmp on macOS), and each existing component spelled as it
    is on disk, so on a case-insensitive filesystem (macOS's default) /x/Repo and /x/repo are
    one folder (Codex G010-2). A part that does not exist yet (a copy Claude Code has still to
    create) is kept as given."""
    real = os.path.realpath(folder)
    out = os.sep
    parts = [p for p in real.split(os.sep) if p]
    for i, part in enumerate(parts):
        candidate = os.path.join(out, part)
        if not os.path.lexists(candidate):
            return os.path.join(out, *parts[i:])
        out = os.path.join(out, _on_disk(out, part))
    return out


def _on_disk(parent: str, part: str) -> str:
    """The name ``part`` has in ``parent`` as stored: itself when listed as is, else the one
    entry the filesystem matched it to (case or Unicode form differing)."""
    try:
        names = os.listdir(parent)
    except OSError:
        return part
    if part in names:
        return part
    want = unicodedata.normalize("NFC", part).casefold()
    matches = [n for n in names if unicodedata.normalize("NFC", n).casefold() == want]
    if len(matches) == 1 and os.path.samefile(os.path.join(parent, part),
                                              os.path.join(parent, matches[0])):  # fmt: skip
        return matches[0]
    return part


def normalise_claims(conn: sqlite3.Connection) -> None:
    """Respell claims recorded before ``canonical_folder`` knew about case, so an existing claim
    still matches the folder it holds. A row whose new spelling is already claimed stays. Run
    once, by database migration 11."""
    for r in conn.execute("SELECT folder FROM folder_claim").fetchall():
        new = canonical_folder(r["folder"])
        if new != r["folder"]:
            with contextlib.suppress(sqlite3.IntegrityError):
                conn.execute("UPDATE folder_claim SET folder = ? WHERE folder = ?",
                             (new, r["folder"]))  # fmt: skip


def folder_holders(conn: sqlite3.Connection, folder: str) -> list[str]:
    """Every running conversation holding a folder, oldest claim first."""
    rows = conn.execute(
        "SELECT conversation_id FROM folder_claim WHERE folder = ? ORDER BY claimed_at, rowid",
        (canonical_folder(folder),),
    ).fetchall()
    return [r["conversation_id"] for r in rows]


def folder_holder(conn: sqlite3.Connection, folder: str) -> str | None:
    holders = folder_holders(conn, folder)
    return holders[0] if holders else None


def launch_claims(conn: sqlite3.Connection, launch_id: str) -> bool:
    r = conn.execute("SELECT 1 FROM folder_claim WHERE launch_id = ?", (launch_id,)).fetchone()
    return r is not None


def release_claim(conn: sqlite3.Connection, launch_id: str) -> None:
    conn.execute("DELETE FROM folder_claim WHERE launch_id = ?", (launch_id,))


def release_ended_claims(conn: sqlite3.Connection) -> int:
    """Every reconciler tick: no ended launch keeps a folder."""
    cur = conn.execute(
        "DELETE FROM folder_claim WHERE launch_id NOT IN"
        " (SELECT id FROM launch_record WHERE ended_at IS NULL)"
    )
    return cur.rowcount


def move_claim(conn: sqlite3.Connection, launch_id: str, conversation_id: str) -> None:
    """After /clear the launch's folder belongs to the conversation that took over."""
    conn.execute(
        "UPDATE folder_claim SET conversation_id = ? WHERE launch_id = ?",
        (conversation_id, launch_id),
    )


# --- pins, reviews, lifecycle, brief revisions -----------------------------------------------


def pin_conversation(conn: sqlite3.Connection, user_id: str, conversation_id: str) -> None:
    conn.execute(
        "INSERT INTO pin (user_id, conversation_id, pinned_at) VALUES (?, ?, ?)"
        " ON CONFLICT (user_id, conversation_id) DO NOTHING",
        (user_id, conversation_id, now()),
    )


def unpin_conversation(conn: sqlite3.Connection, user_id: str, conversation_id: str) -> None:
    conn.execute(
        "DELETE FROM pin WHERE user_id = ? AND conversation_id = ?", (user_id, conversation_id)
    )


def pinned_conversations(conn: sqlite3.Connection, user_id: str) -> set[str]:
    rows = conn.execute("SELECT conversation_id FROM pin WHERE user_id = ?", (user_id,))
    return {r["conversation_id"] for r in rows}


def mark_reviewed(
    conn: sqlite3.Connection,
    *,
    conversation_id: str,
    user_id: str,
    target_kind: str,
    target_ref: str,
) -> bool:
    """Mark one reply (``room_message.id``) or one plan file version (``<name>@<sha256>``) as
    reviewed. A newer reply or a changed hash is a new target, with no review yet. False when
    this user had already marked it."""
    cur = conn.execute(
        "INSERT INTO plan_review (id, conversation_id, user_id, reviewed_at, target_kind,"
        " target_ref) VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT"
        " (conversation_id, target_kind, target_ref, user_id) DO NOTHING",
        (new_id(), conversation_id, user_id, now(), target_kind, target_ref),
    )
    return cur.rowcount == 1


def is_reviewed(
    conn: sqlite3.Connection, conversation_id: str, target_kind: str, target_ref: str
) -> bool:
    r = conn.execute(
        "SELECT 1 FROM plan_review WHERE conversation_id = ? AND target_kind = ?"
        " AND target_ref = ?",
        (conversation_id, target_kind, target_ref),
    ).fetchone()
    return r is not None


@dataclass(frozen=True)
class Review:
    conversation_id: str
    user_id: str
    reviewed_at: str
    target_kind: str  # "reply" | "plan_file"
    target_ref: str  # room_message.id, or "<file name>@<sha256>"


def reviews(conn: sqlite3.Connection, conversation_id: str) -> list[Review]:
    """Every "Reviewed plan" mark on a conversation, newest first."""
    rows = conn.execute(
        "SELECT * FROM plan_review WHERE conversation_id = ? ORDER BY reviewed_at DESC, id DESC",
        (conversation_id,),
    ).fetchall()
    return [
        Review(r["conversation_id"], r["user_id"], r["reviewed_at"], r["target_kind"],
               r["target_ref"])
        for r in rows
    ]  # fmt: skip


def clear_reviews(conn: sqlite3.Connection, conversation_id: str) -> None:
    """Marks on a cleared record point at nothing; they go with it."""
    conn.execute("DELETE FROM plan_review WHERE conversation_id = ?", (conversation_id,))


def plan_member_conversations(conn: sqlite3.Connection, conversation_id: str) -> list[Conversation]:
    """The member plan conversations started with a lead plan conversation (FR-041)."""
    rows = conn.execute(
        "SELECT * FROM conversation WHERE origin = 'plan_member' AND origin_id = ?"
        " ORDER BY created_at, id",
        (conversation_id,),
    ).fetchall()
    return [_conversation(r) for r in rows]


def add_lifecycle_event(
    conn: sqlite3.Connection,
    conversation_id: str,
    kind: str,
    source: str,
    *,
    user_id: str | None = None,
    detail: dict[str, object] | None = None,
    at: str | None = None,
) -> str:
    """Append to a conversation's timeline (FR-017, FR-036). ``source`` is board, cli, tmux or
    hook:<Event>; ``detail`` keeps only allow-listed scalar keys, never text."""
    kept = {
        k: v
        for k, v in (detail or {}).items()
        if k in LIFECYCLE_DETAIL_KEYS and (v is None or isinstance(v, (str, int, bool)))
    }
    eid = new_id()
    conn.execute(
        "INSERT INTO lifecycle_event (id, conversation_id, at, kind, user_id, source, detail)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (eid, conversation_id, at or now(), kind, user_id, source,
         json.dumps(kept, ensure_ascii=False, sort_keys=True)),
    )  # fmt: skip
    return eid


def lifecycle_events(conn: sqlite3.Connection, conversation_id: str) -> list[LifecycleEvent]:
    rows = conn.execute(
        "SELECT * FROM lifecycle_event WHERE conversation_id = ? ORDER BY at, id",
        (conversation_id,),
    ).fetchall()
    return [
        LifecycleEvent(
            id=r["id"],
            conversation_id=r["conversation_id"],
            at=r["at"],
            kind=r["kind"],
            user_id=r["user_id"],
            source=r["source"],
            detail=json.loads(r["detail"] or "{}"),
        )
        for r in rows
    ]


def add_brief_revision(
    conn: sqlite3.Connection,
    workspace: str,
    *,
    sha256: str,
    user_id: str | None = None,
    at: str | None = None,
) -> int:
    """Record the next brief revision of a project and return its number (1, 2, ...)."""
    with transaction(conn):
        r = conn.execute(
            "SELECT COALESCE(MAX(revision), 0) + 1 FROM brief_revision WHERE workspace = ?",
            (workspace,),
        ).fetchone()
        revision = int(r[0])
        conn.execute(
            "INSERT INTO brief_revision (workspace, revision, created_at, user_id, sha256)"
            " VALUES (?, ?, ?, ?, ?)",
            (workspace, revision, at or now(), user_id, sha256),
        )
    return revision


@dataclass(frozen=True)
class BriefRevision:
    workspace: str
    revision: int
    created_at: str
    user_id: str | None
    sha256: str  # of the revision's content manifest


def latest_brief_revision(conn: sqlite3.Connection, workspace: str) -> BriefRevision | None:
    r = conn.execute(
        "SELECT * FROM brief_revision WHERE workspace = ? ORDER BY revision DESC LIMIT 1",
        (workspace,),
    ).fetchone()
    if r is None:
        return None
    return BriefRevision(r["workspace"], r["revision"], r["created_at"], r["user_id"], r["sha256"])


def briefed_conversations(conn: sqlite3.Connection, workspace: str) -> list[str]:
    """Conversations of a project that started with a brief: the ones a brief change can make
    outdated (FR-052)."""
    rows = conn.execute(
        "SELECT id FROM conversation WHERE workspace = ? AND brief_revision_started IS NOT NULL"
        " AND state != 'archived'",
        (workspace,),
    ).fetchall()
    return [r["id"] for r in rows]


def current_brief_revision(conn: sqlite3.Connection, workspace: str) -> int | None:
    r = conn.execute(
        "SELECT MAX(revision) FROM brief_revision WHERE workspace = ?", (workspace,)
    ).fetchone()
    return int(r[0]) if r[0] is not None else None


def conversation_timeline(
    conn: sqlite3.Connection, conversation_id: str
) -> list[dict[str, object]]:
    """FR-036: a conversation's observed lifecycle, oldest first, never content. Lifecycle events,
    plus observations of its own Claude sessions (and liveness while a launch worked in it), so
    events from before a /clear stay with the earlier conversation."""
    events: list[dict[str, object]] = [
        {"at": e.at, "kind": e.kind, "source": e.source, "detail": e.detail}
        for e in lifecycle_events(conn, conversation_id)
    ]
    rows = conn.execute(
        "SELECT o.kind, o.source, o.received_at, o.detail FROM observation o"
        " JOIN launch_conversation lc ON lc.launch_id = o.launch_id"
        " WHERE lc.conversation_id = ? AND (o.claude_session_id = lc.claude_session_id"
        " OR (o.claude_session_id IS NULL AND o.received_at >= lc.from_at"
        " AND (lc.to_at IS NULL OR o.received_at <= lc.to_at)))"
        " ORDER BY o.received_at, o.id",
        (conversation_id,),
    ).fetchall()
    events += [
        {"at": r["received_at"], "kind": r["kind"], "source": r["source"],
         "detail": json.loads(r["detail"] or "{}")}
        for r in rows
    ]  # fmt: skip
    # 006 R3: each session lock, as "locked" and "unlocked" with who (a user id: the service
    # shows the name). Kept in session_lock, not as lifecycle kinds (no CHECK rebuild).
    for lk in session_locks(conn, conversation_id):
        events.append({"at": lk.locked_at, "kind": "locked", "source": "board", "detail": {},
                       "user_id": lk.locked_by})  # fmt: skip
        if lk.unlocked_at is not None:
            events.append({"at": lk.unlocked_at, "kind": "unlocked", "source": "board",
                           "detail": {}, "user_id": lk.unlocked_by})  # fmt: skip
    return sorted(events, key=lambda e: str(e["at"]))


# --- 006: saved prompts, attachments and session locks (006 data-model.md, schema v13) -------

PROMPT_LIMIT = 50  # per (project, scope, member)


class PromptError(RuntimeError):
    """A refused saved-prompt change; ``code`` is language-neutral (Constitution XI)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class SavedPrompt:
    id: str
    workspace: str
    scope: str  # "project" | "member" | "lead"
    member: str | None  # set only for scope "member"
    label: str
    text: str
    created_by: str
    created_at: str
    updated_by: str | None
    updated_at: str | None


def _prompt(r: sqlite3.Row) -> SavedPrompt:
    return SavedPrompt(
        r["id"], r["workspace"], r["scope"], r["member"], r["label"], r["text"],
        r["created_by"], r["created_at"], r["updated_by"], r["updated_at"],
    )  # fmt: skip


def list_prompts(conn: sqlite3.Connection, workspace: str) -> list[SavedPrompt]:
    """Every saved prompt of a project, by label (the board puts the scope's own first)."""
    rows = conn.execute(
        "SELECT * FROM saved_prompt WHERE workspace = ? ORDER BY label, id", (workspace,)
    ).fetchall()
    return [_prompt(r) for r in rows]


def get_prompt(conn: sqlite3.Connection, workspace: str, prompt_id: str) -> SavedPrompt | None:
    """One of the project's saved prompts; another project's id is not found."""
    r = conn.execute(
        "SELECT * FROM saved_prompt WHERE id = ? AND workspace = ?", (prompt_id, workspace)
    ).fetchone()
    return _prompt(r) if r else None


def add_prompt(
    conn: sqlite3.Connection,
    *,
    workspace: str,
    scope: str,
    member: str | None,
    label: str,
    text: str,
    user_id: str,
    at: str | None = None,
) -> SavedPrompt:
    """Save a prompt (already validated by the service). PromptError("prompt_limit") when its
    (project, scope, member) holds PROMPT_LIMIT already, counted in the insert's transaction."""
    pid = new_id()
    with transaction(conn):
        n = conn.execute(
            "SELECT COUNT(*) FROM saved_prompt WHERE workspace = ? AND scope = ? AND member IS ?",
            (workspace, scope, member),
        ).fetchone()[0]
        if n >= PROMPT_LIMIT:
            raise PromptError("prompt_limit")
        conn.execute(
            "INSERT INTO saved_prompt (id, workspace, scope, member, label, text, created_by,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (pid, workspace, scope, member, label, text, user_id, at or now()),
        )
    found = get_prompt(conn, workspace, pid)
    assert found is not None
    return found


def update_prompt(
    conn: sqlite3.Connection,
    workspace: str,
    prompt_id: str,
    *,
    user_id: str,
    label: str | None = None,
    text: str | None = None,
    at: str | None = None,
) -> SavedPrompt | None:
    """Change a prompt's label and/or text (its scope is fixed at creation); None if not found."""
    cur = conn.execute(
        "UPDATE saved_prompt SET label = COALESCE(?, label), text = COALESCE(?, text),"
        " updated_by = ?, updated_at = ? WHERE id = ? AND workspace = ?",
        (label, text, user_id, at or now(), prompt_id, workspace),
    )
    return get_prompt(conn, workspace, prompt_id) if cur.rowcount else None


def delete_prompt(conn: sqlite3.Connection, workspace: str, prompt_id: str) -> bool:
    cur = conn.execute(
        "DELETE FROM saved_prompt WHERE id = ? AND workspace = ?", (prompt_id, workspace)
    )
    return cur.rowcount == 1


MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024  # 10,485,760, as the table's CHECK
UNSENT_PER_USER = 20  # uploads not yet sent, per user (Codex review: quota)
UNSENT_TOTAL_BYTES = 200 * 1024 * 1024  # and their size, all users together


class AttachmentError(RuntimeError):
    """A refused attachment change (``upload_quota``, ``bad_attachment``); language-neutral."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Attachment:
    id: str
    conversation_id: str
    launch_id: str
    state: str  # "uploaded" | "sending" | "sent"
    message_id: str | None  # set once sent
    uploaded_by: str
    uploaded_at: str
    media_type: str
    size: int
    name: str  # display only, never part of a path
    reserved_at: str | None = None


def _attachment(r: sqlite3.Row) -> Attachment:
    return Attachment(
        r["id"], r["conversation_id"], r["launch_id"], r["state"], r["message_id"],
        r["uploaded_by"], r["uploaded_at"], r["media_type"], r["size"], r["name"],
        r["reserved_at"],
    )  # fmt: skip


def unsent_usage(conn: sqlite3.Connection, user_id: str) -> tuple[int, int]:
    """(this user's unsent uploads, the size of all unsent uploads): what the quota counts."""
    r = conn.execute(
        "SELECT COALESCE(SUM(uploaded_by = ?), 0) AS mine, COALESCE(SUM(size), 0) AS total"
        " FROM attachment WHERE state != 'sent'",
        (user_id,),
    ).fetchone()
    return int(r["mine"]), int(r["total"])


def add_attachment(
    conn: sqlite3.Connection,
    *,
    conversation_id: str,
    launch_id: str,
    uploaded_by: str,
    media_type: str,
    size: int,
    name: str,
    attachment_id: str | None = None,
    at: str | None = None,
) -> Attachment:
    """Record an upload whose file is already in place (pass its ``attachment_id``). The quota
    is checked in the insert's transaction: AttachmentError("upload_quota") when the user has
    UNSENT_PER_USER unsent uploads, or all unsent ones would pass UNSENT_TOTAL_BYTES."""
    aid = attachment_id or new_id()
    with transaction(conn):
        mine, total = unsent_usage(conn, uploaded_by)
        if mine >= UNSENT_PER_USER or total + size > UNSENT_TOTAL_BYTES:
            raise AttachmentError("upload_quota")
        conn.execute(
            "INSERT INTO attachment (id, conversation_id, launch_id, state, uploaded_by,"
            " uploaded_at, media_type, size, name) VALUES (?, ?, ?, 'uploaded', ?, ?, ?, ?, ?)",
            (aid, conversation_id, launch_id, uploaded_by, at or now(), media_type, size, name),
        )
    found = get_attachment(conn, aid)
    assert found is not None
    return found


def get_attachment(conn: sqlite3.Connection, attachment_id: str) -> Attachment | None:
    r = conn.execute("SELECT * FROM attachment WHERE id = ?", (attachment_id,)).fetchone()
    return _attachment(r) if r else None


def _ids(ids: Sequence[str]) -> str:
    return json.dumps(list(ids))


def reserve_attachments(
    conn: sqlite3.Connection,
    ids: Sequence[str],
    *,
    conversation_id: str,
    user_id: str,
    at: str | None = None,
) -> None:
    """Take uploads for one compose, all or none: each must be this user's, in this
    conversation and still ``uploaded``, with no id twice. Otherwise
    AttachmentError("bad_attachment") and nothing is reserved, so two composes naming the same
    upload never both send it (Codex review)."""
    if not ids:
        return
    if len(set(ids)) != len(ids):
        raise AttachmentError("bad_attachment")
    with transaction(conn):
        cur = conn.execute(
            "UPDATE attachment SET state = 'sending', reserved_at = ?"
            " WHERE id IN (SELECT value FROM json_each(?)) AND state = 'uploaded'"
            " AND uploaded_by = ? AND conversation_id = ?",
            (at or now(), _ids(ids), user_id, conversation_id),
        )
        if cur.rowcount != len(ids):
            raise AttachmentError("bad_attachment")


def release_attachments(conn: sqlite3.Connection, ids: Sequence[str]) -> int:
    """A refused or failed compose gives its reserved uploads back; a sent one never goes back."""
    cur = conn.execute(
        "UPDATE attachment SET state = 'uploaded', reserved_at = NULL"
        " WHERE id IN (SELECT value FROM json_each(?)) AND state = 'sending'",
        (_ids(ids),),
    )
    return cur.rowcount


def mark_sent(conn: sqlite3.Connection, ids: Sequence[str], *, message_id: str) -> None:
    """Reserved uploads become part of their message. Call it in the message's own transaction:
    AttachmentError("bad_attachment") unless every id was reserved, which rolls both back."""
    if not ids:
        return
    if len(set(ids)) != len(ids):
        raise AttachmentError("bad_attachment")
    with transaction(conn):
        cur = conn.execute(
            "UPDATE attachment SET state = 'sent', message_id = ?, reserved_at = NULL"
            " WHERE id IN (SELECT value FROM json_each(?)) AND state = 'sending'",
            (message_id, _ids(ids)),
        )
        if cur.rowcount != len(ids):
            raise AttachmentError("bad_attachment")


def message_exists(conn: sqlite3.Connection, message_id: str) -> bool:
    """Whether a record row is still kept (retention may have removed it)."""
    return (
        conn.execute("SELECT 1 FROM room_message WHERE id = ?", (message_id,)).fetchone()
        is not None
    )


def attachments_for_messages(
    conn: sqlite3.Connection, message_ids: Sequence[str]
) -> dict[str, list[Attachment]]:
    """The attachments of each message that has any, in upload order."""
    if not message_ids:
        return {}
    rows = conn.execute(
        "SELECT * FROM attachment WHERE message_id IN (SELECT value FROM json_each(?))"
        " ORDER BY uploaded_at, id",
        (_ids(message_ids),),
    ).fetchall()
    out: dict[str, list[Attachment]] = {}
    for r in rows:
        out.setdefault(r["message_id"], []).append(_attachment(r))
    return out


def orphaned_attachments(
    conn: sqlite3.Connection, *, unsent_before: str | None = None
) -> list[Attachment]:
    """What a sweep may remove: sent attachments whose message retention removed and, with
    ``unsent_before``, uploads never sent since then. Never a reserved (``sending``) one."""
    rows = conn.execute(
        "SELECT * FROM attachment a WHERE (a.state = 'sent' AND NOT EXISTS"
        " (SELECT 1 FROM room_message m WHERE m.id = a.message_id))"
        " OR (? IS NOT NULL AND a.state = 'uploaded' AND a.uploaded_at < ?)"
        " ORDER BY a.uploaded_at, a.id",
        (unsent_before, unsent_before),
    ).fetchall()
    return [_attachment(r) for r in rows]


def release_stale_reservations(conn: sqlite3.Connection, *, reserved_before: str) -> int:
    """Reservations a compose never finished (the service stopped mid-send) go back."""
    cur = conn.execute(
        "UPDATE attachment SET state = 'uploaded', reserved_at = NULL"
        " WHERE state = 'sending' AND reserved_at < ?",
        (reserved_before,),
    )
    return cur.rowcount


def delete_attachment_rows(
    conn: sqlite3.Connection,
    ids: Sequence[str],
    *,
    state: Literal["uploaded", "sent"] | None = None,
    uploaded_by: str | None = None,
) -> int:
    """Delete attachment rows (their files are the caller's), only in ``state`` and only
    ``uploaded_by`` when given; a reserved (``sending``) row is never deleted."""
    cur = conn.execute(
        "DELETE FROM attachment WHERE id IN (SELECT value FROM json_each(?))"
        " AND state != 'sending' AND (? IS NULL OR state = ?) AND (? IS NULL OR uploaded_by = ?)",
        (_ids(ids), state, state, uploaded_by, uploaded_by),
    )
    return cur.rowcount


def delete_conversation_attachments(conn: sqlite3.Connection, conversation_id: str) -> int:
    """Clearing a conversation's record removes all of its attachments (the folder is the
    caller's)."""
    cur = conn.execute("DELETE FROM attachment WHERE conversation_id = ?", (conversation_id,))
    return cur.rowcount


@dataclass(frozen=True)
class SessionLock:
    id: str
    conversation_id: str
    locked_by: str
    locked_at: str
    unlocked_by: str | None
    unlocked_at: str | None


def _session_lock(r: sqlite3.Row) -> SessionLock:
    return SessionLock(
        r["id"], r["conversation_id"], r["locked_by"], r["locked_at"], r["unlocked_by"],
        r["unlocked_at"],
    )  # fmt: skip


def launch_ticket(conn: sqlite3.Connection, launch_id: str) -> str | None:
    """The ticket of the conversation a launch last worked in, ended or not (`rub status`
    groups sessions by it); None when it never had one."""
    r = conn.execute(
        "SELECT c.ticket_id FROM launch_conversation lc JOIN conversation c"
        " ON c.id = lc.conversation_id WHERE lc.launch_id = ? ORDER BY lc.from_at DESC LIMIT 1",
        (launch_id,),
    ).fetchone()
    return r["ticket_id"] if r else None


def launch_conversation_of(conn: sqlite3.Connection, launch_id: str) -> str | None:
    """The conversation a launch works in now (its lock is that conversation's)."""
    current = current_session(conn, launch_id)
    return current[0] if current else None


def open_lock(conn: sqlite3.Connection, conversation_id: str) -> SessionLock | None:
    """The conversation's lock while it is locked, else None."""
    r = conn.execute(
        "SELECT * FROM session_lock WHERE conversation_id = ? AND unlocked_at IS NULL",
        (conversation_id,),
    ).fetchone()
    return _session_lock(r) if r else None


def session_locks(conn: sqlite3.Connection, conversation_id: str) -> list[SessionLock]:
    """Every lock of a conversation, oldest first (its timeline's ``locked``/``unlocked``)."""
    rows = conn.execute(
        "SELECT * FROM session_lock WHERE conversation_id = ? ORDER BY locked_at, id",
        (conversation_id,),
    ).fetchall()
    return [_session_lock(r) for r in rows]


def clear_session_locks(conn: sqlite3.Connection, conversation_id: str) -> int:
    """Clear (FR-035): the conversation's past locks (its timeline's ``locked``/``unlocked``,
    who and when) go with its record. An open lock is the conversation's state now, not its
    record, and stays: clearing never unlocks. Returns the rows removed."""
    return conn.execute(
        "DELETE FROM session_lock WHERE conversation_id = ? AND unlocked_at IS NOT NULL",
        (conversation_id,),
    ).rowcount


def lock_conversation(
    conn: sqlite3.Connection, conversation_id: str, user_id: str, at: str | None = None
) -> SessionLock:
    """Lock a conversation against typing from the board. ConversationError ``not_found``, or
    ``already_locked`` (the unique open-lock index decides, so two presses lock once). Only that
    index's violation means locked: a foreign-key failure means the conversation is gone."""
    try:
        with transaction(conn):
            _require(conn, conversation_id)
            r = conn.execute(
                "INSERT INTO session_lock (id, conversation_id, locked_by, locked_at)"
                " VALUES (?, ?, ?, ?) RETURNING *",
                (new_id(), conversation_id, user_id, at or now()),
            ).fetchone()
    except sqlite3.IntegrityError as e:
        code = "already_locked" if e.sqlite_errorname == "SQLITE_CONSTRAINT_UNIQUE" else "not_found"
        raise ConversationError(code, conversation_id) from e
    return _session_lock(r)


def unlock_conversation(
    conn: sqlite3.Connection, conversation_id: str, user_id: str, at: str | None = None
) -> SessionLock:
    """End the open lock; ConversationError ``not_found`` or ``not_locked``."""
    _require(conn, conversation_id)
    r = conn.execute(
        "UPDATE session_lock SET unlocked_by = ?, unlocked_at = ?"
        " WHERE conversation_id = ? AND unlocked_at IS NULL RETURNING *",
        (user_id, at or now(), conversation_id),
    ).fetchone()
    if r is None:
        raise ConversationError("not_locked", conversation_id)
    return _session_lock(r)


# --- 008: usage readings from the status line (data-model.md, research U4) ----------------------

# usage key (research U3) -> column; the same names in usage_sample, usage_daily and plan_usage.
USAGE_COLUMNS: dict[str, str] = {
    "model": "model", "effort": "effort", "version": "version", "cost": "cost_usd",
    "lines_added": "lines_added", "lines_removed": "lines_removed", "duration_ms": "duration_ms",
    "context_size": "context_size", "context_tokens": "context_tokens",
    "context_pct": "context_pct", "cur_input": "cur_input", "cur_output": "cur_output",
    "cur_cache_write": "cur_cache_write", "cur_cache_read": "cur_cache_read",
    "five_pct": "five_pct", "five_resets_at": "five_resets_at", "week_pct": "week_pct",
    "week_resets_at": "week_resets_at",
}  # fmt: skip
_CUMULATIVE = ("cost", "lines_added", "lines_removed", "duration_ms")
_PLAN = ("five_pct", "five_resets_at", "week_pct", "week_resets_at")


@dataclass(frozen=True)
class UsageSample:
    session_id: str
    launch_id: str
    conversation_id: str | None
    at: str
    model: str | None
    effort: str | None
    version: str | None
    cost_usd: float | None
    lines_added: int | None
    lines_removed: int | None
    duration_ms: int | None
    context_size: int | None
    context_tokens: int | None
    context_pct: int | None
    cur_input: int | None
    cur_output: int | None
    cur_cache_write: int | None
    cur_cache_read: int | None
    five_pct: int | None
    five_resets_at: int | None
    week_pct: int | None
    week_resets_at: int | None
    baseline: bool


@dataclass(frozen=True)
class PlanUsage:
    at: str
    launch_id: str | None
    five_pct: int | None
    five_resets_at: int | None
    week_pct: int | None
    week_resets_at: int | None


def record_usage(
    conn: sqlite3.Connection,
    launch_id: str,
    session_id: str,
    usage: Mapping[str, object],
    at: str,
    *,
    branch_first: bool,
    local: tzinfo | None = None,
) -> bool:
    """One validated reading (research U3) of ``session_id`` on ``launch_id``, received ``at``,
    in one transaction: the session's newest sample, the amounts it adds to its daily row (the
    host's local day of ``at``, by model) and the plan windows (when it has any).

    Claude Code's cost, lines and duration are cumulative per session (U1), so the daily row
    holds **amounts**: each counter's increase over the session's previous reading, or the value
    itself when it went down (a counter reset). A session's first reading adds its whole value,
    except on a branch (``branch_first``: a fork may carry its parent's totals, U5), where each
    counter's first value, in whichever reading it first comes, is only its baseline (amount
    0). So a switch back to an earlier model the same day adds to that model's row again, never
    to the other's.

    An older reading than the one kept changes neither the sample nor the amounts. A counter a
    reading does not carry keeps its last value in the sample, so the next reading's amount is
    measured from it. The conversation comes from the launch's own binding
    (``launch_conversation``); an unbound session is kept without one. ``local`` is the host's
    zone (None: the system's). False when the launch is unknown (nothing is written)."""
    launch = conn.execute(
        "SELECT workspace, member FROM launch_record WHERE id = ?", (launch_id,)
    ).fetchone()
    if launch is None:
        return False
    # A time ahead of the service's clock is taken as now (review): a skewed or forged one
    # would otherwise make every later, true reading look older and be ignored.
    received = now()
    if datetime.fromisoformat(at) > datetime.fromisoformat(received):
        at = received
    conversation = session_conversation(conn, launch_id, session_id)
    values = {col: usage.get(key) for key, col in USAGE_COLUMNS.items()}
    when = datetime.fromisoformat(at).astimezone(local)
    offset = when.utcoffset()
    day, offset_min = when.date().isoformat(), int(offset.total_seconds() // 60) if offset else 0
    cols = ", ".join(values)
    marks = ", ".join("?" * len(values))
    cumulative = {USAGE_COLUMNS[k] for k in _CUMULATIVE}
    # A counter the reading lacks keeps the session's last value (its next amount's base).
    updates = ", ".join(
        f"{c} = COALESCE(excluded.{c}, usage_sample.{c})" if c in cumulative
        else f"{c} = excluded.{c}"
        for c in values
    )  # fmt: skip
    # Column names are this module's own constants (USAGE_COLUMNS); every value is a parameter.
    sample = (
        "INSERT INTO usage_sample (session_id, launch_id, conversation_id, at, baseline,"  # noqa: S608
        f" {cols}) VALUES (?, ?, ?, ?, ?, {marks}) ON CONFLICT (session_id) DO UPDATE SET"
        f" launch_id = excluded.launch_id, at = excluded.at, {updates},"
        " conversation_id = COALESCE(excluded.conversation_id, usage_sample.conversation_id)"
    )
    with transaction(conn):
        prev = conn.execute(
            "SELECT at, baseline, cost_usd, lines_added, lines_removed, duration_ms"
            " FROM usage_sample"
            " WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        late = prev is not None and datetime.fromisoformat(prev["at"]) > datetime.fromisoformat(at)
        if not late:
            conn.execute(
                sample,
                (session_id, launch_id, conversation, at, int(branch_first and prev is None),
                 *values.values()),
            )  # fmt: skip
        if not late and any(usage.get(k) is not None for k in _CUMULATIVE):
            # The baseline is per counter: a branch's first value of each counter, whenever it
            # first comes (a first reading may carry only the model), not its first reading.
            branch = bool(prev["baseline"]) if prev is not None else branch_first
            before = {k: prev[USAGE_COLUMNS[k]] if prev is not None else None for k in _CUMULATIVE}
            amounts = {
                USAGE_COLUMNS[k]: _amount(
                    usage.get(k), before[k], first=before[k] is None, baseline=branch
                )
                for k in _CUMULATIVE
            }  # fmt: skip
            add = ", ".join(
                f"{c} = CASE WHEN excluded.{c} IS NULL THEN usage_daily.{c}"
                f" ELSE COALESCE(usage_daily.{c}, 0) + excluded.{c} END"
                for c in amounts
            )
            conn.execute(
                "INSERT INTO usage_daily (session_id, day, model, utc_offset_min, conversation_id,"  # noqa: S608
                " launch_id, workspace, member, at, cost_usd, lines_added, lines_removed,"
                " duration_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (session_id, day, model) DO UPDATE SET"
                " utc_offset_min = excluded.utc_offset_min, launch_id = excluded.launch_id,"
                " conversation_id ="
                " COALESCE(excluded.conversation_id, usage_daily.conversation_id),"
                f" at = excluded.at, {add}",
                (session_id, day, usage.get("model") or "", offset_min, conversation, launch_id,
                 launch["workspace"], launch["member"], at, *amounts.values()),
            )  # fmt: skip
        if any(usage.get(k) is not None for k in _PLAN):
            # A window Claude Code no longer reports has passed its reset (docs): it goes.
            conn.execute(
                "INSERT INTO plan_usage (id, at, launch_id, five_pct, five_resets_at, week_pct,"
                " week_resets_at) VALUES (1, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET"
                " at = excluded.at, launch_id = excluded.launch_id,"
                " five_pct = excluded.five_pct, five_resets_at = excluded.five_resets_at,"
                " week_pct = excluded.week_pct, week_resets_at = excluded.week_resets_at"
                " WHERE excluded.at >= plan_usage.at",
                (at, launch_id, *(usage.get(k) for k in _PLAN)),
            )
    return True


def _amount(cur: object, prev: object, *, first: bool, baseline: bool) -> float | int | None:
    """What one cumulative counter adds (U5): None when the reading lacks it; 0 for a branch's
    first value of this counter (its baseline, ``first``: none was kept before); the increase
    over the previous value; the value itself when it went down (a reset, a new epoch) or when
    there is no previous value."""
    if not isinstance(cur, int | float):
        return None
    if first and baseline:
        return 0
    if not isinstance(prev, int | float) or cur < prev:
        return cur
    return round(cur - prev, 9) if isinstance(cur, float) or isinstance(prev, float) else cur - prev


def _usage_sample(r: sqlite3.Row) -> UsageSample:
    return UsageSample(
        session_id=r["session_id"], launch_id=r["launch_id"],
        conversation_id=r["conversation_id"], at=r["at"],
        **{col: r[col] for col in USAGE_COLUMNS.values()},
        baseline=bool(r["baseline"]),
    )  # fmt: skip


def usage_for_session(conn: sqlite3.Connection, session_id: str) -> UsageSample | None:
    """The newest reading of one Claude session, if any."""
    r = conn.execute("SELECT * FROM usage_sample WHERE session_id = ?", (session_id,)).fetchone()
    return _usage_sample(r) if r is not None else None


def plan_usage(conn: sqlite3.Connection) -> PlanUsage | None:
    """The newest plan windows seen from any session (account-wide), if any."""
    r = conn.execute("SELECT * FROM plan_usage WHERE id = 1").fetchone()
    if r is None:
        return None
    return PlanUsage(
        at=r["at"], launch_id=r["launch_id"], five_pct=r["five_pct"],
        five_resets_at=r["five_resets_at"], week_pct=r["week_pct"],
        week_resets_at=r["week_resets_at"],
    )  # fmt: skip


_CONVERSATION_SESSIONS = (
    "SELECT claude_session_id FROM launch_conversation WHERE conversation_id = ?"
    " AND claude_session_id != ''"
)


def clear_usage(conn: sqlite3.Connection, conversation_id: str) -> int:
    """A conversation's usage rows go with its record (research U4, C5): its samples and daily
    rows, also those of its sessions recorded before they were bound. The plan windows are the
    account's and stay; only their link to this conversation's launches goes."""
    with transaction(conn):
        removed = 0
        for table in ("usage_sample", "usage_daily"):
            cur = conn.execute(
                f"DELETE FROM {table} WHERE conversation_id = ?"  # noqa: S608 — fixed names
                f" OR session_id IN ({_CONVERSATION_SESSIONS})",
                (conversation_id, conversation_id),
            )
            removed += cur.rowcount
        conn.execute(
            "UPDATE plan_usage SET launch_id = NULL WHERE launch_id IN"
            " (SELECT launch_id FROM launch_conversation WHERE conversation_id = ?)",
            (conversation_id,),
        )
    return removed


def prune_usage(conn: sqlite3.Connection, conversation_id: str, *, max_age_days: int) -> int:
    """Retention for a conversation's daily amounts: by age only (they hold no text, so the
    message count does not apply). Returns how many rows went. Its samples stay: each is the
    base of its session's next amount (U9), and pruning one would count a late resume's whole
    total again; they go with the conversation, its launch, or the clear."""
    cutoff = (datetime.fromisoformat(now()) - timedelta(days=max_age_days)).isoformat()
    return conn.execute(
        "DELETE FROM usage_daily WHERE conversation_id = ? AND julianday(at) < julianday(?)",
        (conversation_id, cutoff),
    ).rowcount


def prune_unbound_usage(conn: sqlite3.Connection, workspace: str, *, max_age_days: int) -> int:
    """The same age limit for a project's daily amounts no conversation was bound to (their
    samples stay, as above)."""
    cutoff = (datetime.fromisoformat(now()) - timedelta(days=max_age_days)).isoformat()
    return conn.execute(
        "DELETE FROM usage_daily WHERE conversation_id IS NULL AND workspace = ?"
        " AND julianday(at) < julianday(?)",
        (workspace, cutoff),
    ).rowcount


def usage_workspaces(conn: sqlite3.Connection) -> list[str]:
    """Every project with usage rows (the retention sweep reaches projects with none left in
    ``conversation``, too)."""
    return [r[0] for r in conn.execute("SELECT DISTINCT workspace FROM usage_daily")]


# --- 008: the usage page's batched reads (research U5; never one query per conversation) ------


def _in(values: Sequence[str]) -> str:
    """Only "?" placeholders, one per value: every value is a parameter."""
    return ",".join("?" * len(values))


def usage_daily_rows(
    conn: sqlite3.Connection,
    workspaces: Sequence[str],
    *,
    since: date | None,
    member: str | None,
) -> list[sqlite3.Row]:
    """The daily amounts of these projects from ``since`` (None: all), of one member when
    given, each with its conversation's title."""
    if not workspaces:
        return []
    where, params = [f"d.workspace IN ({_in(workspaces)})"], list[object](workspaces)
    if since is not None:
        where.append("d.day >= ?")
        params.append(since.isoformat())
    if member is not None:
        where.append("d.member = ?")
        params.append(member)
    query = (
        "SELECT d.day, d.model, d.workspace, d.member, d.conversation_id, d.cost_usd,"  # noqa: S608
        " d.lines_added, d.lines_removed, d.duration_ms, c.title FROM usage_daily d"
        f" LEFT JOIN conversation c ON c.id = d.conversation_id WHERE {' AND '.join(where)}"
    )
    return conn.execute(query, params).fetchall()


def latest_conversation_samples(
    conn: sqlite3.Connection,
    workspaces: Sequence[str],
    *,
    member: str | None,
    model: str | None,
) -> dict[str, UsageSample]:
    """The newest kept reading of each conversation of these projects (over all its sessions),
    of one model when given: a conversation with none of that model is absent."""
    if not workspaces:
        return {}
    where, params = [f"c.workspace IN ({_in(workspaces)})"], list[object](workspaces)
    if member is not None:
        where.append("c.member = ?")
        params.append(member)
    if model is not None:
        where.append("s.model = ?")
        params.append(model)
    query = (
        "SELECT * FROM (SELECT s.*, ROW_NUMBER() OVER (PARTITION BY s.conversation_id"  # noqa: S608
        " ORDER BY julianday(s.at) DESC, s.session_id) AS pick FROM usage_sample s"
        f" JOIN conversation c ON c.id = s.conversation_id WHERE {' AND '.join(where)})"
        " WHERE pick = 1"
    )
    return {r["conversation_id"]: _usage_sample(r) for r in conn.execute(query, params)}


def stop_counts(
    conn: sqlite3.Connection,
    workspaces: Sequence[str],
    *,
    member: str | None,
    since: datetime | None,
) -> dict[str, int]:
    """Turns Rubban saw per conversation of these projects: its Stop observations since
    ``since`` (None: all), selected as its timeline selects them. Times are compared as
    instants, never as text."""
    if not workspaces:
        return {}
    where, params = [f"c.workspace IN ({_in(workspaces)})"], list[object](workspaces)
    if member is not None:
        where.append("c.member = ?")
        params.append(member)
    if since is not None:
        where.append("julianday(o.received_at) >= julianday(?)")
        params.append(since.isoformat())
    query = (
        "SELECT lc.conversation_id AS cid, COUNT(DISTINCT o.received_at) AS n"  # noqa: S608
        " FROM conversation c JOIN launch_conversation lc ON lc.conversation_id = c.id"
        " JOIN observation o ON o.launch_id = lc.launch_id AND o.source = 'hook:Stop'"
        " AND (o.claude_session_id = lc.claude_session_id OR (o.claude_session_id IS NULL"
        " AND o.received_at >= lc.from_at AND (lc.to_at IS NULL OR o.received_at <= lc.to_at)))"
        f" WHERE {' AND '.join(where)} GROUP BY lc.conversation_id"
    )
    return {r["cid"]: r["n"] for r in conn.execute(query, params)}


def active_conversations(
    conn: sqlite3.Connection,
    workspaces: Sequence[str],
    *,
    member: str | None,
    since: datetime | None,
) -> list[tuple[str, str | None]]:
    """(id, title) of each conversation of these projects a launch worked in since ``since``
    (None: ever): still current, or ended at or after it."""
    if not workspaces:
        return []
    where, params = [f"c.workspace IN ({_in(workspaces)})"], list[object](workspaces)
    if member is not None:
        where.append("c.member = ?")
        params.append(member)
    if since is not None:
        where.append("(lc.to_at IS NULL OR julianday(lc.to_at) >= julianday(?))")
        params.append(since.isoformat())
    query = (
        "SELECT DISTINCT c.id, c.title FROM conversation c JOIN launch_conversation lc"  # noqa: S608
        f" ON lc.conversation_id = c.id WHERE {' AND '.join(where)}"
    )
    return [(r["id"], r["title"]) for r in conn.execute(query, params)]


# --- 007: settings record, file versions, notes and marks (data-model.md; research W1, W9.6) ---

MAX_VERSIONS = 20  # per (conversation, rel); only versions with no notes or mark are evicted
MAX_UNSENT = 20  # unsent notes per (conversation, rel)


class NoteError(RuntimeError):
    """A refused note change (``too_many_notes``, ``note_sent``); language-neutral."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class SettingsChange:
    workspace: str
    key: str
    value: object  # decoded JSON
    user_id: str | None
    at: str
    source: str | None = None  # "board" | "cli"; None: recorded before v21, not known


# 012 (data-model.md, FR-028): what managing projects and agents records. A member's change
# carries ``{"member": <name>, ...}`` (a rename rewrites it, research R1); ``member.rename``
# carries ``{"old": ..., "new": ...}`` and is the one record a rename leaves as it was.
LIFECYCLE_SETTINGS = frozenset(
    {"member.add", "member.rename", "member.archive", "member.restore", "member.remove",
     "member.relocate", "member.edit", "lead.folder", "lead.inherit", "lead.enabled",
     "lead.model", "lead.remote_control", "lead.detected", "tickets.prefix", "project.create",
     "project.archive", "project.restore", "project.remove", "scan_folder.add", "scan_folder.rm"}
)  # fmt: skip
_LIFECYCLE_GROUPS = ("member.", "lead.", "project.", "scan_folder.")
SETTING_SOURCES = ("board", "cli")


def add_settings_change(
    conn: sqlite3.Connection,
    workspace: str,
    key: str,
    value: object,
    user_id: str | None,
    *,
    at: str | None = None,
    source: Literal["board", "cli"] = "board",
) -> None:
    """Record one change with who, when and where from. ``unknown_setting`` for a lifecycle key
    (``member.*``, ``lead.*``, ``project.*``, ``scan_folder.*``) not in LIFECYCLE_SETTINGS."""
    if key.startswith(_LIFECYCLE_GROUPS) and key not in LIFECYCLE_SETTINGS:
        raise ValueError("unknown_setting")
    if source not in SETTING_SOURCES:
        raise ValueError("bad_source")
    conn.execute(
        "INSERT INTO settings_change (id, workspace, key, value, user_id, at, source)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (new_id(), workspace, key, json.dumps(value), user_id, at or now(), source),
    )


def settings_changes(
    conn: sqlite3.Connection, workspace: str, *, limit: int = 20
) -> list[SettingsChange]:
    """The project's newest settings changes first."""
    rows = conn.execute(
        "SELECT * FROM settings_change WHERE workspace = ? ORDER BY at DESC, id DESC LIMIT ?",
        (workspace, limit),
    )
    return [
        SettingsChange(
            r["workspace"], r["key"], json.loads(r["value"]), r["user_id"], r["at"], r["source"]
        )
        for r in rows
    ]


@dataclass(frozen=True)
class FileVersion:
    id: str
    conversation_id: str
    rel: str
    mtime_ns: int
    size: int
    first_seen_at: str
    message_id: str | None


def _file_version(r: sqlite3.Row) -> FileVersion:
    return FileVersion(r["id"], r["conversation_id"], r["rel"], r["mtime_ns"], r["size"],
                       r["first_seen_at"], r["message_id"])  # fmt: skip


_ANNOTATED = (
    "EXISTS (SELECT 1 FROM file_note n WHERE n.version_id = v.id)"
    " OR EXISTS (SELECT 1 FROM file_mark m WHERE m.version_id = v.id)"
)


def record_file_version(
    conn: sqlite3.Connection,
    conversation_id: str,
    rel: str,
    mtime_ns: int,
    size: int,
    *,
    message_id: str | None = None,
    at: str | None = None,
) -> str | None:
    """The version a reply's named file had when seen (W9.7): the existing row when this
    (modified time, size) was seen before, else a new one, then the oldest versions of that
    path beyond MAX_VERSIONS go, never one with notes or a mark and never this one (W9.6).
    None when the conversation is gone."""
    with transaction(conn):
        cur = conn.execute(
            "INSERT OR IGNORE INTO file_version (id, conversation_id, rel, mtime_ns, size,"
            " first_seen_at, message_id) SELECT ?, ?, ?, ?, ?, ?, ?"
            " WHERE EXISTS (SELECT 1 FROM conversation WHERE id = ?)",
            (new_id(), conversation_id, rel, mtime_ns, size, at or now(), message_id,
             conversation_id),
        )  # fmt: skip
        row = conn.execute(
            "SELECT id FROM file_version WHERE conversation_id = ? AND rel = ? AND mtime_ns = ?"
            " AND size = ?",
            (conversation_id, rel, mtime_ns, size),
        ).fetchone()
        if row is None:
            return None
        if cur.rowcount:
            _evict_versions(conn, conversation_id, rel, keep=row["id"])
        elif message_id is not None:
            _renamed_by(conn, row["id"], message_id)
    return row["id"]


def _renamed_by(conn: sqlite3.Connection, version_id: str, message_id: str) -> None:
    """A version seen again in a newer reply is that reply's now, so retention keeps it while
    any reply naming it is kept (an older reply served later never takes it back)."""
    conn.execute(
        "UPDATE file_version SET message_id = ? WHERE id = ? AND ("
        " message_id IS NULL"
        " OR NOT EXISTS (SELECT 1 FROM room_message r WHERE r.id = file_version.message_id)"
        " OR (SELECT created_at FROM room_message WHERE id = file_version.message_id)"
        " < (SELECT created_at FROM room_message WHERE id = ?))",
        (message_id, version_id, message_id),
    )


def conversation_has_message(
    conn: sqlite3.Connection, conversation_id: str, message_id: str
) -> bool:
    """The message is still in that conversation's record (a Clear or retention takes it)."""
    return (
        conn.execute(
            "SELECT 1 FROM room_message WHERE id = ? AND conversation_id = ?",
            (message_id, conversation_id),
        ).fetchone()
        is not None
    )


def _evict_versions(conn: sqlite3.Connection, conversation_id: str, rel: str, keep: str) -> None:
    total = conn.execute(
        "SELECT COUNT(*) FROM file_version WHERE conversation_id = ? AND rel = ?",
        (conversation_id, rel),
    ).fetchone()[0]
    over = total - MAX_VERSIONS
    if over <= 0:
        return
    conn.execute(
        "DELETE FROM file_version WHERE id IN (SELECT v.id FROM file_version v"  # noqa: S608
        f" WHERE v.conversation_id = ? AND v.rel = ? AND v.id != ? AND NOT ({_ANNOTATED})"
        " ORDER BY v.first_seen_at, v.id LIMIT ?)",
        (conversation_id, rel, keep, over),
    )


def file_versions(
    conn: sqlite3.Connection, conversation_id: str, rel: str | None = None
) -> list[FileVersion]:
    """A conversation's recorded versions (of one path), oldest first within each path."""
    query = "SELECT * FROM file_version WHERE conversation_id = ?"
    params: list[object] = [conversation_id]
    if rel is not None:
        query += " AND rel = ?"
        params.append(rel)
    rows = conn.execute(query + " ORDER BY rel, first_seen_at, id", params)
    return [_file_version(r) for r in rows]


def get_file_version(conn: sqlite3.Connection, version_id: str) -> FileVersion | None:
    r = conn.execute("SELECT * FROM file_version WHERE id = ?", (version_id,)).fetchone()
    return _file_version(r) if r else None


@dataclass(frozen=True)
class FileNote:
    id: str
    conversation_id: str
    rel: str
    version_id: str
    state: str  # unsent | sending | sent
    kind: str
    x_pct: float
    y_pct: float
    t_ms: int | None
    page: int | None
    text: str
    author: str
    created_at: str
    sent_at: str | None


def _file_note(r: sqlite3.Row) -> FileNote:
    return FileNote(
        r["id"], r["conversation_id"], r["rel"], r["version_id"], r["state"], r["kind"],
        r["x_pct"], r["y_pct"], r["t_ms"], r["page"], r["text"], r["author"], r["created_at"],
        r["sent_at"],
    )  # fmt: skip


def add_file_note(
    conn: sqlite3.Connection,
    *,
    version_id: str,
    kind: str,
    x_pct: float,
    y_pct: float,
    t_ms: int | None,
    page: int | None,
    text: str,
    author: str,
    at: str | None = None,
) -> FileNote:
    """A note on one recorded version, in that version's conversation and path. NoteError
    ``too_many_notes`` once the path holds MAX_UNSENT unsent notes; ``not_found`` without the
    version."""
    with transaction(conn):
        v = get_file_version(conn, version_id)
        if v is None:
            raise NoteError("not_found")
        unsent = conn.execute(
            "SELECT COUNT(*) FROM file_note WHERE conversation_id = ? AND rel = ?"
            " AND state = 'unsent'",
            (v.conversation_id, v.rel),
        ).fetchone()[0]
        if unsent >= MAX_UNSENT:
            raise NoteError("too_many_notes")
        nid = new_id()
        conn.execute(
            "INSERT INTO file_note (id, conversation_id, rel, version_id, kind, x_pct, y_pct,"
            " t_ms, page, text, author, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (nid, v.conversation_id, v.rel, v.id, kind, x_pct, y_pct, t_ms, page, text, author,
             at or now()),
        )  # fmt: skip
    note = get_file_note(conn, nid)
    assert note is not None
    return note


def get_file_note(conn: sqlite3.Connection, note_id: str) -> FileNote | None:
    r = conn.execute("SELECT * FROM file_note WHERE id = ?", (note_id,)).fetchone()
    return _file_note(r) if r else None


def file_notes(
    conn: sqlite3.Connection,
    conversation_id: str,
    *,
    rel: str | None = None,
    version_id: str | None = None,
) -> list[FileNote]:
    """A conversation's notes (on one path, or one version), in the order they were placed."""
    query, params = "SELECT * FROM file_note WHERE conversation_id = ?", [conversation_id]
    if rel is not None:
        query += " AND rel = ?"
        params.append(rel)
    if version_id is not None:
        query += " AND version_id = ?"
        params.append(version_id)
    return [_file_note(r) for r in conn.execute(query + " ORDER BY created_at, id", params)]


_NOTE_FIELDS = frozenset({"text", "x_pct", "y_pct", "t_ms", "page"})


def update_file_note(conn: sqlite3.Connection, note_id: str, **fields: object) -> FileNote:
    """Change an unsent note. NoteError ``not_found``, or ``note_sent`` once a Send took it."""
    assert fields and fields.keys() <= _NOTE_FIELDS
    sets = ", ".join(f"{k} = ?" for k in fields)
    with transaction(conn):
        cur = conn.execute(
            f"UPDATE file_note SET {sets} WHERE id = ? AND state = 'unsent'",  # noqa: S608 — fixed names
            (*fields.values(), note_id),
        )
        if not cur.rowcount:
            raise NoteError("note_sent" if get_file_note(conn, note_id) else "not_found")
    note = get_file_note(conn, note_id)
    assert note is not None
    return note


def delete_file_note(conn: sqlite3.Connection, note_id: str) -> None:
    """Remove an unsent note, its text gone from every file. NoteError as ``update_file_note``."""
    cur = conn.execute("DELETE FROM file_note WHERE id = ? AND state = 'unsent'", (note_id,))
    if not cur.rowcount:
        raise NoteError("note_sent" if get_file_note(conn, note_id) else "not_found")
    _wipe(conn, cur)


def reserve_file_notes(
    conn: sqlite3.Connection, conversation_id: str, version_id: str
) -> list[FileNote]:
    """Take every unsent note of one version for one Send, in one statement (W9.9): a second
    Send meanwhile finds none."""
    rows = conn.execute(
        "UPDATE file_note SET state = 'sending' WHERE conversation_id = ? AND version_id = ?"
        " AND state = 'unsent' RETURNING *",
        (conversation_id, version_id),
    ).fetchall()
    return sorted((_file_note(r) for r in rows), key=lambda n: (n.created_at, n.id))


def release_file_notes(conn: sqlite3.Connection, ids: Sequence[str]) -> int:
    """A refused or failed Send gives its notes back; a sent note never goes back."""
    cur = conn.execute(
        "UPDATE file_note SET state = 'unsent' WHERE id IN (SELECT value FROM json_each(?))"
        " AND state = 'sending'",
        (_ids(ids),),
    )
    return cur.rowcount


def mark_file_notes_sent(
    conn: sqlite3.Connection, ids: Sequence[str], *, at: str | None = None
) -> int:
    cur = conn.execute(
        "UPDATE file_note SET state = 'sent', sent_at = ? WHERE id IN"
        " (SELECT value FROM json_each(?)) AND state = 'sending'",
        (at or now(), _ids(ids)),
    )
    return cur.rowcount


def release_sending_file_notes(conn: sqlite3.Connection) -> int:
    """At service start: a Send the stopped service left half done gives its notes back."""
    return conn.execute("UPDATE file_note SET state = 'unsent' WHERE state = 'sending'").rowcount


@dataclass(frozen=True)
class FileMark:
    version_id: str
    rel: str
    mark: str  # approved | changes
    user_id: str
    at: str


def set_mark(
    conn: sqlite3.Connection,
    conversation_id: str,
    version_id: str,
    mark: str | None,
    user_id: str,
) -> FileMark | None:
    """Approved or Needs changes on one version (None removes it). NoteError ``not_found``
    unless the version is this conversation's."""
    with transaction(conn):
        v = get_file_version(conn, version_id)
        if v is None or v.conversation_id != conversation_id:
            raise NoteError("not_found")
        if mark is None:
            conn.execute(
                "DELETE FROM file_mark WHERE conversation_id = ? AND version_id = ?",
                (conversation_id, version_id),
            )
            return None
        at = now()
        conn.execute(
            "INSERT INTO file_mark (conversation_id, rel, version_id, mark, user_id, at)"
            " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (conversation_id, version_id) DO UPDATE"
            " SET mark = excluded.mark, user_id = excluded.user_id, at = excluded.at",
            (conversation_id, v.rel, version_id, mark, user_id, at),
        )
    return FileMark(version_id, v.rel, mark, user_id, at)


def file_marks(conn: sqlite3.Connection, conversation_id: str) -> dict[str, FileMark]:
    rows = conn.execute("SELECT * FROM file_mark WHERE conversation_id = ?", (conversation_id,))
    return {
        r["version_id"]: FileMark(r["version_id"], r["rel"], r["mark"], r["user_id"], r["at"])
        for r in rows
    }


def clear_workbench(conn: sqlite3.Connection, conversation_id: str) -> int:
    """Clear (FR-035) takes a conversation's notes, marks and versions with its record."""
    with transaction(conn):
        cur = conn.execute("DELETE FROM file_note WHERE conversation_id = ?", (conversation_id,))
        removed = cur.rowcount
        conn.execute("DELETE FROM file_mark WHERE conversation_id = ?", (conversation_id,))
        conn.execute("DELETE FROM file_version WHERE conversation_id = ?", (conversation_id,))
    _wipe(conn, cur)
    return removed


def copy_folders(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """Every recorded separate copy, as (member folder, slug): where Claude Code keeps a
    copy's own memory is decided by the copy's path (007 W9.1)."""
    rows = conn.execute(
        "SELECT DISTINCT folder, worktree FROM conversation"
        " WHERE folder IS NOT NULL AND worktree IS NOT NULL"
    ).fetchall()
    return [(r["folder"], r["worktree"]) for r in rows]


# --- 009: the rub console's record (FR-006) -----------------------------------------------------


@dataclass(frozen=True)
class ConsoleLine:
    id: str
    at: str
    user_id: str | None
    address: str
    workspace: str | None
    target: str | None
    outcome: Literal["ran", "refused"]
    argv: list[str] | None
    exit_code: int | None
    reason: str | None
    command: str | None


def record_console_line(
    conn: sqlite3.Connection,
    *,
    user_id: str | None,
    address: str,
    workspace: str | None,
    target: str | None = None,
    argv: Sequence[str] | None = None,
    reason: str | None = None,
    command: str | None = None,
) -> str:
    """One console line, never its output. With ``argv`` a run (written before the command
    starts; ``finish_console_line`` adds its exit status), otherwise a refusal with ``reason``,
    which keeps no text of the line but the rub command word."""
    if (argv is None) == (reason is None):
        raise ValueError("a console line is either run (argv) or refused (reason)")
    lid = new_id()
    conn.execute(
        "INSERT INTO console_line (id, at, user_id, address, workspace, target, outcome, argv,"
        " reason, command) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (lid, now(), user_id, address, workspace, target,
         "ran" if argv is not None else "refused",
         json.dumps(list(argv), ensure_ascii=False) if argv is not None else None,
         reason, command),
    )  # fmt: skip
    return lid


def finish_console_line(conn: sqlite3.Connection, line_id: str, exit_code: int) -> None:
    conn.execute(
        "UPDATE console_line SET exit_code = ? WHERE id = ? AND outcome = 'ran'",
        (exit_code, line_id),
    )


def console_lines(conn: sqlite3.Connection, limit: int = 50) -> list[ConsoleLine]:
    """The record, newest first."""
    rows = conn.execute(
        "SELECT * FROM console_line ORDER BY at DESC, id DESC LIMIT ?", (limit,)
    ).fetchall()
    return [_console_line(r) for r in rows]


def _console_line(r: sqlite3.Row) -> ConsoleLine:
    return ConsoleLine(
        id=r["id"], at=r["at"], user_id=r["user_id"], address=r["address"],
        workspace=r["workspace"], target=r["target"], outcome=r["outcome"],
        argv=json.loads(r["argv"]) if r["argv"] is not None else None,
        exit_code=r["exit_code"], reason=r["reason"], command=r["command"],
    )  # fmt: skip


def prune_console_lines(conn: sqlite3.Connection, keep_days: int) -> int:
    """Retention (``[console] keep_days``): lines older than that go. Returns how many."""
    cutoff = (datetime.fromisoformat(now()) - timedelta(days=keep_days)).isoformat()
    return conn.execute(
        "DELETE FROM console_line WHERE julianday(at) < julianday(?)", (cutoff,)
    ).rowcount


# --- tickets (011: conversations as tickets, data-model.md) ----------------------------------

TICKET_EVENT_DETAIL_KEYS = frozenset(
    {"from_ticket", "reply_n", "choice", "request", "conversation",
     "outcome", "outcome_ref", "days", "suggested", "reason"}  # 013: never the note
)  # fmt: skip
REQUEST_EXPIRY = timedelta(minutes=30)


@dataclass(frozen=True)
class Ticket:
    id: str
    workspace: str
    number: int
    title: str
    title_source: str  # "first_message" | "session" | "user" | "migrated"
    title_settled: bool
    title_replies: int
    state: str  # "open" | "closed" | "archived"
    started_agent: str  # "" for the lead
    lead_may_add: bool | None  # None: the project's setting
    bootstrap: bool
    created_at: str
    last_activity_at: str
    closed_at: str | None
    # 013: how it ended, while closed or archived (None while open), and the Lead's current
    # suggestion, while open (None when there is none).
    outcome: str | None = None  # one of OUTCOMES
    outcome_note: str | None = None
    outcome_ticket: str | None = None  # the replacing ticket; None once it is gone
    outcome_days: int | None = None  # the auto-close period (``inactive`` only)
    outcome_source: str | None = None  # "board" | "cli" | "rubban" | "migrated"
    outcome_suggested: bool = False  # the user confirmed a Lead suggestion
    outcome_at: str | None = None
    suggested_outcome: str | None = None  # one of USER_OUTCOMES
    suggested_note: str | None = None
    suggested_ticket: str | None = None
    suggested_at: str | None = None


@dataclass(frozen=True)
class RosterEntry:
    agent: str  # "" for the lead
    added_at: str
    added_by: str  # "start" | "user" | "lead"
    added_how: str  # "started" | "mention" | "choice" | "lead_request" | "migrated"
    user_id: str | None
    removed_at: str | None


@dataclass(frozen=True)
class AgentRequest:
    id: str
    ticket_id: str
    agent: str
    launch_id: str
    state: str  # "pending" | "approved" | "declined" | "expired"
    choice: str | None
    requested_at: str
    decided_at: str | None
    decided_by: str | None


def _ticket(r: sqlite3.Row) -> Ticket:
    return Ticket(
        id=r["id"], workspace=r["workspace"], number=r["number"], title=r["title"],
        title_source=r["title_source"], title_settled=bool(r["title_settled"]),
        title_replies=r["title_replies"], state=r["state"], started_agent=r["started_agent"],
        lead_may_add=None if r["lead_may_add"] is None else bool(r["lead_may_add"]),
        bootstrap=bool(r["bootstrap"]), created_at=r["created_at"],
        last_activity_at=r["last_activity_at"], closed_at=r["closed_at"],
        outcome=r["outcome"], outcome_note=r["outcome_note"],
        outcome_ticket=r["outcome_ticket"], outcome_days=r["outcome_days"],
        outcome_source=r["outcome_source"], outcome_suggested=bool(r["outcome_suggested"]),
        outcome_at=r["outcome_at"], suggested_outcome=r["suggested_outcome"],
        suggested_note=r["suggested_note"], suggested_ticket=r["suggested_ticket"],
        suggested_at=r["suggested_at"],
    )  # fmt: skip


def create_ticket(
    conn: sqlite3.Connection,
    *,
    workspace: str,
    prefix: str,
    started_agent: str,
    user_id: str | None = None,
    source: str = "board",
    bootstrap: bool = False,
    at: str | None = None,
) -> Ticket:
    """A new ticket with the project's next number, its first roster row and its ``created``
    event. Call it inside ``transaction`` with the conversation it starts. ``prefix_taken`` when
    another project has ever numbered tickets under ``prefix`` (FR-003: a reference names one
    ticket, for good)."""
    at = at or now()
    conn.execute(
        "INSERT OR IGNORE INTO ticket_prefix (prefix, workspace, first_used_at) VALUES (?, ?, ?)",
        (prefix, workspace, at),
    )
    owner = conn.execute("SELECT workspace FROM ticket_prefix WHERE prefix = ?", (prefix,))
    if owner.fetchone()["workspace"] != workspace:
        raise ConversationError("prefix_taken")
    conn.execute(
        "INSERT OR IGNORE INTO ticket_counter (workspace, next_number) VALUES (?, 1)",
        (workspace,),
    )
    number = int(
        conn.execute(
            "UPDATE ticket_counter SET next_number = next_number + 1 WHERE workspace = ?"
            " RETURNING next_number - 1",
            (workspace,),
        ).fetchone()[0]
    )
    tid = new_id()
    conn.execute(
        "INSERT INTO ticket (id, workspace, number, started_agent, bootstrap, created_at,"
        " last_activity_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (tid, workspace, number, started_agent, int(bootstrap), at, at),
    )
    conn.execute(
        "INSERT INTO ticket_agent (ticket_id, agent, added_at, added_by, added_how, user_id)"
        " VALUES (?, ?, ?, 'start', 'started', ?)",
        (tid, started_agent, at, user_id),
    )
    add_ticket_event(conn, tid, "created", source, agent=started_agent, user_id=user_id, at=at)
    ticket = get_ticket(conn, tid)
    assert ticket is not None
    return ticket


def get_ticket(conn: sqlite3.Connection, ticket_id: str) -> Ticket | None:
    r = conn.execute("SELECT * FROM ticket WHERE id = ?", (ticket_id,)).fetchone()
    return _ticket(r) if r else None


def require_ticket(conn: sqlite3.Connection, ticket_id: str) -> Ticket:
    t = get_ticket(conn, ticket_id)
    if t is None:
        raise ConversationError("not_found", ticket_id)
    return t


def ticket_by_number(conn: sqlite3.Connection, workspace: str, number: int) -> Ticket | None:
    r = conn.execute(
        "SELECT * FROM ticket WHERE workspace = ? AND number = ?", (workspace, number)
    ).fetchone()
    return _ticket(r) if r else None


def prefix_owner(conn: sqlite3.Connection, prefix: str) -> str | None:
    """The project that has numbered tickets under ``prefix``, now or before (FR-003)."""
    r = conn.execute("SELECT workspace FROM ticket_prefix WHERE prefix = ?", (prefix.upper(),))
    row = r.fetchone()
    return row["workspace"] if row else None


def reserve_prefix(conn: sqlite3.Connection, workspace: str, prefix: str) -> None:
    """Record a project's (new) prefix for good; ``prefix_taken`` when another project has it."""
    conn.execute(
        "INSERT OR IGNORE INTO ticket_prefix (prefix, workspace, first_used_at) VALUES (?, ?, ?)",
        (prefix, workspace, now()),
    )
    if prefix_owner(conn, prefix) != workspace:
        raise ConversationError("prefix_taken")


# Nothing was ever written in it, by the user, a session or in the terminal: no message or reply
# row, none pruned, no prompt or turn end its sessions reported (a prompt typed in the terminal
# while the service was down leaves no reply row, but its hook was seen), no usage that cost
# anything (a session reports a zero sample as it starts, used or not), no user title and no
# roster change.
_UNUSED = (
    "t.title_source != 'user' AND NOT EXISTS (SELECT 1 FROM conversation c"
    " WHERE c.ticket_id = t.id AND (c.pruned_at IS NOT NULL OR EXISTS (SELECT 1 FROM"
    " room_message m WHERE m.conversation_id = c.id) OR EXISTS (SELECT 1 FROM usage_sample u"
    " WHERE u.conversation_id = c.id AND u.cost_usd > 0) OR EXISTS (SELECT 1 FROM"
    " launch_conversation lc JOIN observation o ON o.launch_id = lc.launch_id"
    " WHERE lc.conversation_id = c.id"
    " AND o.source IN ('hook:UserPromptSubmit', 'hook:Stop')))) AND NOT EXISTS (SELECT 1 FROM"
    " ticket_event e WHERE e.ticket_id = t.id AND e.kind NOT IN ('created'))"
)
_UNUSED_BOOTSTRAP = f"t.bootstrap = 1 AND {_UNUSED}"


def unused_bootstrap(conn: sqlite3.Connection, ticket_id: str) -> bool:
    """The ticket ``rub up`` started for the lead, never used: not listed (``list_tickets``)."""
    q = f"SELECT 1 FROM ticket t WHERE t.id = ? AND {_UNUSED_BOOTSTRAP}"  # noqa: S608 - fixed
    return conn.execute(q, (ticket_id,)).fetchone() is not None


def list_tickets(
    conn: sqlite3.Connection,
    workspace: str,
    *,
    states: Sequence[str] = ("open",),
    limit: int = 50,
    before: str | None = None,
    outcome: str | None = None,
) -> list[Ticket]:
    """Newest activity first. An unused bootstrap ticket (011 research R9) is not listed.
    ``before`` is a ``ticket_cursor``: the page after that ticket, so tickets sharing a time
    (migrated ones all do) are never skipped at a page boundary. A bad one is ``bad_cursor``.
    013: ``outcome`` keeps the closed and archived ones (of ``states``, or both when ``states``
    names only open) that ended so."""
    if outcome is not None:
        states = tuple(s for s in states if s != "open") or ("closed", "archived")
    marks = ", ".join("?" for _ in states)
    args: list[object] = [workspace, *states]
    page = ""
    if outcome is not None:
        page += " AND t.outcome = ?"
        args.append(outcome)
    if before is not None:
        at, number = _parse_page_cursor(before)
        if not number.isdigit():
            raise ValueError("bad_cursor")
        page += " AND (t.last_activity_at, t.number) < (?, ?)"
        args += [at, int(number)]
    rows = conn.execute(
        f"SELECT t.* FROM ticket t WHERE t.workspace = ? AND t.state IN ({marks}){page}"  # noqa: S608 - fixed fragments only
        f" AND NOT ({_UNUSED_BOOTSTRAP}) ORDER BY t.last_activity_at DESC, t.number DESC"
        " LIMIT ?",
        (*args, limit),
    ).fetchall()
    return [_ticket(r) for r in rows]


def ticket_cursor(t: Ticket) -> str:
    """Where the next page of ``list_tickets`` starts: after this ticket."""
    return _page_cursor(t.last_activity_at, str(t.number))


def touch_ticket(conn: sqlite3.Connection, ticket_id: str, at: str | None = None) -> None:
    conn.execute(
        "UPDATE ticket SET last_activity_at = MAX(last_activity_at, ?) WHERE id = ?",
        (at or now(), ticket_id),
    )


def add_ticket_event(
    conn: sqlite3.Connection,
    ticket_id: str,
    kind: str,
    source: str,
    *,
    agent: str | None = None,
    user_id: str | None = None,
    detail: Mapping[str, object] | None = None,
    at: str | None = None,
) -> str:
    """What happened to a ticket and who asked; ``detail`` keeps only allow-listed scalars,
    never text from a conversation (Constitution VI)."""
    kept = {
        k: v
        for k, v in (detail or {}).items()
        if k in TICKET_EVENT_DETAIL_KEYS and (v is None or isinstance(v, (str, int, bool)))
    }
    eid = new_id()
    conn.execute(
        "INSERT INTO ticket_event (id, ticket_id, at, kind, agent, user_id, source, detail)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (eid, ticket_id, at or now(), kind, agent, user_id, source,
         json.dumps(kept, ensure_ascii=False, sort_keys=True)),
    )  # fmt: skip
    return eid


def ticket_events(conn: sqlite3.Connection, ticket_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM ticket_event WHERE ticket_id = ? ORDER BY at, rowid", (ticket_id,)
    ).fetchall()


def roster(
    conn: sqlite3.Connection, ticket_id: str, *, with_removed: bool = False
) -> list[RosterEntry]:
    """The agents taking part, in the order they joined (the agent it started on first)."""
    removed = "" if with_removed else " AND removed_at IS NULL"
    rows = conn.execute(
        f"SELECT * FROM ticket_agent WHERE ticket_id = ?{removed}"  # noqa: S608 - fixed fragment
        " ORDER BY added_by != 'start', added_at, agent",
        (ticket_id,),
    ).fetchall()
    return [
        RosterEntry(
            r["agent"], r["added_at"], r["added_by"], r["added_how"], r["user_id"], r["removed_at"]
        )
        for r in rows
    ]


def in_roster(conn: sqlite3.Connection, ticket_id: str, agent: str) -> bool:
    r = conn.execute(
        "SELECT 1 FROM ticket_agent WHERE ticket_id = ? AND agent = ? AND removed_at IS NULL",
        (ticket_id, agent),
    ).fetchone()
    return r is not None


def add_to_roster(
    conn: sqlite3.Connection,
    ticket_id: str,
    agent: str,
    *,
    added_by: str,
    added_how: str,
    source: str,
    user_id: str | None = None,
) -> bool:
    """Add an agent (or bring a removed one back). False when it was already there."""
    if in_roster(conn, ticket_id, agent):
        return False
    at = now()
    conn.execute(
        "INSERT INTO ticket_agent (ticket_id, agent, added_at, added_by, added_how, user_id)"
        " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (ticket_id, agent) DO UPDATE SET"
        " added_at = excluded.added_at, added_by = excluded.added_by,"
        " added_how = excluded.added_how, user_id = excluded.user_id, removed_at = NULL",
        (ticket_id, agent, at, added_by, added_how, user_id),
    )
    add_ticket_event(conn, ticket_id, "agent_added", source, agent=agent, user_id=user_id, at=at)
    touch_ticket(conn, ticket_id, at)
    return True


def remove_from_roster(
    conn: sqlite3.Connection, ticket_id: str, agent: str, *, source: str, user_id: str | None
) -> bool:
    """Take an agent out (its threads' records stay). The agent the ticket started on stays."""
    t = require_ticket(conn, ticket_id)
    if agent == t.started_agent:
        raise ConversationError("starting_agent", ticket_id)
    cur = conn.execute(
        "UPDATE ticket_agent SET removed_at = ? WHERE ticket_id = ? AND agent = ?"
        " AND removed_at IS NULL",
        (now(), ticket_id, agent),
    )
    if cur.rowcount:
        add_ticket_event(conn, ticket_id, "agent_removed", source, agent=agent, user_id=user_id)
    return cur.rowcount == 1


def ticket_conversations(conn: sqlite3.Connection, ticket_id: str) -> list[Conversation]:
    """Every thread of a ticket, oldest first."""
    rows = conn.execute(
        "SELECT * FROM conversation WHERE ticket_id = ? ORDER BY created_at, id", (ticket_id,)
    ).fetchall()
    return [_conversation(r) for r in rows]


def latest_thread(conn: sqlite3.Connection, ticket_id: str, agent: str) -> Conversation | None:
    """An agent's newest thread in a ticket (the one its roster row shows)."""
    r = conn.execute(
        "SELECT * FROM conversation WHERE ticket_id = ? AND member IS ?"
        " ORDER BY created_at DESC, id DESC LIMIT 1",
        (ticket_id, agent or None),
    ).fetchone()
    return _conversation(r) if r else None


def thread_by_ref(conn: sqlite3.Connection, ticket_id: str, thread_ref: str) -> Conversation | None:
    r = conn.execute(
        "SELECT * FROM conversation WHERE ticket_id = ? AND thread_ref = ?",
        (ticket_id, thread_ref),
    ).fetchone()
    return _conversation(r) if r else None


def thread_refs(conn: sqlite3.Connection, ticket_id: str) -> list[str]:
    rows = conn.execute("SELECT thread_ref FROM conversation WHERE ticket_id = ?", (ticket_id,))
    return [r["thread_ref"] for r in rows]


def running_threads(
    conn: sqlite3.Connection, workspace: str, member: str | None
) -> list[Conversation]:
    """An agent's running conversations across every ticket of the project (busy elsewhere)."""
    rows = conn.execute(
        "SELECT c.* FROM conversation c JOIN folder_claim f ON f.conversation_id = c.id"
        " WHERE c.workspace = ? AND c.member IS ? ORDER BY f.claimed_at",
        (workspace, member),
    ).fetchall()
    return [_conversation(r) for r in rows]


def set_ticket_title(
    conn: sqlite3.Connection,
    ticket_id: str,
    title: str,
    source: str,
    *,
    user_id: str | None = None,
    event_source: str = "board",
) -> None:
    """One title for the ticket and every thread of it, changed together (FR-034). A user's
    title settles it (FR-033)."""
    settled = 1 if source in ("user", "migrated") else None
    conn.execute(
        "UPDATE ticket SET title = ?, title_source = ?,"
        " title_settled = COALESCE(?, title_settled) WHERE id = ?",
        (title, source, settled, ticket_id),
    )
    conn.execute(
        "UPDATE conversation SET title = ?, title_source = ? WHERE ticket_id = ?",
        (title, "user" if source == "user" else "first_message", ticket_id),
    )
    if source == "user":
        add_ticket_event(conn, ticket_id, "renamed", event_source, user_id=user_id)


def record_title_reply(conn: sqlite3.Connection, ticket_id: str, proposal: str | None) -> bool:
    """One recorded reply of the ticket's starting thread (FR-031 to FR-033): a proposal is taken
    after replies 1 to 3; the title then settles. Nothing changes once settled or user-titled.
    True when the title changed."""
    t = require_ticket(conn, ticket_id)
    if t.title_settled or t.title_source == "user" or t.title_replies >= 3:
        return False
    n = t.title_replies + 1
    conn.execute("UPDATE ticket SET title_replies = ? WHERE id = ?", (n, ticket_id))
    changed = proposal is not None and proposal != t.title
    if proposal is not None:
        add_ticket_event(conn, ticket_id, "title_proposed", "hook:Stop", detail={"reply_n": n})
        if changed:
            set_ticket_title(conn, ticket_id, proposal, "session")
    if n >= 3:
        conn.execute("UPDATE ticket SET title_settled = 1 WHERE id = ?", (ticket_id,))
        add_ticket_event(conn, ticket_id, "title_settled", "hook:Stop", detail={"reply_n": n})
    return changed


def set_ticket_state(
    conn: sqlite3.Connection,
    ticket_id: str,
    state: str,
    *,
    source: str,
    user_id: str | None,
    outcome_follows: bool = False,
    suggestion_taken: bool = False,
) -> bool:
    """open / closed / archived (data-model.md transitions). False when it already was.
    013: leaving ``open`` gives a ticket with no outcome ``not_recorded`` (never a guess) unless
    the caller sets one in the same transaction (``outcome_follows``), and ends any current
    suggestion (``taken`` or ``closed``); reopening clears the outcome, kept in history."""
    t = require_ticket(conn, ticket_id)
    if t.state == state:
        return False
    allowed = {("open", "closed"), ("closed", "open"), ("closed", "archived"),
               ("archived", "closed"), ("open", "archived"), ("archived", "open")}  # fmt: skip
    if (t.state, state) not in allowed:
        raise ConversationError("bad_state", ticket_id)
    at = now()
    with transaction(conn):
        conn.execute(
            "UPDATE ticket SET state = ?, closed_at = CASE WHEN ? = 'open' THEN NULL"
            " ELSE COALESCE(closed_at, ?) END WHERE id = ?",
            (state, state, at, ticket_id),
        )
        kind = {"open": "reopened" if t.state == "closed" else "unarchived", "closed": "closed",
                "archived": "archived"}[state]  # fmt: skip
        add_ticket_event(conn, ticket_id, kind, source, user_id=user_id, at=at)
        if t.state == "open":
            dismiss_suggestion(conn, ticket_id, reason="taken" if suggestion_taken else "closed",
                               source=source, user_id=user_id)  # fmt: skip
            _end_agent_requests(conn, ticket_id, at, source, user_id)  # nothing can join it now
            if t.outcome is None and not outcome_follows:
                conn.execute(
                    "UPDATE ticket SET outcome = 'not_recorded', outcome_source = ?,"
                    " outcome_at = ? WHERE id = ?",
                    (_outcome_source(source), at, ticket_id),
                )
                add_ticket_event(conn, ticket_id, "outcome_set", source, user_id=user_id,
                                 detail={"outcome": "not_recorded"}, at=at)  # fmt: skip
        elif state == "open":
            conn.execute(f"UPDATE ticket SET {_NO_OUTCOME} WHERE id = ?", (ticket_id,))  # noqa: S608 - fixed fragment
            add_ticket_event(conn, ticket_id, "outcome_cleared", source, user_id=user_id,
                             detail={"outcome": t.outcome}, at=at)  # fmt: skip
    return True


# --- 013: how a conversation ended (plan.md "Data") -------------------------------------------

OUTCOMES = ("done", "dropped", "replaced", "inactive", "not_recorded")
USER_OUTCOMES = ("done", "dropped", "replaced")  # what a person (or the Lead) may choose
OUTCOME_SOURCES = ("board", "cli", "rubban")  # who sets one now ("migrated": before 013)
OUTCOME_NOTE_MAX = 500
_NO_OUTCOME = (
    "outcome = NULL, outcome_note = NULL, outcome_ticket = NULL, outcome_days = NULL,"
    " outcome_source = NULL, outcome_suggested = 0, outcome_at = NULL"
)
_NO_SUGGESTION = (
    "suggested_outcome = NULL, suggested_note = NULL, suggested_ticket = NULL, suggested_at = NULL"
)


def _outcome_source(source: str) -> str:
    """An outcome's source for an event's: the board, Rubban, else the CLI."""
    return source if source in OUTCOME_SOURCES else "cli"


def check_outcome(
    conn: sqlite3.Connection,
    t: Ticket,
    outcome: str,
    *,
    note: str | None = None,
    replaced_by: str | None = None,
    source: str = "board",
) -> None:
    """The rules every outcome (set or suggested) meets, checked before anything changes:
    a person or the Lead chooses only ``done``, ``dropped`` or ``replaced``, Rubban only
    ``inactive`` (``bad_outcome``); a note of at most OUTCOME_NOTE_MAX characters
    (``note_too_long``); ``replaced`` names another ticket of the same project and the others
    name none (``replaced_by_invalid``)."""
    allowed = ("inactive",) if source == "rubban" else USER_OUTCOMES
    if outcome not in allowed:
        raise ConversationError("bad_outcome", t.id)
    if note is not None and len(note) > OUTCOME_NOTE_MAX:
        raise ConversationError("note_too_long", t.id)
    if outcome != "replaced":
        if replaced_by is not None:
            raise ConversationError("replaced_by_invalid", t.id)
        return
    other = get_ticket(conn, replaced_by) if replaced_by else None
    if other is None or other.id == t.id or other.workspace != t.workspace:
        raise ConversationError("replaced_by_invalid", t.id)


def set_outcome(
    conn: sqlite3.Connection,
    ticket_id: str,
    outcome: str,
    *,
    note: str | None = None,
    replaced_by: str | None = None,
    days: int | None = None,
    source: str,
    user_id: str | None = None,
    suggested: bool = False,
) -> None:
    """Set or change how a closed or archived ticket ended (``not_closed`` while open), with
    ``check_outcome``'s rules. Every change is an ``outcome_set`` event with its source; the
    note stays on the row only (Constitution VI). An empty note is no note."""
    t = require_ticket(conn, ticket_id)
    if t.state == "open":
        raise ConversationError("not_closed", ticket_id)
    note = note or None
    check_outcome(conn, t, outcome, note=note, replaced_by=replaced_by, source=source)
    days = days if outcome == "inactive" else None
    at = now()
    with transaction(conn):
        conn.execute(
            "UPDATE ticket SET outcome = ?, outcome_note = ?, outcome_ticket = ?,"
            " outcome_days = ?, outcome_source = ?, outcome_suggested = ?, outcome_at = ?"
            " WHERE id = ?",
            (outcome, note, replaced_by, days, _outcome_source(source), int(suggested), at,
             ticket_id),
        )  # fmt: skip
        add_ticket_event(conn, ticket_id, "outcome_set", source, user_id=user_id, at=at,
                         detail={"outcome": outcome, "outcome_ref": replaced_by, "days": days,
                                 "suggested": suggested})  # fmt: skip


def suggest_close(
    conn: sqlite3.Connection,
    ticket_id: str,
    outcome: str,
    *,
    note: str | None = None,
    replaced_by: str | None = None,
) -> None:
    """The Lead suggests closing an open ticket (``not_open`` otherwise) with an outcome, under
    ``check_outcome``'s rules; it replaces any current suggestion (kept in history as
    ``replaced``) and changes nothing else (the user closes). The event keeps the outcome, never
    the note."""
    t = require_ticket(conn, ticket_id)
    if t.state != "open":
        raise ConversationError("not_open", ticket_id)
    note = note or None
    check_outcome(conn, t, outcome, note=note, replaced_by=replaced_by, source="lead")
    at = now()
    with transaction(conn):
        dismiss_suggestion(conn, ticket_id, reason="replaced", source="lead")
        conn.execute(
            "UPDATE ticket SET suggested_outcome = ?, suggested_note = ?, suggested_ticket = ?,"
            " suggested_at = ? WHERE id = ?",
            (outcome, note, replaced_by, at, ticket_id),
        )
        add_ticket_event(conn, ticket_id, "close_suggested", "lead", agent="", at=at,
                         detail={"outcome": outcome, "outcome_ref": replaced_by})  # fmt: skip


def dismiss_suggestion(
    conn: sqlite3.Connection,
    ticket_id: str,
    *,
    reason: str,
    source: str,
    user_id: str | None = None,
) -> bool:
    """End the current suggestion, kept in history: ``dismissed`` by the user, ``user_wrote``
    to the conversation again, ``replaced`` by a newer one, ``taken`` when the user closed as
    suggested, or the ticket ``closed`` otherwise. False when there was none."""
    t = require_ticket(conn, ticket_id)
    if t.suggested_outcome is None:
        return False
    with transaction(conn):
        conn.execute(f"UPDATE ticket SET {_NO_SUGGESTION} WHERE id = ?", (ticket_id,))  # noqa: S608 - fixed fragment
        add_ticket_event(conn, ticket_id, "suggestion_dismissed", source, user_id=user_id,
                         detail={"reason": reason, "outcome": t.suggested_outcome})  # fmt: skip
    return True


def ticket_outcome(conn: sqlite3.Connection, ticket_id: str) -> tuple[str | None, int | None]:
    """How a ticket ended (None while open) and its auto-close period, read alone for a
    conversation list item."""
    r = conn.execute(
        "SELECT outcome, outcome_days FROM ticket WHERE id = ?", (ticket_id,)
    ).fetchone()
    return (r["outcome"], r["outcome_days"]) if r is not None else (None, None)


def replacing(conn: sqlite3.Connection, ticket_id: str) -> list[Ticket]:
    """The tickets whose outcome is ``replaced`` by this one, oldest number first."""
    rows = conn.execute(
        "SELECT * FROM ticket WHERE outcome = 'replaced' AND outcome_ticket = ? ORDER BY number",
        (ticket_id,),
    ).fetchall()
    return [_ticket(r) for r in rows]


def clear_ticket_notes(conn: sqlite3.Connection, ticket_id: str) -> None:
    """Clearing a ticket's records (011 FR-041) clears its outcome note and suggested note too;
    the outcome itself stays while the ticket is listed."""
    conn.execute(
        "UPDATE ticket SET outcome_note = NULL, suggested_note = NULL WHERE id = ?", (ticket_id,)
    )


# Open, idle, and nothing in it that could still be working or waiting: no conversation stored
# as running, holding a folder or current in an unended launch (a running, unknown or stale
# thread blocks it, Constitution V), no pending agent request and no current suggestion (one
# naming a replacing ticket that is gone can't be taken, so it doesn't count).
# Activity is the later of its last activity and its last reopening.
_AUTO_CLOSE = f"""
SELECT t.id FROM ticket t
WHERE t.workspace = ? AND t.state = 'open'
AND (t.suggested_outcome IS NULL
     OR (t.suggested_outcome = 'replaced' AND t.suggested_ticket IS NULL))
AND julianday(MAX(t.last_activity_at, COALESCE((SELECT MAX(e.at) FROM ticket_event e
    WHERE e.ticket_id = t.id AND e.kind IN ('reopened', 'unarchived')), ''))) < julianday(?)
AND NOT ({_UNUSED})
AND NOT EXISTS (SELECT 1 FROM agent_request r WHERE r.ticket_id = t.id AND r.state = 'pending')
AND NOT EXISTS (SELECT 1 FROM conversation c WHERE c.ticket_id = t.id AND (
    c.state = 'running'
    OR EXISTS (SELECT 1 FROM folder_claim fc WHERE fc.conversation_id = c.id)
    OR EXISTS (SELECT 1 FROM launch_conversation lc JOIN launch_record l ON l.id = lc.launch_id
               WHERE lc.conversation_id = c.id AND lc.to_at IS NULL AND l.ended_at IS NULL)))
ORDER BY t.number
"""  # noqa: S608 - fixed fragments only


def auto_close_candidates(
    conn: sqlite3.Connection, workspace: str, days: int, at: str | None = None
) -> list[str]:
    """The project's open tickets auto-close may close now (013 FR-021): idle for ``days``
    with nothing running, unknown, stale or waiting in them. An unused ticket is left to
    ``drop_empty_tickets``."""
    cutoff = (datetime.fromisoformat(at or now()) - timedelta(days=days)).isoformat()
    return [r["id"] for r in conn.execute(_AUTO_CLOSE, (workspace, cutoff)).fetchall()]


EMPTY_GRACE_SECONDS = 60  # a ticket this new may still be starting: never dropped as empty

_EMPTY_TICKETS = f"""
SELECT t.id, t.number FROM ticket t
WHERE t.workspace = ? AND t.last_activity_at < ? AND {_UNUSED}
AND NOT EXISTS (SELECT 1 FROM conversation c WHERE c.ticket_id = t.id AND (
    c.state = 'running'
    OR EXISTS (SELECT 1 FROM pin p WHERE p.conversation_id = c.id)
    OR EXISTS (SELECT 1 FROM plan_version v WHERE v.conversation_id = c.id)
    OR EXISTS (SELECT 1 FROM file_version f WHERE f.conversation_id = c.id)
    OR EXISTS (SELECT 1 FROM attachment a WHERE a.conversation_id = c.id)
    OR EXISTS (SELECT 1 FROM folder_claim fc WHERE fc.conversation_id = c.id)
    OR EXISTS (SELECT 1 FROM launch_conversation lc JOIN launch_record l ON l.id = lc.launch_id
               WHERE lc.conversation_id = c.id AND lc.to_at IS NULL AND l.ended_at IS NULL)))
ORDER BY t.number DESC
"""  # noqa: S608 - fixed fragments only

# What a dropped launch leaves behind, child tables first (foreign keys).
_LAUNCH_ROWS = ("observation", "card_view", "composer_entry", "permission_answer",
                "pending_dialog", "agent_request", "usage_sample", "usage_daily",
                "launch_activation", "launch_conversation")  # fmt: skip
_CONVERSATION_ROWS = ("room_message", "lifecycle_event", "search_doc", "session_lock",
                      "plan_review", "usage_sample", "usage_daily", "launch_activation",
                      "launch_conversation")  # fmt: skip


def drop_empty_tickets(
    conn: sqlite3.Connection, workspace: str, *, grace_seconds: int = EMPTY_GRACE_SECONDS
) -> int:
    """Drop every ticket nothing was ever written in (no message or reply, however typed, no
    title of the user's, no roster change), with nothing pinned, attached or captured and no
    session still working in it: e.g. the lead ``rub up`` starts, stopped before anyone used it.
    Its conversations and their launches go with it, and when it
    held the newest number the counter steps back, so the next ticket takes that number again
    and the numbers stay without gaps. Returns how many tickets went.

    A start creates its ticket, conversation, launch and claim in one transaction, so inside that
    transaction (``grace_seconds=0``) no other start can be half made: a new ticket clears the
    empty ones first and takes the number they leave (``launch.conversation``)."""
    cutoff = (datetime.fromisoformat(now()) - timedelta(seconds=grace_seconds)).isoformat()
    with transaction(conn):  # read and delete together: a message arriving between keeps it
        dropped = conn.execute(_EMPTY_TICKETS, (workspace, cutoff)).fetchall()
        for t in dropped:
            convs = [r["id"] for r in conn.execute(
                "SELECT id FROM conversation WHERE ticket_id = ?", (t["id"],))]  # fmt: skip
            marks = ",".join("?" * len(convs))
            launches = [r["launch_id"] for r in conn.execute(
                f"SELECT DISTINCT launch_id FROM launch_conversation WHERE conversation_id IN ({marks})"  # noqa: S608, E501
                f" AND launch_id NOT IN (SELECT launch_id FROM launch_conversation"
                f" WHERE conversation_id NOT IN ({marks}))", convs + convs)]  # fmt: skip
            lmarks = ",".join("?" * len(launches))
            conn.execute(
                f"UPDATE conversation SET origin_id = NULL WHERE origin_id IN ({marks})",  # noqa: S608
                convs,
            )
            for table in _CONVERSATION_ROWS:
                conn.execute(f"DELETE FROM {table} WHERE conversation_id IN ({marks})", convs)  # noqa: S608
            # The account's plan reading outlives the launch that last reported it (SET NULL).
            conn.execute(f"UPDATE plan_usage SET launch_id = NULL WHERE launch_id IN ({lmarks})",  # noqa: S608
                         launches)  # fmt: skip
            for table in _LAUNCH_ROWS:
                conn.execute(f"DELETE FROM {table} WHERE launch_id IN ({lmarks})", launches)  # noqa: S608
            conn.execute(f"DELETE FROM launch_record WHERE id IN ({lmarks})", launches)  # noqa: S608
            conn.execute("DELETE FROM agent_request WHERE ticket_id = ?", (t["id"],))
            conn.execute(f"DELETE FROM conversation WHERE id IN ({marks})", convs)  # noqa: S608
            conn.execute("DELETE FROM ticket WHERE id = ?", (t["id"],))  # its roster and events
            conn.execute(
                "UPDATE ticket_counter SET next_number = ? WHERE workspace = ? AND next_number = ?",
                (t["number"], workspace, t["number"] + 1),
            )
    if dropped and not conn.in_transaction:  # inside a start, its commit's checkpoint does it
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # gone from every file (see _wipe)
    return len(dropped)


def set_lead_may_add(conn: sqlite3.Connection, ticket_id: str, value: bool | None) -> None:
    conn.execute(
        "UPDATE ticket SET lead_may_add = ? WHERE id = ?",
        (None if value is None else int(value), ticket_id),
    )


# --- agent requests (011 FR-014): the lead asks, the user decides -----------------------------


def _request(r: sqlite3.Row) -> AgentRequest:
    return AgentRequest(
        id=r["id"], ticket_id=r["ticket_id"], agent=r["agent"], launch_id=r["launch_id"],
        state=r["state"], choice=r["choice"], requested_at=r["requested_at"],
        decided_at=r["decided_at"], decided_by=r["decided_by"],
    )  # fmt: skip


def create_agent_request(
    conn: sqlite3.Connection, ticket_id: str, agent: str, launch_id: str
) -> AgentRequest:
    """A pending request, or the one already pending for this agent (asking twice is one ask)."""
    existing = conn.execute(
        "SELECT * FROM agent_request WHERE ticket_id = ? AND agent = ? AND state = 'pending'",
        (ticket_id, agent),
    ).fetchone()
    if existing is not None:
        return _request(existing)
    rid, at = new_id(), now()
    conn.execute(
        "INSERT INTO agent_request (id, ticket_id, agent, launch_id, requested_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (rid, ticket_id, agent, launch_id, at),
    )
    add_ticket_event(conn, ticket_id, "agent_requested", "lead", agent=agent,
                     detail={"request": rid}, at=at)  # fmt: skip
    touch_ticket(conn, ticket_id, at)
    req = get_agent_request(conn, rid)
    assert req is not None
    return req


def get_agent_request(conn: sqlite3.Connection, request_id: str) -> AgentRequest | None:
    r = conn.execute("SELECT * FROM agent_request WHERE id = ?", (request_id,)).fetchone()
    return _request(r) if r else None


def decide_agent_request(
    conn: sqlite3.Connection,
    request_id: str,
    *,
    approve: bool,
    choice: str | None,
    user_id: str | None,
    source: str,
) -> AgentRequest:
    """Approve (with how it starts) or decline a pending request; ``request_not_pending`` when
    it was decided, expired or never existed."""
    at = now()
    cur = conn.execute(
        "UPDATE agent_request SET state = ?, choice = ?, decided_at = ?, decided_by = ?"
        " WHERE id = ? AND state = 'pending'",
        ("approved" if approve else "declined", choice if approve else None, at, user_id,
         request_id),
    )  # fmt: skip
    req = get_agent_request(conn, request_id)
    if cur.rowcount != 1 or req is None:
        raise ConversationError("request_not_pending", request_id)
    add_ticket_event(conn, req.ticket_id, "request_approved" if approve else "request_declined",
                     source, agent=req.agent, user_id=user_id,
                     detail={"request": request_id, "choice": choice}, at=at)  # fmt: skip
    return req


def pending_agent_requests(conn: sqlite3.Connection, workspace: str) -> list[AgentRequest]:
    rows = conn.execute(
        "SELECT r.* FROM agent_request r JOIN ticket t ON t.id = r.ticket_id"
        " WHERE t.workspace = ? AND r.state = 'pending' ORDER BY r.requested_at",
        (workspace,),
    ).fetchall()
    return [_request(r) for r in rows]


def _end_agent_requests(
    conn: sqlite3.Connection, ticket_id: str, at: str, source: str, user_id: str | None
) -> None:
    """A ticket leaving ``open`` ends its pending requests: approving one could start nothing."""
    rows = conn.execute(
        "UPDATE agent_request SET state = 'expired', decided_at = ? WHERE ticket_id = ?"
        " AND state = 'pending' RETURNING id, agent",
        (at, ticket_id),
    ).fetchall()
    for r in rows:
        add_ticket_event(conn, ticket_id, "request_expired", source, agent=r["agent"],
                         user_id=user_id, detail={"request": r["id"], "reason": "closed"},
                         at=at)  # fmt: skip


def expire_agent_requests(conn: sqlite3.Connection, at: str | None = None) -> int:
    """Pending requests older than REQUEST_EXPIRY expire (the lead is told when it asks again)."""
    cutoff = (datetime.fromisoformat(at or now()) - REQUEST_EXPIRY).isoformat()
    rows = conn.execute(
        "UPDATE agent_request SET state = 'expired', decided_at = ? WHERE state = 'pending'"
        " AND julianday(requested_at) < julianday(?) RETURNING id, ticket_id, agent",
        (at or now(), cutoff),
    ).fetchall()
    for r in rows:
        add_ticket_event(conn, r["ticket_id"], "request_expired", "lead", agent=r["agent"],
                         detail={"request": r["id"]})  # fmt: skip
    return len(rows)


# --- 012: scan folders, agent names across renames and removals (data-model.md; R1, R7, R9) ---


class AgentNameError(RuntimeError):
    """A refused agent name: ``name_held`` (an alias or kept records use it), ``bad_name`` (the
    lead's or the room's); ``code`` is language-neutral (Constitution XI)."""

    def __init__(self, code: str, name: str) -> None:
        super().__init__(f"{code}: {name}")
        self.code = code
        self.name = name


@dataclass(frozen=True)
class ScanFolder:
    path: str  # resolved, absolute
    added_by: str | None  # board_user.id; None from the CLI
    source: str  # "board" | "cli"
    added_at: str


def add_scan_folder(
    conn: sqlite3.Connection, path: str, *, source: str, added_by: str | None = None
) -> str:
    """Allow scans in a folder, kept as the folder it resolves to (research R7). Returns that
    path; adding it again changes nothing. ``not_absolute``, ``bad_source``: ValueError."""
    if not os.path.isabs(path):
        raise ValueError("not_absolute")
    if source not in SETTING_SOURCES:
        raise ValueError("bad_source")
    resolved = canonical_folder(path)
    conn.execute(
        "INSERT INTO scan_folder (path, added_by, source, added_at) VALUES (?, ?, ?, ?)"
        " ON CONFLICT (path) DO NOTHING",
        (resolved, added_by, source, now()),
    )
    return resolved


def remove_scan_folder(conn: sqlite3.Connection, path: str) -> bool:
    """Stop allowing scans in a folder, given as stored or by any path resolving to it."""
    cur = conn.execute(
        "DELETE FROM scan_folder WHERE path IN (?, ?)",
        (path, canonical_folder(path) if os.path.isabs(path) else path),
    )
    return cur.rowcount > 0


def scan_folders(conn: sqlite3.Connection) -> list[ScanFolder]:
    rows = conn.execute("SELECT * FROM scan_folder ORDER BY added_at, path").fetchall()
    return [ScanFolder(r["path"], r["added_by"], r["source"], r["added_at"]) for r in rows]


def inside_scan_folder(conn: sqlite3.Connection, path: str) -> str | None:
    """The allowed scan folder ``path`` resolves into (itself or a parent), or None."""
    if not os.path.isabs(path):
        return None
    resolved = canonical_folder(path)
    for f in scan_folders(conn):
        if resolved == f.path or resolved.startswith(f.path.rstrip(os.sep) + os.sep):
            return f.path
    return None


# Names no member can have: the lead's roster name and the lead's thread (data-model.md, 011).
_NOT_MEMBER_NAMES = ("", ROOM)
_REF_HEAD = re.compile(r"^([A-Za-z]{1,6}-[0-9]{1,9}-)(.+)$")


def _swap_agent(value: str | None, old: str, new: str) -> str | None:
    """``value`` with the agent part renamed: the name itself, a thread suffix (``old-2``), a
    session address or window (``RB-12-old``, ``RB-12-old-copy``, before tickets ``old-copy``).
    Anything else is returned as it was (a ticket's first thread, ``claude``)."""
    if value is None:
        return None
    m = _REF_HEAD.match(value)
    head, rest = (m[1], m[2]) if m else ("", value)
    if rest == old or rest.startswith(old + "-"):
        return head + new + rest[len(old) :]
    return value


def _swap_json(value: object, old: str, new: str) -> object:
    """A settings value naming the member: the name itself, or ``{"member": name, ...}``."""
    if not isinstance(value, dict):
        return new if value == old else value
    fields = cast(dict[str, object], value)
    return {**fields, "member": new} if fields.get("member") == old else fields


def _has_records(conn: sqlite3.Connection, workspace: str, name: str) -> bool:
    """Records under the name in the project: conversations, launches, thread rows, roster
    places. A removed participant left in a shared ticket after a purge (``removed = 1``) and a
    ticket's ``started_agent`` alone are not kept records (FR-031)."""
    r = conn.execute(
        "SELECT 1 FROM conversation WHERE workspace = ?1 AND member = ?2"
        " UNION ALL SELECT 1 FROM launch_record WHERE workspace = ?1 AND member = ?2"
        " UNION ALL SELECT 1 FROM room_message WHERE workspace = ?1 AND thread = ?2"
        " UNION ALL SELECT 1 FROM ticket_agent a JOIN ticket t ON t.id = a.ticket_id"
        " WHERE t.workspace = ?1 AND a.agent = ?2 AND a.removed = 0 LIMIT 1",
        (workspace, name),
    ).fetchone()
    return r is not None


def _alias(conn: sqlite3.Connection, workspace: str, name: str) -> str | None:
    r = conn.execute(
        "SELECT agent_id FROM agent_alias WHERE workspace = ? AND old_name = ?", (workspace, name)
    ).fetchone()
    return r["agent_id"] if r else None


def name_held(conn: sqlite3.Connection, workspace: str, name: str) -> str | None:
    """Why ``name`` cannot be given to another agent of the project (FR-017, FR-024): ``alias``
    (a renamed agent's old name, its links still open), ``removed`` (a removed agent's records
    are kept), ``records`` (records under it with no removal recorded: the current agent's own,
    or a member removed before 012); None when it is free and would start with no history. The
    caller checks the project file's current members itself."""
    if _alias(conn, workspace, name) is not None:
        return "alias"
    if not _has_records(conn, workspace, name):
        return None
    removed = conn.execute(
        "SELECT 1 FROM removed_agent WHERE workspace = ? AND name = ?", (workspace, name)
    ).fetchone()
    return "removed" if removed else "records"


def resolve_agent_name(
    conn: sqlite3.Connection, workspace: str, name: str, members: Mapping[str, str]
) -> str | None:
    """The current name for ``name`` (an old link, an old thread ref): through its alias to the
    agent's id, then ``members`` (member id -> current name, from the project file). A name with
    no alias is returned as it is; an alias whose agent is no longer a member gives None."""
    agent_id = _alias(conn, workspace, name)
    if agent_id is None:
        return name
    return members.get(agent_id)


def rename_agent(
    conn: sqlite3.Connection, workspace: str, old: str, new: str, agent_id: str
) -> None:
    """Move every record of the project's agent ``old`` to ``new`` and keep ``old`` as an alias
    of ``agent_id`` (research R1), in one transaction. Running it again after it committed changes
    nothing (the journal's DB step, finished on the next run). ``name_held`` when ``new`` is
    another agent's alias or has kept records; ``bad_name`` for the lead's or the room's name.
    The caller holds the locks and has refused a live agent (FR-014, research R9).

    Rewritten: launch_record (member, session_name, tmux_session, tmux_window, argv),
    conversation (member, thread_ref, a migrated title), room_message (thread, mentions),
    search_doc (member; a migrated title's text through its trigger), saved_prompt, usage_daily,
    ticket (started_agent, a migrated title), ticket_agent, ticket_event, agent_request,
    folder_observation, settings_change values naming it (not ``member.rename``). Text kept as
    typed (messages, notes, console lines) is never changed."""
    for name in (old, new):
        if name in _NOT_MEMBER_NAMES:
            raise AgentNameError("bad_name", name)
    if old == new:
        return
    with transaction(conn):
        done = _alias(conn, workspace, old)
        if done is not None and done != agent_id:
            raise AgentNameError("name_held", old)
        holder = _alias(conn, workspace, new)
        if holder is not None and holder != agent_id:
            raise AgentNameError("name_held", new)
        if done is None and holder is None and _has_records(conn, workspace, new):
            raise AgentNameError("name_held", new)  # a removed agent's, or another's history
        if _shares_a_roster(conn, workspace, old, new):
            # A purged participant's roster row under the new name, in a ticket this agent is
            # in: one roster place each, so the two cannot become one (012 review ERROR-2).
            raise AgentNameError("name_held", new)
        conn.execute(  # its own former name again: the current name is no alias
            "DELETE FROM agent_alias WHERE workspace = ? AND old_name = ? AND agent_id = ?",
            (workspace, new, agent_id),
        )
        _rename_rows(conn, workspace, old, new)
        conn.execute(
            "INSERT INTO agent_alias (workspace, old_name, agent_id, renamed_at)"
            " VALUES (?, ?, ?, ?) ON CONFLICT (workspace, old_name) DO NOTHING",
            (workspace, old, agent_id, now()),
        )


def _shares_a_roster(conn: sqlite3.Connection, workspace: str, old: str, new: str) -> bool:
    """Whether a ticket of the project has roster rows for both ``old`` and ``new`` (any, a
    removed participant's included): renaming one into the other would need two places."""
    r = conn.execute(
        "SELECT 1 FROM ticket_agent a JOIN ticket_agent b ON b.ticket_id = a.ticket_id"
        " JOIN ticket t ON t.id = a.ticket_id"
        " WHERE t.workspace = ? AND a.agent = ? AND b.agent = ? LIMIT 1",
        (workspace, old, new),
    ).fetchone()
    return r is not None


def _rename_rows(conn: sqlite3.Connection, workspace: str, old: str, new: str) -> None:
    session = f"rub_{workspace}_{old}"  # launch.tmux.session_name; slugs hold no "_"
    for r in conn.execute(
        "SELECT id, tmux_session, tmux_window, session_name, argv FROM launch_record"
        " WHERE workspace = ? AND member = ?",
        (workspace, old),
    ).fetchall():
        tmux_session = r["tmux_session"]
        if tmux_session == session or tmux_session.startswith(session + "_"):
            tmux_session = f"rub_{workspace}_{new}" + tmux_session[len(session) :]
        address = _swap_agent(r["session_name"], old, new)
        argv = [address if a == r["session_name"] else a for a in json.loads(r["argv"])]
        conn.execute(
            "UPDATE launch_record SET member = ?, tmux_session = ?, tmux_window = ?,"
            " session_name = ?, argv = ? WHERE id = ?",
            (new, tmux_session, _swap_agent(r["tmux_window"], old, new), address,
             json.dumps(argv), r["id"]),
        )  # fmt: skip
    for r in conn.execute(
        "SELECT id, thread_ref, title, title_source FROM conversation"
        " WHERE workspace = ? AND member = ?",
        (workspace, old),
    ).fetchall():
        migrated = r["title_source"] == "migrated" and r["title"] == old
        conn.execute(  # one statement: the title's search row is written with the new member
            "UPDATE conversation SET member = ?, thread_ref = ?, title = ? WHERE id = ?",
            (new, _swap_agent(r["thread_ref"], old, new), new if migrated else r["title"],
             r["id"]),
        )  # fmt: skip
    conn.execute(
        "UPDATE room_message SET thread = ? WHERE workspace = ? AND thread = ?",
        (new, workspace, old),
    )
    for r in conn.execute(
        "SELECT id, mentions FROM room_message WHERE workspace = ? AND mentions LIKE ?",
        (workspace, "%" + json.dumps(old)[1:-1] + "%"),
    ).fetchall():
        mentions: list[str] = json.loads(r["mentions"])
        if old in mentions:
            conn.execute(
                "UPDATE room_message SET mentions = ? WHERE id = ?",
                (json.dumps([new if m == old else m for m in mentions]), r["id"]),
            )
    for table in ("search_doc", "saved_prompt", "usage_daily"):
        conn.execute(
            f"UPDATE {table} SET member = ? WHERE workspace = ? AND member = ?",  # noqa: S608
            (new, workspace, old),
        )
    conn.execute(
        "UPDATE ticket SET started_agent = ? WHERE workspace = ? AND started_agent = ?",
        (new, workspace, old),
    )
    conn.execute(
        "UPDATE ticket SET title = ? WHERE workspace = ? AND title = ?"
        " AND title_source = 'migrated'",
        (new, workspace, old),
    )
    for table in ("ticket_agent", "ticket_event", "agent_request"):
        conn.execute(
            f"UPDATE {table} SET agent = ? WHERE agent = ?"  # noqa: S608
            " AND ticket_id IN (SELECT id FROM ticket WHERE workspace = ?)",
            (new, old, workspace),
        )
    conn.execute(
        "UPDATE OR REPLACE folder_observation SET agent = ? WHERE workspace = ? AND agent = ?",
        (new, workspace, old),
    )
    for r in conn.execute(
        "SELECT id, value FROM settings_change WHERE workspace = ? AND key != 'member.rename'"
        " AND value LIKE ?",
        (workspace, "%" + json.dumps(old)[1:-1] + "%"),
    ).fetchall():
        value = json.loads(r["value"])
        swapped = _swap_json(value, old, new)
        if swapped != value:
            conn.execute(
                "UPDATE settings_change SET value = ? WHERE id = ?", (json.dumps(swapped), r["id"])
            )


@dataclass(frozen=True)
class RemovedAgent:
    workspace: str
    name: str
    agent_id: str
    removed_at: str
    removed_by: str | None


def mark_removed_agent(
    conn: sqlite3.Connection,
    workspace: str,
    name: str,
    agent_id: str,
    *,
    removed_by: str | None = None,
) -> None:
    """Label a removed agent's kept records (R9); the first removal's row stays. Its folder
    observation goes: nothing is observed for an agent no longer in the project."""
    with transaction(conn):
        conn.execute(
            "INSERT INTO removed_agent (workspace, name, agent_id, removed_at, removed_by)"
            " VALUES (?, ?, ?, ?, ?) ON CONFLICT (workspace, agent_id) DO NOTHING",
            (workspace, name, agent_id, now(), removed_by),
        )
        conn.execute(
            "DELETE FROM folder_observation WHERE workspace = ? AND agent = ?", (workspace, name)
        )


def removed_agents(conn: sqlite3.Connection, workspace: str) -> list[RemovedAgent]:
    rows = conn.execute(
        "SELECT * FROM removed_agent WHERE workspace = ? ORDER BY removed_at, name", (workspace,)
    ).fetchall()
    return [
        RemovedAgent(r["workspace"], r["name"], r["agent_id"], r["removed_at"], r["removed_by"])
        for r in rows
    ]


@dataclass(frozen=True)
class RemovedProject:
    name: str
    prefix: str
    history_max_age_days: int | None  # its retention when removed: its records age with it
    history_max_messages: int | None
    removed_at: str
    removed_by: str | None


def _removed_project(r: sqlite3.Row) -> RemovedProject:
    return RemovedProject(r["name"], r["prefix"], r["history_max_age_days"],
                          r["history_max_messages"], r["removed_at"], r["removed_by"])  # fmt: skip


def mark_removed_project(
    conn: sqlite3.Connection,
    name: str,
    *,
    prefix: str,
    history_max_age_days: int | None,
    history_max_messages: int | None,
    removed_by: str | None = None,
) -> None:
    """Record a removed project with the retention it had, so retention can age its records with
    no project file (R9); the first removal's row stays. Its folder observations go."""
    with transaction(conn):
        conn.execute(
            "INSERT INTO removed_project (name, prefix, history_max_age_days,"
            " history_max_messages, removed_at, removed_by) VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (name) DO NOTHING",
            (name, prefix.upper(), history_max_age_days, history_max_messages, now(),
             removed_by),
        )  # fmt: skip
        conn.execute("DELETE FROM folder_observation WHERE workspace = ?", (name,))


def removed_project(conn: sqlite3.Connection, name: str) -> RemovedProject | None:
    r = conn.execute("SELECT * FROM removed_project WHERE name = ?", (name,)).fetchone()
    return _removed_project(r) if r else None


def removed_projects(conn: sqlite3.Connection) -> list[RemovedProject]:
    rows = conn.execute("SELECT * FROM removed_project ORDER BY removed_at, name").fetchall()
    return [_removed_project(r) for r in rows]


def removed_project_holding(
    conn: sqlite3.Connection, *, name: str, prefix: str
) -> RemovedProject | None:
    """The removed project still holding ``name`` or ``prefix`` (FR-024: both stay reserved
    while its records are kept), or None."""
    r = conn.execute(
        "SELECT * FROM removed_project WHERE name = ? OR prefix = ? ORDER BY removed_at LIMIT 1",
        (name, prefix.upper()),
    ).fetchone()
    return _removed_project(r) if r else None


# --- folder observations (012 FR-018, data-model.md ``folder_observation``) ---------------------


@dataclass(frozen=True)
class FolderObservation:
    """What an agent's (``agent`` ''  for the lead) folder looked like when last observed: its
    state, signals (as detected) and inherited files (``{path, decided, excludable}``), whether
    Claude Code ran there, and when. Never the accepted baseline: that is the project file's."""

    workspace: str
    agent: str
    state: str
    signals: list[str]
    inherited: list[dict[str, object]]
    seen_before: str
    observed_at: str


def put_folder_observation(
    conn: sqlite3.Connection,
    workspace: str,
    agent: str,
    *,
    state: str,
    signals: Sequence[str],
    inherited: Sequence[Mapping[str, object]],
    seen_before: str,
    observed_at: str | None = None,
) -> FolderObservation:
    at = observed_at or now()
    with transaction(conn):
        conn.execute(
            "INSERT INTO folder_observation (workspace, agent, state, signals, inherited,"
            " seen_before, observed_at) VALUES (?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (workspace, agent) DO UPDATE SET state = excluded.state,"
            " signals = excluded.signals, inherited = excluded.inherited,"
            " seen_before = excluded.seen_before, observed_at = excluded.observed_at",
            (workspace, agent, state, json.dumps(list(signals)),
             json.dumps([dict(i) for i in inherited]), seen_before, at),
        )  # fmt: skip
    return FolderObservation(workspace, agent, state, list(signals),
                             [dict(i) for i in inherited], seen_before, at)  # fmt: skip


def folder_observation(
    conn: sqlite3.Connection, workspace: str, agent: str
) -> FolderObservation | None:
    r = conn.execute(
        "SELECT * FROM folder_observation WHERE workspace = ? AND agent = ?", (workspace, agent)
    ).fetchone()
    if r is None:
        return None
    return FolderObservation(r["workspace"], r["agent"], r["state"], json.loads(r["signals"]),
                             json.loads(r["inherited"]), r["seen_before"],
                             r["observed_at"])  # fmt: skip


def alias_thread_ref(
    conn: sqlite3.Connection, workspace: str, thread: str, members: Mapping[str, str]
) -> str | None:
    """A thread suffix typed with an agent's former name (``old``, ``old-2``, an old link) as it
    reads now (research R1, FR-017): the alias's agent's current name (``members``: member id ->
    name) in its place. None when no alias of the project matches."""
    rows = conn.execute(
        "SELECT old_name, agent_id FROM agent_alias WHERE workspace = ?"
        " ORDER BY length(old_name) DESC",
        (workspace,),
    ).fetchall()
    for r in rows:
        old = r["old_name"]
        if thread == old or thread.startswith(old + "-"):
            current = members.get(r["agent_id"])
            return None if current is None else current + thread[len(old) :]
    return None


# --- deleting removed records (012 FR-031, research R10) -----------------------------------------


@dataclass
class Purged:
    """What a purge deleted, for the result message (contracts/api.md ``deleted``), and what is
    left to remove on disk once the transaction committed: the conversations whose plan copies
    and attachments folders go, and the projects whose state folders go."""

    agents: int = 0
    projects: int = 0
    threads: int = 0
    tickets: int = 0
    attachments: int = 0
    conversations: list[str] | None = None
    workspaces: list[str] | None = None

    def counts(self) -> dict[str, int]:
        return {"agents": self.agents, "projects": self.projects, "threads": self.threads,
                "tickets": self.tickets, "attachments": self.attachments}  # fmt: skip


# A conversation's own rows, child tables first (foreign keys): the 011 list plus what only a
# conversation with a record has (pins, plan copies, the Files tool's rows, images, claims).
_PURGED_CONVERSATION_ROWS = (*_CONVERSATION_ROWS, "pin", "plan_version", "file_note",
                             "file_mark", "file_version", "attachment", "folder_claim")  # fmt: skip
# Rows that carry the project's name, deleted with a removed project (after its tickets,
# conversations and launches).
_PROJECT_ROWS = ("room_message", "search_doc", "saved_prompt", "usage_daily", "settings_change",
                 "brief_revision", "folder_observation", "agent_alias", "removed_agent",
                 "ticket_counter", "ticket_prefix", "console_line")  # fmt: skip


def _marks(n: int) -> str:
    return ",".join("?" * n)


def _purge_conversations(conn: sqlite3.Connection, convs: list[str], purged: Purged) -> None:
    if not convs:
        return
    marks = _marks(len(convs))
    counted = f"SELECT count(*) FROM attachment WHERE conversation_id IN ({marks})"  # noqa: S608
    purged.attachments += conn.execute(counted, convs).fetchone()[0]
    conn.execute(f"UPDATE conversation SET origin_id = NULL WHERE origin_id IN ({marks})", convs)  # noqa: S608
    for table in _PURGED_CONVERSATION_ROWS:
        conn.execute(f"DELETE FROM {table} WHERE conversation_id IN ({marks})", convs)  # noqa: S608
    gone = f"DELETE FROM conversation WHERE id IN ({marks})"  # noqa: S608
    purged.threads += conn.execute(gone, convs).rowcount
    if purged.conversations is None:
        purged.conversations = []
    purged.conversations += convs


def _purge_launches(conn: sqlite3.Connection, launches: list[str]) -> None:
    if not launches:
        return
    marks = _marks(len(launches))
    # The account's plan reading outlives the launch that last reported it (SET NULL).
    conn.execute(f"UPDATE plan_usage SET launch_id = NULL WHERE launch_id IN ({marks})", launches)  # noqa: S608
    for table in (*_LAUNCH_ROWS, "folder_claim", "pending_dialog"):
        conn.execute(f"DELETE FROM {table} WHERE launch_id IN ({marks})", launches)  # noqa: S608
    conn.execute(f"DELETE FROM launch_record WHERE id IN ({marks})", launches)  # noqa: S608


def _purge_tickets(conn: sqlite3.Connection, tickets: list[str], purged: Purged) -> None:
    if not tickets:
        return
    marks = _marks(len(tickets))
    for table in ("agent_request", "ticket_event", "ticket_agent"):
        conn.execute(f"DELETE FROM {table} WHERE ticket_id IN ({marks})", tickets)  # noqa: S608
    gone = f"DELETE FROM ticket WHERE id IN ({marks})"  # noqa: S608
    purged.tickets += conn.execute(gone, tickets).rowcount


def _first_column(conn: sqlite3.Connection, sql: str, params: Sequence[object]) -> list[str]:
    return [str(r[0]) for r in conn.execute(sql, params).fetchall()]


def _reused(conn: sqlite3.Connection, workspace: str, name: str, removed_at: str) -> bool:
    """A removed agent that had no records left its name free (``name_held``): another agent
    may have taken it since. Records made under the name after the removal are that agent's,
    never the removed one's, so they are never purged with it."""
    r = conn.execute(
        "SELECT 1 FROM conversation WHERE workspace = ?1 AND member = ?2 AND created_at > ?3"
        " UNION ALL SELECT 1 FROM launch_record WHERE workspace = ?1 AND member = ?2"
        " AND started_at > ?3 LIMIT 1",
        (workspace, name, removed_at),
    ).fetchone()
    return r is not None


def _purge_agent(conn: sqlite3.Connection, ra: RemovedAgent, purged: Purged) -> None:
    ws, name = ra.workspace, ra.name
    if not _reused(conn, ws, name, ra.removed_at):
        convs = _first_column(
            conn, "SELECT id FROM conversation WHERE workspace = ? AND member = ?", (ws, name)
        )
        touched = _first_column(
            conn,
            "SELECT a.ticket_id FROM ticket_agent a JOIN ticket t ON t.id = a.ticket_id"
            " WHERE t.workspace = ?1 AND a.agent = ?2"
            " UNION SELECT ticket_id FROM conversation"
            " WHERE workspace = ?1 AND member = ?2 AND ticket_id IS NOT NULL",
            (ws, name),
        )
        marks = _marks(len(touched))
        # A ticket in which it was the only agent goes whole (FR-031); a shared one stays.
        sole = _first_column(
            conn,
            f"SELECT id FROM ticket t WHERE id IN ({marks})"  # noqa: S608
            " AND NOT EXISTS (SELECT 1 FROM ticket_agent a WHERE a.ticket_id = t.id"
            " AND a.agent != ?)"
            " AND NOT EXISTS (SELECT 1 FROM conversation c WHERE c.ticket_id = t.id"
            " AND (c.member IS NULL OR c.member != ?))",
            [*touched, name, name],
        )
        shared = [t for t in touched if t not in sole]
        launches = _first_column(
            conn, "SELECT id FROM launch_record WHERE workspace = ? AND member = ?", (ws, name)
        )
        if convs:
            cm = _marks(len(convs))
            launches += [lid for lid in _first_column(
                conn,
                f"SELECT DISTINCT launch_id FROM launch_conversation WHERE conversation_id IN ({cm})"  # noqa: S608, E501
                f" AND launch_id NOT IN (SELECT launch_id FROM launch_conversation"
                f" WHERE conversation_id NOT IN ({cm}))",
                convs + convs) if lid not in launches]  # fmt: skip
        _purge_conversations(conn, convs, purged)
        _purge_launches(conn, launches)
        for table, column in (("room_message", "thread"), ("search_doc", "member"),
                              ("usage_daily", "member"), ("saved_prompt", "member"),
                              ("folder_observation", "agent")):  # fmt: skip
            conn.execute(
                f"DELETE FROM {table} WHERE workspace = ? AND {column} = ?",  # noqa: S608
                (ws, name),
            )
        _purge_tickets(conn, sole, purged)
        if shared:
            sm = _marks(len(shared))
            conn.execute(f"UPDATE ticket_agent SET removed = 1 WHERE agent = ? AND ticket_id IN ({sm})",  # noqa: S608, E501
                         [name, *shared])  # fmt: skip
            conn.execute(f"DELETE FROM agent_request WHERE agent = ? AND ticket_id IN ({sm})",  # noqa: S608
                         [name, *shared])  # fmt: skip
    # Its old names and its removal label go too, so no name of it stays held (FR-017).
    conn.execute("DELETE FROM agent_alias WHERE workspace = ? AND agent_id = ?",
                 (ws, ra.agent_id))  # fmt: skip
    conn.execute("DELETE FROM removed_agent WHERE workspace = ? AND agent_id = ?",
                 (ws, ra.agent_id))  # fmt: skip
    purged.agents += 1


def _purge_project(conn: sqlite3.Connection, name: str, purged: Purged) -> None:
    convs = _first_column(conn, "SELECT id FROM conversation WHERE workspace = ?", (name,))
    _purge_conversations(conn, convs, purged)
    launches = _first_column(conn, "SELECT id FROM launch_record WHERE workspace = ?", (name,))
    _purge_launches(conn, launches)
    _purge_tickets(
        conn, _first_column(conn, "SELECT id FROM ticket WHERE workspace = ?", (name,)), purged
    )
    for table in _PROJECT_ROWS:
        conn.execute(f"DELETE FROM {table} WHERE workspace = ?", (name,))  # noqa: S608
    conn.execute("DELETE FROM removed_project WHERE name = ?", (name,))
    purged.projects += 1
    if purged.workspaces is None:
        purged.workspaces = []
    purged.workspaces.append(name)


def purge_removed(
    conn: sqlite3.Connection,
    *,
    workspace: str | None = None,
    agent: str | None = None,
    project: str | None = None,
) -> Purged:
    """Delete the kept records of removed agents and projects (FR-031, research R10), in one
    transaction: every one with no argument; only ``agent`` of ``workspace``, or only the
    removed ``project``, when named. A removed agent's threads, conversations, launches, plans,
    attachments' rows, notes and search rows go; a ticket in which it was the only agent goes
    whole, a shared one keeps its roster place as ``removed = 1`` with nothing of its thread.
    A removed project loses every row of that workspace, then its ``removed_project`` row.
    Files (plan copies, images, the project's state folder) are the caller's, after commit
    (``store.reset.purge_files``): rows first, so a crash never leaves a row without its file."""
    purged = Purged()
    with transaction(conn):
        if project is not None:
            projects = [project] if removed_project(conn, project) is not None else []
        elif workspace is None:
            projects = [p.name for p in removed_projects(conn)]
        else:
            projects = []
        for name in projects:
            _purge_project(conn, name, purged)
        if project is None:
            if workspace is not None:
                agents = [a for a in removed_agents(conn, workspace)
                          if agent is None or a.name == agent]  # fmt: skip
            else:
                rows = conn.execute("SELECT * FROM removed_agent ORDER BY removed_at").fetchall()
                agents = [RemovedAgent(r["workspace"], r["name"], r["agent_id"],
                                       r["removed_at"], r["removed_by"]) for r in rows]  # fmt: skip
            for ra in agents:
                _purge_agent(conn, ra, purged)
    if not conn.in_transaction and (purged.threads or purged.projects):
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # gone from every file (see _wipe)
    return purged


def removed_agent_last_activity(conn: sqlite3.Connection, ra: RemovedAgent) -> str:
    """The newest activity of a removed agent's kept records (its removal when it has none):
    what retention measures its age by (012 FR-024)."""
    r = conn.execute(
        "SELECT max(at) FROM (SELECT ?3 AS at UNION ALL SELECT last_activity_at FROM conversation"
        " WHERE workspace = ?1 AND member = ?2 UNION ALL SELECT started_at FROM launch_record"
        " WHERE workspace = ?1 AND member = ?2)",
        (ra.workspace, ra.name, ra.removed_at),
    ).fetchone()
    return str(r[0])


def project_last_activity(conn: sqlite3.Connection, project: RemovedProject) -> str:
    r = conn.execute(
        "SELECT max(at) FROM (SELECT ?2 AS at UNION ALL SELECT last_activity_at FROM conversation"
        " WHERE workspace = ?1 UNION ALL SELECT started_at FROM launch_record WHERE workspace = ?1"
        " UNION ALL SELECT last_activity_at FROM ticket WHERE workspace = ?1)",
        (project.name, project.removed_at),
    ).fetchone()
    return str(r[0])
