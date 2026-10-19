"""Small typed helpers over the state database."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

from rubban.service.state import Obs, moves_past
from rubban.store.db import clean_detail, new_id, now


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

    @property
    def name(self) -> str:
        return self.member or "lead"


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
) -> str:
    lid = new_id()
    conn.execute(
        "INSERT INTO launch_record (id, workspace, member, kind, tmux_session, tmux_window, argv,"
        " settings_path, started_at, cwd, hook_token_hash)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (lid, workspace, member, kind, tmux_session, tmux_window, json.dumps(argv), settings_path,
         now(), cwd, hook_token_hash),
    )  # fmt: skip
    return lid


def active_launches(conn: sqlite3.Connection, workspace: str) -> list[Launch]:
    rows = conn.execute(
        "SELECT * FROM launch_record WHERE workspace = ? AND ended_at IS NULL ORDER BY started_at",
        (workspace,),
    ).fetchall()
    return [_launch(r) for r in rows]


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


def end_launch(conn: sqlite3.Connection, launch_id: str) -> None:
    forget_all_dialogs(conn, launch_id)  # an ended session keeps no pending command
    conn.execute(
        "UPDATE launch_record SET ended_at = ? WHERE id = ? AND ended_at IS NULL",
        (now(), launch_id),
    )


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
) -> str | None:
    """Record an observation and return its id; None when an event with this id was already
    recorded (a replayed spool)."""
    oid = new_id()
    cur = conn.execute(
        "INSERT OR IGNORE INTO observation (id, launch_id, source, kind, received_at, prompt_id,"
        " origin, detail, event_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (oid, launch_id, source, kind, received_at or now(), prompt_id, origin,
         clean_detail(detail or {}), event_id),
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
    "permission_denied_by_board",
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


def drop_unknown_threads(conn: sqlite3.Connection, workspace: str, threads: list[str]) -> None:
    """Threads of members no longer in the workspace: removed, so retention and clear always
    apply, and a new member reusing a name never inherits another session's text."""
    _wipe(
        conn,
        conn.execute(
            "DELETE FROM room_message WHERE workspace = ?"
            " AND thread NOT IN (SELECT value FROM json_each(?))",
            (workspace, json.dumps(threads)),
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
ROOM_KEEP_MAX = 500  # newest messages kept per thread
ROOM_KEEP_DAYS = 30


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
) -> None:
    conn.execute(
        "INSERT INTO room_message (id, workspace, thread, launch_id, author, user_id, mentions,"
        " text, truncated, missed, origin, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (new_id(), workspace, thread, launch_id, author, user_id, json.dumps(list(mentions)),
         text, int(truncated), int(missed), origin, created_at or now()),
    )  # fmt: skip
    prune_room(conn, workspace, thread)


def prune_room(conn: sqlite3.Connection, workspace: str, thread: str = ROOM) -> None:
    """Retention per thread: the newest ROOM_KEEP_MAX messages, none older than ROOM_KEEP_DAYS."""
    cutoff = (datetime.fromisoformat(now()) - timedelta(days=ROOM_KEEP_DAYS)).isoformat()
    _wipe(
        conn,
        conn.execute(
            "DELETE FROM room_message WHERE workspace = ? AND thread = ? AND (created_at < ? OR id"
            " NOT IN (SELECT id FROM room_message WHERE workspace = ? AND thread = ?"
            " ORDER BY created_at DESC, id DESC LIMIT ?))",
            (workspace, thread, cutoff, workspace, thread, ROOM_KEEP_MAX),
        ),
    )


def room_messages(
    conn: sqlite3.Connection, workspace: str, thread: str = ROOM, limit: int = 200
) -> list[RoomMessage]:
    prune_room(conn, workspace, thread)  # expiry also applies to a thread nobody writes to
    rows = conn.execute(
        "SELECT * FROM (SELECT * FROM room_message WHERE workspace = ? AND thread = ?"
        " ORDER BY created_at DESC, id DESC LIMIT ?) ORDER BY created_at, id",
        (workspace, thread, limit),
    ).fetchall()
    return [
        RoomMessage(
            id=r["id"],
            author=r["author"],
            user_id=r["user_id"],
            mentions=tuple(json.loads(r["mentions"])),
            text=r["text"],
            truncated=bool(r["truncated"]),
            created_at=r["created_at"],
            missed=bool(r["missed"]),
            origin=r["origin"],
        )
        for r in rows
    ]


def room_version(conn: sqlite3.Connection, workspace: str, thread: str = ROOM) -> str:
    """Changes whenever a thread's messages change (added, pruned or cleared)."""
    prune_room(conn, workspace, thread)  # so expiry alone also reaches open boards
    r = conn.execute(
        "SELECT COUNT(*) AS n, MAX(id) AS last FROM room_message"
        " WHERE workspace = ? AND thread = ?",
        (workspace, thread),
    ).fetchone()
    return f"{r['n']}:{r['last']}"


def clear_room(conn: sqlite3.Connection, workspace: str, thread: str = ROOM) -> None:
    _wipe(
        conn,
        conn.execute(
            "DELETE FROM room_message WHERE workspace = ? AND thread = ?", (workspace, thread)
        ),
    )
