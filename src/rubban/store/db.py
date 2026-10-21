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
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from rubban import paths

SCHEMA_VERSION = 12

# launch_conversation.claude_session_id while a launch has not reported its session yet (part of
# the primary key, so it cannot be NULL). Never a real session id; ingest replaces it on binding.
NO_SESSION = ""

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
    9: """
    -- Conversations (002, research R1): Rubban's own identity for one line of work. The Claude
    -- session id is a fact about it, bound when known. History stays after renames, removals
    -- and project deletion, so workspace/member are plain text, not references.
    CREATE TABLE conversation (
        id TEXT PRIMARY KEY,
        workspace TEXT NOT NULL,
        member TEXT,                       -- NULL for the lead
        folder TEXT,                       -- NULL only for a migrated one no launch recorded
        worktree TEXT,
        title TEXT NOT NULL DEFAULT '' CHECK (length(title) <= 200),
        title_source TEXT NOT NULL CHECK (title_source IN ('first_message', 'user', 'migrated')),
        state TEXT NOT NULL CHECK (state IN ('running', 'stopped', 'archived')),
        start_mode TEXT NOT NULL DEFAULT 'normal' CHECK (start_mode IN ('normal', 'plan')),
        origin TEXT NOT NULL CHECK (origin IN (
            'new', 'branch', 'after_clear', 'plan_member', 'related', 'migrated')),
        origin_id TEXT REFERENCES conversation (id),
        claude_session_id TEXT,
        bound_at TEXT,
        bound_source TEXT CHECK (bound_source IN ('launch_flag', 'hook')),
        brief_revision_started INTEGER,    -- given at the first launch; never changes
        created_at TEXT NOT NULL,
        last_activity_at TEXT NOT NULL,
        pruned_at TEXT,
        resume_failed TEXT
    );
    CREATE INDEX conversation_by_ws ON conversation (workspace, last_activity_at DESC);
    CREATE INDEX conversation_by_member ON conversation (workspace, member, last_activity_at DESC);
    CREATE UNIQUE INDEX conversation_claude ON conversation (claude_session_id)
        WHERE claude_session_id IS NOT NULL;
    CREATE TRIGGER conversation_brief_immutable BEFORE UPDATE OF brief_revision_started
        ON conversation WHEN NEW.brief_revision_started IS NOT OLD.brief_revision_started
    BEGIN
        SELECT RAISE(ABORT, 'brief_revision_started is immutable');
    END;

    -- One running conversation per folder (R4): the primary key is the guarantee.
    CREATE TABLE folder_claim (
        folder TEXT NOT NULL PRIMARY KEY,
        conversation_id TEXT NOT NULL REFERENCES conversation (id),
        launch_id TEXT NOT NULL REFERENCES launch_record (id),
        claimed_at TEXT NOT NULL
    );
    CREATE INDEX folder_claim_by_launch ON folder_claim (launch_id);

    ALTER TABLE launch_record ADD COLUMN launch_mode TEXT
        CHECK (launch_mode IN ('new', 'resume', 'branch'));
    ALTER TABLE launch_record ADD COLUMN permission_mode TEXT;  -- latest reported by a hook
    ALTER TABLE launch_record ADD COLUMN permission_mode_at TEXT;
    ALTER TABLE launch_record ADD COLUMN brief_revision INTEGER;
    ALTER TABLE launch_record ADD COLUMN board_origin INTEGER NOT NULL DEFAULT 0;

    -- Which conversation each Claude session on a launch belongs to (R2): after /clear one
    -- launch carries two sessions, and every event is routed by its own session id.
    CREATE TABLE launch_conversation (
        launch_id TEXT NOT NULL REFERENCES launch_record (id),
        conversation_id TEXT NOT NULL REFERENCES conversation (id),
        claude_session_id TEXT NOT NULL,   -- NO_SESSION ('') until the launch reports one
        from_at TEXT NOT NULL,
        to_at TEXT,                        -- NULL while current
        PRIMARY KEY (launch_id, claude_session_id)
    );
    CREATE INDEX launch_conversation_by_conversation
        ON launch_conversation (conversation_id, from_at);

    -- Set on every new row by the store; nullable here only because SQLite cannot add a NOT
    -- NULL column without a default (the data migration below fills every 001 row).
    ALTER TABLE room_message ADD COLUMN conversation_id TEXT REFERENCES conversation (id);
    CREATE INDEX room_message_by_conversation ON room_message (conversation_id, created_at);
    ALTER TABLE observation ADD COLUMN claude_session_id TEXT;

    CREATE TABLE pin (
        user_id TEXT NOT NULL REFERENCES board_user (id),
        conversation_id TEXT NOT NULL REFERENCES conversation (id),
        pinned_at TEXT NOT NULL,
        PRIMARY KEY (user_id, conversation_id)
    );

    CREATE TABLE plan_review (
        id TEXT PRIMARY KEY,
        conversation_id TEXT NOT NULL REFERENCES conversation (id),
        user_id TEXT NOT NULL,
        reviewed_at TEXT NOT NULL,
        target_kind TEXT NOT NULL CHECK (target_kind IN ('reply', 'plan_file')),
        target_ref TEXT NOT NULL           -- room_message.id, or '<file name>@<sha256>'
    );
    CREATE UNIQUE INDEX plan_review_once
        ON plan_review (conversation_id, target_kind, target_ref, user_id);

    -- Copies of plan documents (Constitution VI, the plan exception); the file lives under
    -- <state>/plans/versions/<conversation_id>/<sha256>.md.
    CREATE TABLE plan_version (
        conversation_id TEXT NOT NULL REFERENCES conversation (id),
        sha256 TEXT NOT NULL,
        name TEXT NOT NULL,
        captured_at TEXT NOT NULL,
        size INTEGER NOT NULL,
        truncated INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (conversation_id, sha256)
    );

    -- What happened to a conversation and who asked. detail is small allow-listed JSON, never
    -- text from the conversation.
    CREATE TABLE lifecycle_event (
        id TEXT PRIMARY KEY,
        conversation_id TEXT NOT NULL REFERENCES conversation (id),
        at TEXT NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN (
            'started', 'resumed', 'branched', 'stopped', 'ended', 'archived', 'unarchived',
            'renamed', 'cleared', 'resume_failed', 'start_refused', 'plan_reviewed',
            'brief_changed', 'implementation_started')),
        user_id TEXT,                      -- NULL when observed rather than requested
        source TEXT NOT NULL CHECK (source IN ('board', 'cli', 'tmux') OR source LIKE 'hook:_%'),
        detail TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX lifecycle_by_conversation ON lifecycle_event (conversation_id, at);

    CREATE TABLE brief_revision (
        workspace TEXT NOT NULL,
        revision INTEGER NOT NULL,
        created_at TEXT NOT NULL,
        user_id TEXT,
        sha256 TEXT NOT NULL,              -- of the snapshot manifest
        PRIMARY KEY (workspace, revision)
    );

    -- last_activity_at follows record rows and lifecycle events, never tool events.
    CREATE TRIGGER room_message_activity AFTER INSERT ON room_message
        WHEN NEW.conversation_id IS NOT NULL
    BEGIN
        UPDATE conversation SET last_activity_at = NEW.created_at
            WHERE id = NEW.conversation_id AND last_activity_at < NEW.created_at;
    END;
    CREATE TRIGGER lifecycle_activity AFTER INSERT ON lifecycle_event
    BEGIN
        UPDATE conversation SET last_activity_at = NEW.at
            WHERE id = NEW.conversation_id AND last_activity_at < NEW.at;
    END;

    -- Search (R9): one content table, one row per kept message and per non-empty title, feeding
    -- an external-content FTS5 index. Triggers keep both in step, so a clear, retention or
    -- rename changes the index in the same transaction (FR-031).
    CREATE TABLE search_doc (
        rowid INTEGER PRIMARY KEY,
        kind TEXT NOT NULL CHECK (kind IN ('message', 'title')),
        ref_id TEXT NOT NULL,              -- room_message.id, or conversation.id for a title
        conversation_id TEXT,
        workspace TEXT NOT NULL,
        member TEXT,
        author TEXT,                       -- NULL for a title
        created_at TEXT NOT NULL,
        text TEXT NOT NULL
    );
    CREATE UNIQUE INDEX search_doc_ref ON search_doc (kind, ref_id);
    CREATE INDEX search_doc_by_time ON search_doc (workspace, created_at);
    CREATE VIRTUAL TABLE record_fts USING fts5(
        text, content='search_doc', content_rowid='rowid',
        tokenize='unicode61 remove_diacritics 0'
    );
    -- Deleted text leaves no tokens behind in the index (Constitution VI).
    INSERT INTO record_fts (record_fts, rank) VALUES ('secure-delete', 1);

    CREATE TRIGGER search_doc_ai AFTER INSERT ON search_doc
    BEGIN
        INSERT INTO record_fts (rowid, text) VALUES (NEW.rowid, NEW.text);
    END;
    CREATE TRIGGER search_doc_ad AFTER DELETE ON search_doc
    BEGIN
        INSERT INTO record_fts (record_fts, rowid, text) VALUES ('delete', OLD.rowid, OLD.text);
    END;
    CREATE TRIGGER search_doc_au AFTER UPDATE ON search_doc
    BEGIN
        INSERT INTO record_fts (record_fts, rowid, text) VALUES ('delete', OLD.rowid, OLD.text);
        INSERT INTO record_fts (rowid, text) VALUES (NEW.rowid, NEW.text);
    END;

    -- A message's member is its conversation's; a 001 row without one falls back to its thread.
    CREATE TRIGGER room_message_search_ai AFTER INSERT ON room_message
    BEGIN
        INSERT INTO search_doc (kind, ref_id, conversation_id, workspace, member, author,
            created_at, text)
        SELECT 'message', NEW.id, NEW.conversation_id, NEW.workspace,
            CASE WHEN NEW.conversation_id IS NOT NULL
                THEN (SELECT member FROM conversation WHERE id = NEW.conversation_id)
                WHEN NEW.thread = 'room' THEN NULL ELSE NEW.thread END,
            NEW.author, NEW.created_at, NEW.text;
    END;
    CREATE TRIGGER room_message_search_au AFTER UPDATE OF text, conversation_id ON room_message
    BEGIN
        DELETE FROM search_doc WHERE kind = 'message' AND ref_id = OLD.id;
        INSERT INTO search_doc (kind, ref_id, conversation_id, workspace, member, author,
            created_at, text)
        SELECT 'message', NEW.id, NEW.conversation_id, NEW.workspace,
            CASE WHEN NEW.conversation_id IS NOT NULL
                THEN (SELECT member FROM conversation WHERE id = NEW.conversation_id)
                WHEN NEW.thread = 'room' THEN NULL ELSE NEW.thread END,
            NEW.author, NEW.created_at, NEW.text;
    END;
    CREATE TRIGGER room_message_search_ad AFTER DELETE ON room_message
    BEGIN
        DELETE FROM search_doc WHERE kind = 'message' AND ref_id = OLD.id;
    END;

    CREATE TRIGGER conversation_search_ai AFTER INSERT ON conversation WHEN NEW.title != ''
    BEGIN
        INSERT INTO search_doc (kind, ref_id, conversation_id, workspace, member, author,
            created_at, text)
        VALUES ('title', NEW.id, NEW.id, NEW.workspace, NEW.member, NULL, NEW.created_at,
            NEW.title);
    END;
    CREATE TRIGGER conversation_search_au AFTER UPDATE OF title ON conversation
    BEGIN
        DELETE FROM search_doc WHERE kind = 'title' AND ref_id = OLD.id;
        INSERT INTO search_doc (kind, ref_id, conversation_id, workspace, member, author,
            created_at, text)
        SELECT 'title', NEW.id, NEW.id, NEW.workspace, NEW.member, NULL, NEW.created_at,
            NEW.title
        WHERE NEW.title != '';
    END;
    CREATE TRIGGER conversation_search_ad AFTER DELETE ON conversation
    BEGIN
        DELETE FROM search_doc WHERE kind = 'title' AND ref_id = OLD.id;
    END;
    """,
    10: """
    -- Every time a launch worked in a conversation (Codex final-7): launch_conversation keeps
    -- one row per Claude session (for routing), which an in-session /resume reopens; this keeps
    -- each activation as its own interval, so what a conversation owned stays known.
    CREATE TABLE launch_activation (
        launch_id TEXT NOT NULL REFERENCES launch_record (id),
        conversation_id TEXT NOT NULL REFERENCES conversation (id),
        from_at TEXT NOT NULL,
        to_at TEXT                         -- NULL while current
    );
    CREATE INDEX launch_activation_by_launch ON launch_activation (launch_id, from_at);
    INSERT INTO launch_activation (launch_id, conversation_id, from_at, to_at)
        SELECT launch_id, conversation_id, from_at, to_at FROM launch_conversation;
    CREATE TRIGGER launch_activation_opened AFTER INSERT ON launch_conversation
    BEGIN
        INSERT INTO launch_activation (launch_id, conversation_id, from_at, to_at)
        VALUES (NEW.launch_id, NEW.conversation_id, NEW.from_at, NEW.to_at);
    END;
    CREATE TRIGGER launch_activation_reopened AFTER UPDATE ON launch_conversation
        WHEN OLD.to_at IS NOT NULL AND NEW.to_at IS NULL
    BEGIN
        INSERT INTO launch_activation (launch_id, conversation_id, from_at, to_at)
        VALUES (NEW.launch_id, NEW.conversation_id, NEW.from_at, NULL);
    END;
    CREATE TRIGGER launch_activation_closed AFTER UPDATE ON launch_conversation
        WHEN OLD.to_at IS NULL AND NEW.to_at IS NOT NULL
    BEGIN
        UPDATE launch_activation SET to_at = NEW.to_at
            WHERE launch_id = NEW.launch_id AND conversation_id = NEW.conversation_id
            AND to_at IS NULL;
    END;
    CREATE TRIGGER launch_activation_bound AFTER UPDATE ON launch_conversation
        WHEN OLD.to_at IS NULL AND NEW.to_at IS NULL AND NEW.from_at IS NOT OLD.from_at
    BEGIN
        UPDATE launch_activation SET from_at = NEW.from_at
            WHERE launch_id = NEW.launch_id AND conversation_id = NEW.conversation_id
            AND to_at IS NULL;
    END;

    -- When the session's process was seen gone (pane dead), apart from ended_at: an exited
    -- session keeps its Offline card (ended_at stays NULL) while its leftovers can be cleaned
    -- (Codex final-9).
    ALTER TABLE launch_record ADD COLUMN exited_at TEXT;
    """,
    # 11: no schema change. Claims recorded before canonical_folder knew about case are respelt
    # once (migrate_v11_data), instead of on every claim lookup (review W12).
    11: "",
    # 12 (005): who ended a launch, set with ended_at only by a Rubban stop action (`rub down`,
    # the board's stop), so "Stopped" is an observation. NULL for any other end and for every
    # row from before (not known to be a Rubban stop).
    12: """
    ALTER TABLE launch_record ADD COLUMN ended_by TEXT CHECK (ended_by IN ('cli', 'board'));
    """,
}

