"""Small typed helpers over the state database."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

from rubban.service.state import Obs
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
) -> str:
    lid = new_id()
    conn.execute(
        "INSERT INTO launch_record (id, workspace, member, kind, tmux_session, tmux_window, argv,"
        " settings_path, started_at, cwd) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (lid, workspace, member, kind, tmux_session, tmux_window, json.dumps(argv), settings_path,
         now(), cwd),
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
    conn.execute(
        "UPDATE launch_record SET ended_at = ? WHERE id = ? AND ended_at IS NULL",
        (now(), launch_id),
    )


def bind_claude_session(conn: sqlite3.Connection, launch_id: str, session_id: str) -> None:
    conn.execute(
        "UPDATE launch_record SET claude_session_id = ? WHERE id = ?", (session_id, launch_id)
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
) -> None:
    conn.execute(
        "INSERT INTO observation (id, launch_id, source, kind, received_at, prompt_id, origin,"
        " detail) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (new_id(), launch_id, source, kind, received_at or now(), prompt_id, origin,
         clean_detail(detail or {})),
    )  # fmt: skip


def observations(conn: sqlite3.Connection, launch_id: str) -> list[Obs]:
    rows = conn.execute(
        "SELECT kind, source, received_at, prompt_id, origin, detail FROM observation"
        " WHERE launch_id = ? ORDER BY received_at",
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
            )
        )
    return out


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


# --- room (Constitution VI, the room exception) ------------------------------------------------

ROOM_KEEP_MAX = 500  # newest messages kept per workspace
ROOM_KEEP_DAYS = 30


@dataclass(frozen=True)
class RoomMessage:
    id: str
    author: str  # "user" | "lead"
    user_id: str | None
    mentions: tuple[str, ...]
    text: str
    truncated: bool
    created_at: str


def add_room_message(
    conn: sqlite3.Connection,
    *,
    workspace: str,
    launch_id: str | None,
    author: str,
    text: str,
    user_id: str | None = None,
    mentions: tuple[str, ...] = (),
    truncated: bool = False,
    created_at: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO room_message (id, workspace, launch_id, author, user_id, mentions, text,"
        " truncated, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (new_id(), workspace, launch_id, author, user_id, json.dumps(list(mentions)), text,
         int(truncated), created_at or now()),
    )  # fmt: skip
    prune_room(conn, workspace)


def prune_room(conn: sqlite3.Connection, workspace: str) -> None:
    """Retention: the newest ROOM_KEEP_MAX messages, none older than ROOM_KEEP_DAYS."""
    cutoff = (datetime.fromisoformat(now()) - timedelta(days=ROOM_KEEP_DAYS)).isoformat()
    conn.execute(
        "DELETE FROM room_message WHERE workspace = ? AND (created_at < ? OR id NOT IN ("
        " SELECT id FROM room_message WHERE workspace = ? ORDER BY created_at DESC, id DESC"
        " LIMIT ?))",
        (workspace, cutoff, workspace, ROOM_KEEP_MAX),
    )


def room_messages(conn: sqlite3.Connection, workspace: str, limit: int = 200) -> list[RoomMessage]:
    rows = conn.execute(
        "SELECT * FROM (SELECT * FROM room_message WHERE workspace = ?"
        " ORDER BY created_at DESC, id DESC LIMIT ?) ORDER BY created_at, id",
        (workspace, limit),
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
        )
        for r in rows
    ]


def room_version(conn: sqlite3.Connection, workspace: str) -> str:
    """Changes whenever the room's messages change (added, pruned or cleared)."""
    r = conn.execute(
        "SELECT COUNT(*) AS n, MAX(id) AS last FROM room_message WHERE workspace = ?", (workspace,)
    ).fetchone()
    return f"{r['n']}:{r['last']}"


def clear_room(conn: sqlite3.Connection, workspace: str) -> None:
    conn.execute("DELETE FROM room_message WHERE workspace = ?", (workspace,))
