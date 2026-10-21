"""Small typed helpers over the state database."""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import unicodedata
from collections.abc import Generator, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from rubban.service.state import Obs, moves_past
from rubban.store.db import NO_SESSION, clean_detail, new_id, now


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
    brief_revision: int | None = None
    board_origin: bool = False

    @property
    def name(self) -> str:
        return self.member or "lead"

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
        brief_revision=r["brief_revision"],
        board_origin=bool(r["board_origin"]),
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
) -> str:
    lid = new_id()
    conn.execute(
        "INSERT INTO launch_record (id, workspace, member, kind, tmux_session, tmux_window, argv,"
        " settings_path, started_at, cwd, hook_token_hash, launch_mode, brief_revision,"
        " board_origin) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (lid, workspace, member, kind, tmux_session, tmux_window, json.dumps(argv), settings_path,
         now(), cwd, hook_token_hash, launch_mode, brief_revision, int(board_origin)),
    )  # fmt: skip
    return lid


def set_permission_mode(
    conn: sqlite3.Connection, launch_id: str, mode: str | None, at: str | None = None
) -> None:
    """The permission mode a hook last reported for this launch (FR-040)."""
    conn.execute(
        "UPDATE launch_record SET permission_mode = ?, permission_mode_at = ? WHERE id = ?",
        (mode, at or now(), launch_id),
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
) -> None:
    """001 thread writer, kept for callers not yet moved to add_conversation_message: the row
    still gets a conversation (thread_conversation), so the record and search stay whole."""
    conn.execute(
        "INSERT INTO room_message (id, workspace, thread, launch_id, author, user_id, mentions,"
        " text, truncated, missed, origin, created_at, conversation_id)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (new_id(), workspace, thread, launch_id, author, user_id, json.dumps(list(mentions)),
         text, int(truncated), int(missed), origin, created_at or now(),
         thread_conversation(conn, workspace, thread, launch_id)),
    )  # fmt: skip
    prune_room(conn, workspace, thread, max_age_days=max_age_days, max_messages=max_messages)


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
    """Another running conversation already works in this folder (R4, FR-012)."""

    def __init__(self, folder: str, holder: str) -> None:
        super().__init__("folder_held", holder)
        self.folder = folder
        self.holder = holder  # the conversation holding the folder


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
) -> str:
    """A new conversation (running by default: it is created as it starts). Pass
    ``claude_session_id`` with ``bound_source="launch_flag"`` when Rubban chose the id."""
    cid, at = new_id(), at or now()
    conn.execute(
        "INSERT INTO conversation (id, workspace, member, folder, worktree, title, title_source,"
        " state, start_mode, origin, origin_id, claude_session_id, bound_at, bound_source,"
        " brief_revision_started, created_at, last_activity_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (cid, workspace, member, folder, worktree, title, title_source, state, start_mode, origin,
         origin_id, claude_session_id, at if claude_session_id else None,
         bound_source if claude_session_id else None, brief_revision_started, at, at),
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
    session id: a replayed or late SessionStart never reopens or rebinds."""
    if not session_id or session_conversation(conn, launch_id, session_id) is not None:
        return False
    at = at or now()
    close_launch_sessions(conn, launch_id, at)
    conn.execute(
        "INSERT INTO launch_conversation (launch_id, conversation_id, claude_session_id, from_at)"
        " VALUES (?, ?, ?, ?)",
        (launch_id, conversation_id, session_id, at),
    )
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
    close_launch_sessions(conn, launch_id, at)
    conn.execute(
        "UPDATE launch_conversation SET to_at = NULL, from_at = ?"
        " WHERE launch_id = ? AND claude_session_id = ?",
        (at, launch_id, session_id),
    )
    return conv


def add_past_launch_session(
    conn: sqlite3.Connection, launch_id: str, conversation_id: str, session_id: str, at: str
) -> None:
    """Record that this launch carried ``session_id`` at ``at`` without making it current: a
    late announcement of an older switch, so its own events still route correctly."""
    conn.execute(
        "INSERT OR IGNORE INTO launch_conversation"
        " (launch_id, conversation_id, claude_session_id, from_at, to_at) VALUES (?, ?, ?, ?, ?)",
        (launch_id, conversation_id, session_id, at, at),
    )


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
    _require(conn, conversation_id)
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
) -> str:
    """Add a row to a conversation's record and apply the project's retention (R10). The 001
    ``thread`` column is filled with the member's name (or "room") so 001 views keep working."""
    c = _require(conn, conversation_id)
    mid = new_id()
    conn.execute(
        "INSERT INTO room_message (id, workspace, thread, launch_id, author, user_id, mentions,"
        " text, truncated, missed, origin, created_at, conversation_id)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (mid, c.workspace, c.member or ROOM, launch_id, author, user_id,
         json.dumps(list(mentions)), text, int(truncated), int(missed), origin,
         created_at or now(), conversation_id),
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
    _wipe(conn, cur)
    return removed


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
) -> ConversationPage:
    """Conversations of the given projects (the ones the caller may see): running first, then
    the ones ``viewer_id`` pinned, then most recently active (FR-004), across pages, so neither
    is ever pushed to a later page. Archived ones only with ``include_archived``.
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
    if not include_archived:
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


# --- folder claims (R4: one running conversation per folder) ---------------------------------


def claim_folder(
    conn: sqlite3.Connection,
    *,
    folder: str,
    conversation_id: str,
    launch_id: str,
    at: str | None = None,
) -> None:
    """Claim a real folder for a launch's conversation. Call it inside ``transaction`` with the
    launch record, so both land or neither does. Raises FolderHeld naming the holder."""
    folder = canonical_folder(folder)  # older rows were respelt once (db migration 11)
    try:
        conn.execute(
            "INSERT INTO folder_claim (folder, conversation_id, launch_id, claimed_at)"
            " VALUES (?, ?, ?, ?)",
            (folder, conversation_id, launch_id, at or now()),
        )
    except sqlite3.IntegrityError as e:
        holder = folder_holder(conn, folder)
        if holder is None or "folder_claim.folder" not in str(e):
            raise
        raise FolderHeld(folder, holder) from e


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


def folder_holder(conn: sqlite3.Connection, folder: str) -> str | None:
    r = conn.execute(
        "SELECT conversation_id FROM folder_claim WHERE folder = ?", (canonical_folder(folder),)
    ).fetchone()
    return r["conversation_id"] if r else None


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
    return sorted(events, key=lambda e: str(e["at"]))