# Keys allowed inside observation.detail (contracts/hook-ingest.md). Anything else is dropped.
DETAIL_KEYS = frozenset(
    {
        "notification_type",
        "tool_name",
        "reason",
        "error",
        "source",
        "exit_code",
        "status",
        "refused",
    }  # 002: why a v2 event was not bound (launch_mismatch, session_mismatch)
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
            if (data := _DATA_MIGRATIONS.get(version)) is not None:
                data(conn)
            conn.execute(f"PRAGMA user_version={version}")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def migrate_v9_data(conn: sqlite3.Connection) -> None:
    """Research R11: give every 001 session a conversation, without creating or losing a message.

    One ``migrated`` conversation per (workspace, member-or-lead) found in thread messages or in
    member/lead launches; every such launch linked to it; the conversation bound to its most
    recent launch's Claude id (what a resume continues); a folder claim for each launch still
    running. Auxiliary windows get nothing. Safe to run again: existing rows are reused."""
    groups: dict[tuple[str, str | None], dict[str, list[sqlite3.Row]]] = {}
    for r in conn.execute(
        "SELECT workspace, thread, MIN(created_at) AS first, MAX(created_at) AS last"
        " FROM room_message GROUP BY workspace, thread"
    ):
        member = None if r["thread"] == "room" else r["thread"]
        groups.setdefault((r["workspace"], member), {"threads": [], "launches": []})
        groups[(r["workspace"], member)]["threads"].append(r)
    for r in conn.execute(
        "SELECT * FROM launch_record WHERE kind IN ('member_session', 'lead_session')"
        " ORDER BY started_at, id"
    ):
        member = r["member"] if r["kind"] == "member_session" else None
        groups.setdefault((r["workspace"], member), {"threads": [], "launches": []})
        groups[(r["workspace"], member)]["launches"].append(r)

    for (workspace, member), found in groups.items():
        launches, threads = found["launches"], found["threads"]
        times = [t["first"] for t in threads] + [t["last"] for t in threads]
        times += [x for lr in launches for x in (lr["started_at"], lr["ended_at"]) if x]
        latest = launches[-1] if launches else None
        claude = latest["claude_session_id"] if latest is not None else None
        if (
            claude is not None
            and conn.execute(
                "SELECT 1 FROM conversation WHERE claude_session_id = ?", (claude,)
            ).fetchone()
        ):
            claude = None  # already another conversation's: never bind one id twice
        existing = conn.execute(
            "SELECT id FROM conversation WHERE workspace = ? AND member IS ?"
            " AND origin = 'migrated'",
            (workspace, member),
        ).fetchone()
        if existing is not None:
            cid = existing["id"]
        else:
            cid = new_id()
            running = any(lr["ended_at"] is None for lr in launches)
            conn.execute(
                "INSERT INTO conversation (id, workspace, member, folder, title, title_source,"
                " state, start_mode, origin, claude_session_id, bound_at, bound_source,"
                " created_at, last_activity_at) VALUES"
                " (?, ?, ?, ?, ?, 'migrated', ?, 'normal', 'migrated', ?, ?, ?, ?, ?)",
                (cid, workspace, member, latest["cwd"] if latest is not None else None,
                 member or "",  # the lead's title comes from a catalogue key on display
                 "running" if running else "stopped", claude,
                 latest["bound_at"] if claude and latest is not None else None,
                 "hook" if claude else None, min(times), max(times)),
            )  # fmt: skip
        for lr in launches:
            conn.execute(
                "INSERT OR IGNORE INTO launch_conversation (launch_id, conversation_id,"
                " claude_session_id, from_at, to_at) VALUES (?, ?, ?, ?, ?)",
                (lr["id"], cid, lr["claude_session_id"] or NO_SESSION,
                 lr["bound_at"] or lr["started_at"], lr["ended_at"]),
            )  # fmt: skip
        # Newest first, so if two old launches still claim one folder the newest keeps it; the
        # reconciler's first tick releases any whose pane is dead.
        for lr in reversed(launches):
            if lr["ended_at"] is None and lr["cwd"]:
                conn.execute(
                    "INSERT OR IGNORE INTO folder_claim (folder, conversation_id, launch_id,"
                    " claimed_at) VALUES (?, ?, ?, ?)",
                    (os.path.realpath(lr["cwd"]), cid, lr["id"], now()),
                )
        for t in threads:
            conn.execute(  # fires the search trigger: every kept message becomes searchable
                "UPDATE room_message SET conversation_id = ?"
                " WHERE workspace = ? AND thread = ? AND conversation_id IS NULL",
                (cid, workspace, t["thread"]),
            )


# Data steps run after a version's SQL, in the same transaction.
def migrate_v11_data(conn: sqlite3.Connection) -> None:
    from rubban.store import repo  # repo builds on this module: imported only when it runs

    repo.normalise_claims(conn)


_DATA_MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {
    9: migrate_v9_data,
    11: migrate_v11_data,
}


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
