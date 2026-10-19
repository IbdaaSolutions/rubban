"""SQLite state store (data-model.md). WAL, UUIDv7 ids, forward-only migrations.

The store holds runtime facts only. It never holds conversation text from hooks: observation
``detail`` is a small allow-listed JSON object (enforced by the ingest layer and checked here).
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import sqlite3
import stat
import uuid
from datetime import UTC, datetime
from pathlib import Path

from rubban import paths

SCHEMA_VERSION = 8

_MIGRATIONS: dict[int, str] = {
    1: """
    CREATE TABLE launch_record (
        id TEXT PRIMARY KEY,
        workspace TEXT NOT NULL,
        member TEXT,                       -- NULL for the lead
        kind TEXT NOT NULL CHECK (kind IN ('member_session', 'lead_session', 'aux_window')),
        tmux_session TEXT NOT NULL,
        tmux_window TEXT NOT NULL,
        argv TEXT NOT NULL,                -- JSON list; never contains secrets
        settings_path TEXT,
        started_at TEXT NOT NULL,
        ended_at TEXT,
        claude_session_id TEXT
    );
    CREATE INDEX launch_ws ON launch_record (workspace, ended_at);
    CREATE INDEX launch_claude ON launch_record (claude_session_id);

    CREATE TABLE observation (
        id TEXT PRIMARY KEY,
        launch_id TEXT REFERENCES launch_record (id),
        source TEXT NOT NULL,
        kind TEXT NOT NULL,
        received_at TEXT NOT NULL,
        prompt_id TEXT,
        origin TEXT,
        detail TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX obs_launch ON observation (launch_id, received_at);

    CREATE TABLE board_user (
        id TEXT PRIMARY KEY,
        username TEXT NOT NULL UNIQUE,     -- case-folded
        display_name TEXT NOT NULL,
        auth_method TEXT NOT NULL DEFAULT 'password',
        password_hash TEXT,
        external_subject TEXT,
        roles TEXT NOT NULL DEFAULT '[]',
        locale TEXT,                       -- NULL = follow the browser; else an active catalogue
        theme TEXT NOT NULL DEFAULT 'system' CHECK (theme IN ('system', 'light', 'dark')),
        is_owner INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        disabled_at TEXT
    );
    CREATE UNIQUE INDEX one_owner ON board_user (is_owner) WHERE is_owner = 1;

    CREATE TABLE auth_session (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES board_user (id),
        token_hash TEXT NOT NULL UNIQUE,
        csrf_token TEXT NOT NULL,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL,
        revoked_at TEXT,
        client TEXT NOT NULL DEFAULT ''
    );

    CREATE TABLE auth_failure (
        key TEXT PRIMARY KEY,
        count INTEGER NOT NULL,
        locked_until TEXT
    );

    CREATE TABLE card_view (
        user_id TEXT NOT NULL REFERENCES board_user (id),
        launch_id TEXT NOT NULL REFERENCES launch_record (id),
        last_opened_at TEXT NOT NULL,
        PRIMARY KEY (user_id, launch_id)
    );

    CREATE TABLE composer_entry (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES board_user (id),
        launch_id TEXT NOT NULL REFERENCES launch_record (id),
        sent_at TEXT NOT NULL,
        outcome TEXT NOT NULL CHECK (outcome IN (
            'delivered', 'refused_waiting', 'refused_offline', 'refused_unknown',
            'refused_disabled', 'failed')),
        text TEXT NOT NULL
    );
    """,
    2: """
    ALTER TABLE launch_record ADD COLUMN cwd TEXT;  -- folder the process was started in
    """,
    3: """
    -- The room (Constitution VI, the room exception): the user's room messages and the lead's
    -- final replies. Nothing else from any conversation is ever stored.
    CREATE TABLE room_message (
        id TEXT PRIMARY KEY,
        workspace TEXT NOT NULL,
        launch_id TEXT,
        author TEXT NOT NULL CHECK (author IN ('user', 'lead')),
        user_id TEXT,
        mentions TEXT NOT NULL DEFAULT '[]',
        text TEXT NOT NULL,
        truncated INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    );
    CREATE INDEX room_message_by_workspace ON room_message (workspace, created_at);
    """,
    4: """
    -- sha256 of the launch's hook secret: events count for a launch only with that secret.
    ALTER TABLE launch_record ADD COLUMN hook_token_hash TEXT;
    -- A lead reply that could not be delivered live (service down): shown as missed, not kept.
    ALTER TABLE room_message ADD COLUMN missed INTEGER NOT NULL DEFAULT 0;
    -- Composer entries keep who, where, when and the outcome; never the text (the room thread
    -- is the only place room text lives, under its retention and clear rules).
    ALTER TABLE composer_entry ADD COLUMN chars INTEGER;
    UPDATE composer_entry SET text = '';
    """,
    5: """
    -- One thread per session (Constitution VI v1.2.0, the conversation exception): "room" is the
    -- lead's, otherwise the member's name; authors now include member agents. origin: where the
    -- replied-to turn came from. SQLite cannot alter a CHECK, so the table is rebuilt.
    CREATE TABLE room_message_v5 (
        id TEXT PRIMARY KEY,
        workspace TEXT NOT NULL,
        thread TEXT NOT NULL DEFAULT 'room',
        launch_id TEXT,
        author TEXT NOT NULL CHECK (author IN ('user', 'lead', 'agent')),
        user_id TEXT,
        mentions TEXT NOT NULL DEFAULT '[]',
        text TEXT NOT NULL,
        truncated INTEGER NOT NULL DEFAULT 0,
        missed INTEGER NOT NULL DEFAULT 0,
        origin TEXT,
        created_at TEXT NOT NULL
    );
    INSERT INTO room_message_v5 (id, workspace, thread, launch_id, author, user_id, mentions,
        text, truncated, missed, origin, created_at)
        SELECT id, workspace, 'room', launch_id, author, user_id, mentions, text, truncated,
        missed, NULL, created_at FROM room_message;
    DROP TABLE room_message;
    ALTER TABLE room_message_v5 RENAME TO room_message;
    CREATE INDEX room_message_by_thread ON room_message (workspace, thread, created_at);
    """,
    6: """
    -- Each forwarded hook event has an id: a spool replayed twice never counts twice.
    ALTER TABLE observation ADD COLUMN event_id TEXT;
    CREATE UNIQUE INDEX observation_event ON observation (event_id) WHERE event_id IS NOT NULL;
    -- When the current conversation was bound: an older replayed announcement never rebinds.
    ALTER TABLE launch_record ADD COLUMN bound_at TEXT;
    """,
    7: """
    -- Answers to permission requests given from the board (Constitution IV, explicit-answer
    -- exception): who, which request, which decision, what happened. One answer per request.
    CREATE TABLE permission_answer (
        id TEXT PRIMARY KEY,
        request_id TEXT NOT NULL UNIQUE,
        launch_id TEXT NOT NULL REFERENCES launch_record (id),
        user_id TEXT NOT NULL REFERENCES board_user (id),
        decision TEXT NOT NULL CHECK (decision IN ('allow', 'deny')),
        outcome TEXT NOT NULL,
        answered_at TEXT NOT NULL
    );
    """,
    8: """
    -- A pending permission request's command (from Claude Code's hook) and the fingerprint of
    -- the dialog that showed it. An answer is sent only to that same dialog.
    CREATE TABLE pending_dialog (
        request_id TEXT PRIMARY KEY,
        launch_id TEXT NOT NULL,
        fingerprint TEXT,  -- set once the dialog showing this exact command was seen
        command TEXT NOT NULL,  -- from the PermissionRequest hook (Bash); deleted once not pending
        seen_at TEXT NOT NULL
    );
    """,
}

# Keys allowed inside observation.detail (contracts/hook-ingest.md). Anything else is dropped.
DETAIL_KEYS = frozenset(
    {"notification_type", "tool_name", "reason", "error", "source", "exit_code", "status"}
)


def new_id() -> str:
    return str(uuid.uuid7())


def now() -> str:
    """UTC timestamp, millisecond precision, ISO 8601."""
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _check_db_file(db_path: Path) -> None:
    """Never let SQLite follow a planted link or open a file someone else can read."""
    for p in (
        db_path,
        db_path.with_name(db_path.name + "-wal"),
        db_path.with_name(db_path.name + "-shm"),
    ):
        try:
            st = p.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            raise paths.UnsafeLocationError("not_a_real_file", p)
        if st.st_uid != os.getuid():
            raise paths.UnsafeLocationError("wrong_owner", p)
        if stat.S_IMODE(st.st_mode) & (stat.S_IRWXG | stat.S_IRWXO):
            raise paths.UnsafeLocationError("wrong_mode", p)


def connect(db_path: Path) -> sqlite3.Connection:
    paths.ensure_private_dir(db_path.parent)
    # Create the file owner-only before SQLite touches it (SQLite gives -wal/-shm the same
    # mode), so there is never a moment where it exists with looser permissions.
    with contextlib.suppress(FileExistsError):
        os.close(os.open(db_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600))
    _check_db_file(db_path)
    conn = sqlite3.connect(db_path, isolation_level=None, check_same_thread=False, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("PRAGMA foreign_keys=ON")
    # Deleted rows are overwritten in the database file, not just unlinked; the write-ahead log
    # is cleared after such deletions by repo._wipe (Constitution VI; akhiq T090 cycles 5-6).
    conn.execute("PRAGMA secure_delete=ON")
    # Switching to WAL and migrating can fail with "database is locked" without honouring the
    # busy timeout when several processes open a fresh file at once, so serialise that step.
    lock_fd = os.open(db_path.with_name(db_path.name + ".init-lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        conn.execute("PRAGMA journal_mode=WAL")
        migrate(conn)
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)
    return conn


def migrate(conn: sqlite3.Connection) -> None:
    """Apply pending migrations under the write lock, reading the version inside it, so two
    processes initialising a fresh database cannot both run the same migration."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        current = int(conn.execute("PRAGMA user_version").fetchone()[0])
        for version in range(current + 1, SCHEMA_VERSION + 1):
            for statement in _split(_MIGRATIONS[version]):
                conn.execute(statement)
            conn.execute(f"PRAGMA user_version={version}")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def _split(script: str) -> list[str]:
    out: list[str] = []
    buf = ""
    for line in script.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            out.append(buf.strip())
            buf = ""
    return [s for s in out if s]


def clean_detail(detail: dict[str, object]) -> str:
    """Serialise observation detail, keeping only allow-listed scalar fields."""
    kept = {
        k: v
        for k, v in detail.items()
        if k in DETAIL_KEYS and (v is None or isinstance(v, (str, int, bool)))
    }
    return json.dumps(kept, ensure_ascii=False, sort_keys=True)
