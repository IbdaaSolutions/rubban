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

SCHEMA_VERSION = 26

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
    # 13 (006): saved prompts, image attachments and session locks (006 data-model.md).
    13: """
    -- Shared prompts that fill the board's message box; never sent by themselves. Kept per
    -- project, so workspace and member are plain text (removing a member leaves them inert).
    CREATE TABLE saved_prompt (
        id TEXT PRIMARY KEY,
        workspace TEXT NOT NULL,
        scope TEXT NOT NULL CHECK (scope IN ('project', 'member', 'lead')),
        member TEXT CHECK ((member IS NOT NULL) = (scope = 'member')),
        label TEXT NOT NULL CHECK (length(label) BETWEEN 1 AND 80),
        -- 8000 is composer.MAX_CHARS: a saved prompt must fit one message. Change both.
        text TEXT NOT NULL CHECK (length(text) BETWEEN 1 AND 8000),
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_by TEXT,
        updated_at TEXT
    );
    CREATE INDEX saved_prompt_by_scope ON saved_prompt (workspace, scope, member);

    -- An image the owner attached to a board message. The file is
    -- <state>/attachments/<conversation_id>/<id>.<ext>; name is for display only, never a path.
    -- uploaded -> sending (reserved by one compose) -> sent (with its message), or back.
    -- message_id is not a reference: retention removes messages, and a sweep then removes the
    -- attachments left without one (and their files).
    CREATE TABLE attachment (
        id TEXT PRIMARY KEY,
        conversation_id TEXT NOT NULL REFERENCES conversation (id) ON DELETE CASCADE,
        launch_id TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('uploaded', 'sending', 'sent')),
        message_id TEXT CHECK ((message_id IS NOT NULL) = (state = 'sent')),
        reserved_at TEXT,                  -- when a compose took it (stale ones go back)
        uploaded_by TEXT NOT NULL,
        uploaded_at TEXT NOT NULL,
        media_type TEXT NOT NULL
            CHECK (media_type IN ('image/png', 'image/jpeg', 'image/gif', 'image/webp')),
        size INTEGER NOT NULL CHECK (size BETWEEN 1 AND 10485760),
        name TEXT NOT NULL CHECK (length(name) <= 120)
    );
    CREATE INDEX attachment_by_conversation ON attachment (conversation_id);
    CREATE INDEX attachment_by_message ON attachment (message_id);

    -- Who locked a conversation against typing from the board, and who unlocked it. The open
    -- lock is the row not yet unlocked; history is kept for the timeline (006 FR-008).
    CREATE TABLE session_lock (
        id TEXT PRIMARY KEY,
        conversation_id TEXT NOT NULL REFERENCES conversation (id) ON DELETE CASCADE,
        locked_by TEXT NOT NULL,
        locked_at TEXT NOT NULL,
        unlocked_by TEXT,
        unlocked_at TEXT,
        CHECK ((unlocked_by IS NULL) = (unlocked_at IS NULL))
    );
    CREATE UNIQUE INDEX session_lock_open ON session_lock (conversation_id)
        WHERE unlocked_at IS NULL;

    -- NULL for every message but the "continue" a Retry press sends.
    ALTER TABLE room_message ADD COLUMN kind TEXT CHECK (kind IS NULL OR kind = 'retry');
    """,
    # 14 (008): usage readings from Claude Code's status line (008 data-model.md, research U4).
    # Numbers only: no text, no path. Field rules are checked at ingest (research U3).
    14: """
    -- What the launch's status line was decided to be (research U2, C13). NULL: a launch from
    -- before v14 (shown as "started before").
    ALTER TABLE launch_record ADD COLUMN statusline TEXT CHECK (statusline IN (
        'installed', 'too_old', 'owner_off', 'owner_unsupported', 'managed'));

    -- The newest reading per Claude session id (cumulative values survive a resume, U1).
    CREATE TABLE usage_sample (
        session_id TEXT PRIMARY KEY,
        launch_id TEXT NOT NULL REFERENCES launch_record (id) ON DELETE CASCADE,
        conversation_id TEXT REFERENCES conversation (id) ON DELETE CASCADE,  -- NULL: unbound
        at TEXT NOT NULL,
        model TEXT,
        effort TEXT,
        version TEXT,
        cost_usd REAL CHECK (cost_usd IS NULL OR cost_usd >= 0),
        lines_added INTEGER,
        lines_removed INTEGER,
        duration_ms INTEGER,
        context_size INTEGER,
        context_tokens INTEGER,
        context_pct INTEGER CHECK (context_pct IS NULL OR context_pct BETWEEN 0 AND 100),
        cur_input INTEGER,
        cur_output INTEGER,
        cur_cache_write INTEGER,
        cur_cache_read INTEGER,
        five_pct INTEGER CHECK (five_pct IS NULL OR five_pct BETWEEN 0 AND 100),
        five_resets_at INTEGER,            -- epoch seconds
        week_pct INTEGER CHECK (week_pct IS NULL OR week_pct BETWEEN 0 AND 100),
        week_resets_at INTEGER,
        baseline INTEGER NOT NULL DEFAULT 0 CHECK (baseline IN (0, 1))  -- a branch's first row
    );
    CREATE INDEX usage_sample_by_conversation ON usage_sample (conversation_id);
    CREATE INDEX usage_sample_by_launch ON usage_sample (launch_id);

    -- What each session added per host-local day and model: daily AMOUNTS, not cumulative
    -- values (research U9). usage_sample keeps the cumulative values they are measured from.
    CREATE TABLE usage_daily (
        session_id TEXT NOT NULL,
        day TEXT NOT NULL,                 -- YYYY-MM-DD, the host's local date when received
        model TEXT NOT NULL DEFAULT '',    -- '' when not reported
        utc_offset_min INTEGER NOT NULL,
        conversation_id TEXT REFERENCES conversation (id) ON DELETE CASCADE,
        launch_id TEXT NOT NULL REFERENCES launch_record (id) ON DELETE CASCADE,
        workspace TEXT NOT NULL,
        member TEXT,                       -- NULL for the lead
        at TEXT NOT NULL,                  -- the last update that day
        cost_usd REAL CHECK (cost_usd IS NULL OR cost_usd >= 0),
        lines_added INTEGER,
        lines_removed INTEGER,
        duration_ms INTEGER,
        PRIMARY KEY (session_id, day, model)
    );
    CREATE INDEX usage_daily_by_day ON usage_daily (day);
    CREATE INDEX usage_daily_by_workspace ON usage_daily (workspace, day);
    CREATE INDEX usage_daily_by_conversation ON usage_daily (conversation_id);

    -- The account's plan windows, newest reading only (they are account-wide).
    CREATE TABLE plan_usage (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        at TEXT NOT NULL,
        launch_id TEXT REFERENCES launch_record (id) ON DELETE SET NULL,  -- NULL once cleared
        five_pct INTEGER CHECK (five_pct IS NULL OR five_pct BETWEEN 0 AND 100),
        five_resets_at INTEGER,
        week_pct INTEGER CHECK (week_pct IS NULL OR week_pct BETWEEN 0 AND 100),
        week_resets_at INTEGER
    );
    """,
    # 15 (007): the partner shell's launch kind, the settings record, file versions, notes and
    # marks (007 data-model.md; research W1, W6, W9.6). Nothing here is read from a member.
    15: """
    -- SQLite cannot alter a CHECK, so launch_record is rebuilt (as room_message was in v5) with
    -- every column, CHECK and index it had. Other tables reference it, so this version runs with
    -- foreign keys off (_REBUILDS): ids are copied unchanged and nothing cascades.
    CREATE TABLE launch_record_v15 (
        id TEXT PRIMARY KEY,
        workspace TEXT NOT NULL,
        member TEXT,                       -- NULL for the lead
        kind TEXT NOT NULL CHECK (kind IN (
            'member_session', 'lead_session', 'aux_window', 'partner_shell')),
        tmux_session TEXT NOT NULL,
        tmux_window TEXT NOT NULL,
        argv TEXT NOT NULL,                -- JSON list; never contains secrets
        settings_path TEXT,
        started_at TEXT NOT NULL,
        ended_at TEXT,
        claude_session_id TEXT,
        cwd TEXT,
        hook_token_hash TEXT,
        bound_at TEXT,
        launch_mode TEXT CHECK (launch_mode IN ('new', 'resume', 'branch')),
        permission_mode TEXT,
        permission_mode_at TEXT,
        brief_revision INTEGER,
        board_origin INTEGER NOT NULL DEFAULT 0,
        exited_at TEXT,
        ended_by TEXT CHECK (ended_by IN ('cli', 'board')),
        statusline TEXT CHECK (statusline IN (
            'installed', 'too_old', 'owner_off', 'owner_unsupported', 'managed'))
    );
    INSERT INTO launch_record_v15 (id, workspace, member, kind, tmux_session, tmux_window, argv,
        settings_path, started_at, ended_at, claude_session_id, cwd, hook_token_hash, bound_at,
        launch_mode, permission_mode, permission_mode_at, brief_revision, board_origin,
        exited_at, ended_by, statusline)
        SELECT id, workspace, member, kind, tmux_session, tmux_window, argv, settings_path,
        started_at, ended_at, claude_session_id, cwd, hook_token_hash, bound_at, launch_mode,
        permission_mode, permission_mode_at, brief_revision, board_origin, exited_at, ended_by,
        statusline FROM launch_record;
    DROP TABLE launch_record;
    ALTER TABLE launch_record_v15 RENAME TO launch_record;
    CREATE INDEX launch_ws ON launch_record (workspace, ended_at);
    CREATE INDEX launch_claude ON launch_record (claude_session_id);

    -- Who changed a project setting from the board, and when (research W1). value is JSON.
    CREATE TABLE settings_change (
        id TEXT PRIMARY KEY,
        workspace TEXT NOT NULL,
        key TEXT NOT NULL,
        value TEXT NOT NULL,
        user_id TEXT,
        at TEXT NOT NULL
    );
    CREATE INDEX settings_change_by_ws ON settings_change (workspace, at);

    -- A (modified time, size) a reply's named file had when Rubban saw it (W9.7). Rubban never
    -- copies the file: only the version that still matches it can be shown. At most 20 per
    -- (conversation, rel), evicting only versions with no notes or mark (W9.6). message_id is
    -- not a reference: retention removes messages.
    CREATE TABLE file_version (
        id TEXT PRIMARY KEY,
        conversation_id TEXT NOT NULL REFERENCES conversation (id) ON DELETE CASCADE,
        rel TEXT NOT NULL CHECK (length(rel) BETWEEN 1 AND 4096),
        mtime_ns INTEGER NOT NULL,
        size INTEGER NOT NULL CHECK (size >= 0),
        first_seen_at TEXT NOT NULL,
        message_id TEXT,
        UNIQUE (conversation_id, rel, mtime_ns, size)
    );
    CREATE INDEX file_version_by_rel ON file_version (conversation_id, rel, first_seen_at);

    -- A note pinned on one version, kept as typed; sent only by a press (W3, W9.9):
    -- unsent -> sending (reserved by one Send) -> sent, or back to unsent.
    CREATE TABLE file_note (
        id TEXT PRIMARY KEY,
        conversation_id TEXT NOT NULL REFERENCES conversation (id) ON DELETE CASCADE,
        rel TEXT NOT NULL,
        version_id TEXT NOT NULL REFERENCES file_version (id),
        state TEXT NOT NULL DEFAULT 'unsent' CHECK (state IN ('unsent', 'sending', 'sent')),
        kind TEXT NOT NULL CHECK (kind IN ('image', 'video', 'pdf', 'text', 'other')),
        x_pct REAL NOT NULL CHECK (x_pct BETWEEN 0 AND 100),
        y_pct REAL NOT NULL CHECK (y_pct BETWEEN 0 AND 100),
        t_ms INTEGER CHECK (t_ms IS NULL OR t_ms >= 0),
        page INTEGER CHECK (page IS NULL OR page >= 1),
        text TEXT NOT NULL CHECK (length(text) BETWEEN 1 AND 1000),
        author TEXT NOT NULL,
        created_at TEXT NOT NULL,
        sent_at TEXT CHECK ((sent_at IS NOT NULL) = (state = 'sent'))
    );
    CREATE INDEX file_note_by_version ON file_note (version_id, state);
    CREATE INDEX file_note_by_file ON file_note (conversation_id, rel, state);

    -- Approved or Needs changes on one version; shown, never sent (US1 scenario 3).
    CREATE TABLE file_mark (
        conversation_id TEXT NOT NULL REFERENCES conversation (id) ON DELETE CASCADE,
        rel TEXT NOT NULL,
        version_id TEXT NOT NULL REFERENCES file_version (id),
        mark TEXT NOT NULL CHECK (mark IN ('approved', 'changes')),
        user_id TEXT NOT NULL,
        at TEXT NOT NULL,
        PRIMARY KEY (conversation_id, version_id)
    );
    """,
    # 16 (010): each user's board palette. SQLite adds a column with a constant default and a
    # CHECK in place, so every existing row keeps its data and reads 'ember'; no rebuild.
    16: """
    ALTER TABLE board_user ADD COLUMN palette TEXT NOT NULL DEFAULT 'ember'
        CHECK (palette IN ('ember', 'slate', 'tide'));
    """,
    # 17 (010 review): the hook event that last reported a launch's permission mode, so the badge
    # names its source as every other state does ("hook:Stop"). NULL for a mode recorded before.
    17: """
    ALTER TABLE launch_record ADD COLUMN permission_mode_event TEXT;
    """,
    # 18 (009): one line typed in a rub console (FR-006), never its output. A run line is written
    # before its command starts (exit_code NULL until it ends, and NULL when no status was ever
    # observed); a refused line keeps no text, only its reason and, when the first word is a rub
    # command, that word. user_id is no reference: removing a user keeps the record.
    18: """
    CREATE TABLE console_line (
        id TEXT PRIMARY KEY,
        at TEXT NOT NULL,
        user_id TEXT,
        address TEXT NOT NULL,
        workspace TEXT,
        target TEXT,
        outcome TEXT NOT NULL CHECK (outcome IN ('ran', 'refused')),
        argv TEXT,
        exit_code INTEGER,
        reason TEXT,
        command TEXT,
        CHECK ((outcome = 'ran') = (argv IS NOT NULL)),
        CHECK ((outcome = 'refused') = (reason IS NOT NULL)),
        CHECK (outcome = 'ran' OR exit_code IS NULL)
    );
    CREATE INDEX console_line_at ON console_line (at);
    """,
    # 19 (011): conversations as tickets (data-model.md). A ticket groups one line of work's
    # conversations, one thread per agent; its reference is the project's prefix and its number,
    # which is never reused. ticket_prefix reserves every prefix a project has used, for good, so
    # an old reference can never come to name another project's ticket (FR-003). Events and
    # requests keep no text from any conversation.
    19: """
    CREATE TABLE ticket (
        id TEXT PRIMARY KEY,
        workspace TEXT NOT NULL,
        number INTEGER NOT NULL CHECK (number >= 1),
        title TEXT NOT NULL DEFAULT '' CHECK (length(title) <= 200),
        title_source TEXT NOT NULL DEFAULT 'first_message'
            CHECK (title_source IN ('first_message', 'session', 'user', 'migrated')),
        title_settled INTEGER NOT NULL DEFAULT 0 CHECK (title_settled IN (0, 1)),
        title_replies INTEGER NOT NULL DEFAULT 0 CHECK (title_replies BETWEEN 0 AND 3),
        state TEXT NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'closed', 'archived')),
        started_agent TEXT NOT NULL,       -- '' for the lead, else the member's name
        lead_may_add INTEGER CHECK (lead_may_add IN (0, 1)),  -- NULL: the project's setting
        bootstrap INTEGER NOT NULL DEFAULT 0 CHECK (bootstrap IN (0, 1)),
        created_at TEXT NOT NULL,
        last_activity_at TEXT NOT NULL,
        closed_at TEXT,
        UNIQUE (workspace, number)
    );
    CREATE INDEX ticket_by_ws ON ticket (workspace, state, last_activity_at DESC);

    CREATE TABLE ticket_counter (
        workspace TEXT PRIMARY KEY,
        next_number INTEGER NOT NULL CHECK (next_number >= 1)
    );

    CREATE TABLE ticket_prefix (
        prefix TEXT PRIMARY KEY,
        workspace TEXT NOT NULL,
        first_used_at TEXT NOT NULL
    );

    CREATE TABLE ticket_agent (
        ticket_id TEXT NOT NULL REFERENCES ticket (id) ON DELETE CASCADE,
        agent TEXT NOT NULL,               -- '' for the lead
        added_at TEXT NOT NULL,
        added_by TEXT NOT NULL CHECK (added_by IN ('start', 'user', 'lead')),
        added_how TEXT NOT NULL CHECK (added_how IN (
            'started', 'mention', 'choice', 'lead_request', 'migrated')),
        user_id TEXT,
        removed_at TEXT,
        PRIMARY KEY (ticket_id, agent)
    );

    CREATE TABLE ticket_event (
        id TEXT PRIMARY KEY,
        ticket_id TEXT NOT NULL REFERENCES ticket (id) ON DELETE CASCADE,
        at TEXT NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN (
            'created', 'agent_added', 'agent_removed', 'agent_requested', 'request_approved',
            'request_declined', 'request_expired', 'switched', 'alongside', 'renamed',
            'resumed_in', 'title_proposed', 'title_settled', 'closed', 'reopened', 'archived',
            'unarchived')),
        agent TEXT,
        user_id TEXT,
        source TEXT NOT NULL CHECK (source IN ('board', 'cli', 'lead') OR source LIKE 'hook:_%'),
        detail TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX ticket_event_by_ticket ON ticket_event (ticket_id, at);

    CREATE TABLE agent_request (
        id TEXT PRIMARY KEY,
        ticket_id TEXT NOT NULL REFERENCES ticket (id) ON DELETE CASCADE,
        agent TEXT NOT NULL,
        launch_id TEXT NOT NULL REFERENCES launch_record (id),
        state TEXT NOT NULL DEFAULT 'pending'
            CHECK (state IN ('pending', 'approved', 'declined', 'expired')),
        choice TEXT CHECK (choice IN ('start', 'switch', 'alongside')),
        requested_at TEXT NOT NULL,
        decided_at TEXT,
        decided_by TEXT,
        CHECK ((state = 'pending') = (decided_at IS NULL))
    );
    CREATE UNIQUE INDEX agent_request_pending ON agent_request (ticket_id, agent)
        WHERE state = 'pending';

    ALTER TABLE conversation ADD COLUMN ticket_id TEXT REFERENCES ticket (id);
    ALTER TABLE conversation ADD COLUMN thread_ref TEXT NOT NULL DEFAULT '';
    CREATE UNIQUE INDEX conversation_thread ON conversation (ticket_id, thread_ref)
        WHERE ticket_id IS NOT NULL;
    ALTER TABLE launch_record ADD COLUMN session_name TEXT;  -- the --name given, its address
    """,
    # 20 (011, D-30): several running conversations may share a folder, up to the project's
    # limit, which the store checks inside the launch transaction (repo.claim_folder). The
    # guarantee moves from "one row per folder" to "one row per running conversation". Nothing
    # references this table, so it is rebuilt in place.
    20: """
    CREATE TABLE folder_claim_v20 (
        conversation_id TEXT PRIMARY KEY REFERENCES conversation (id),
        folder TEXT NOT NULL,
        launch_id TEXT NOT NULL REFERENCES launch_record (id),
        claimed_at TEXT NOT NULL
    );
    INSERT OR IGNORE INTO folder_claim_v20 (conversation_id, folder, launch_id, claimed_at)
        SELECT conversation_id, folder, launch_id, claimed_at FROM folder_claim
        ORDER BY claimed_at DESC;
    DROP TABLE folder_claim;
    ALTER TABLE folder_claim_v20 RENAME TO folder_claim;
    CREATE INDEX folder_claim_by_launch ON folder_claim (launch_id);
    CREATE INDEX folder_claim_by_folder ON folder_claim (folder);
    """,
    # 21 (012): projects and agents set up and managed from the board (012 data-model.md). New
    # tables arrive empty; no data step. Names stay in their columns: a rename rewrites them
    # (research R1, repo.rename_agent) and an alias keeps the old name's links working.
    21: """
    -- Folders the owner allowed a scan in, resolved (research R7). added_by: board_user.id, NULL
    -- from the CLI.
    CREATE TABLE scan_folder (
        path TEXT PRIMARY KEY,
        added_by TEXT,
        source TEXT NOT NULL CHECK (source IN ('board', 'cli')),
        added_at TEXT NOT NULL
    );

    -- The first-start setup link (research R5): only the secret's SHA-256, at most one row,
    -- replaced on each issue.
    CREATE TABLE setup_token (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        token_hash BLOB NOT NULL,
        issued_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,          -- issued_at + 15 min
        used_at TEXT
    );

    -- A renamed agent's former name, so old links and thread refs resolve to its current name;
    -- agent_id is the member's id in the project file (research R1).
    CREATE TABLE agent_alias (
        workspace TEXT NOT NULL,
        old_name TEXT NOT NULL,
        agent_id TEXT NOT NULL,
        renamed_at TEXT NOT NULL,
        PRIMARY KEY (workspace, old_name)
    );

    -- Labels a removed agent's kept records until retention or a purge deletes them (R9, R10).
    CREATE TABLE removed_agent (
        workspace TEXT NOT NULL,
        name TEXT NOT NULL,
        agent_id TEXT NOT NULL,
        removed_at TEXT NOT NULL,
        removed_by TEXT,                   -- board_user.id, NULL from the CLI
        PRIMARY KEY (workspace, agent_id)
    );

    -- A removed project, with the retention it had, so its records age with no project file;
    -- its name and prefix stay reserved while this row exists (R9, FR-024).
    CREATE TABLE removed_project (
        name TEXT PRIMARY KEY,
        prefix TEXT NOT NULL,
        history_max_age_days INTEGER,
        history_max_messages INTEGER,
        removed_at TEXT NOT NULL,
        removed_by TEXT
    );

    -- The newest look at an agent's (or, agent '', the lead's) folder, with when (FR-018).
    CREATE TABLE folder_observation (
        workspace TEXT NOT NULL,
        agent TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('present', 'missing', 'unreadable', 'refused')),
        signals TEXT NOT NULL,             -- JSON list, as detected
        inherited TEXT NOT NULL,           -- JSON list of {path, decided, excludable}
        seen_before TEXT NOT NULL CHECK (seen_before IN ('yes', 'no', 'unknown')),
        observed_at TEXT NOT NULL,
        PRIMARY KEY (workspace, agent)
    );

    -- A removed agent left in a shared ticket after its records were deleted (FR-031).
    ALTER TABLE ticket_agent ADD COLUMN removed INTEGER NOT NULL DEFAULT 0
        CHECK (removed IN (0, 1));
    -- The lead's roster at launch, for "roster changed since start" (FR-036).
    ALTER TABLE launch_record ADD COLUMN roster_hash TEXT;
    -- Where a settings change came from (FR-028). NULL: recorded before v21, not known.
    ALTER TABLE settings_change ADD COLUMN source TEXT CHECK (source IN ('board', 'cli'));
    """,
    # 22 (013): how a conversation ended. A closed or archived ticket has one current outcome,
    # NULL while open; the note is the user's (or the Lead's suggested) own words, kept like a
    # title and cleared with the ticket's records; events keep only the outcome word, the
    # replacing ticket's id and the period (Constitution VI). The current Lead suggestion lives
    # on the row too. ticket_event is rebuilt for its new kinds and the ``rubban`` source
    # (CHECKs cannot be altered); nothing references it. Tickets closed before this get
    # ``not_recorded``, never a guess (Constitution V).
    22: """
    ALTER TABLE ticket ADD COLUMN outcome TEXT
        CHECK (outcome IN ('done', 'dropped', 'replaced', 'inactive', 'not_recorded'));
    ALTER TABLE ticket ADD COLUMN outcome_note TEXT CHECK (length(outcome_note) <= 500);
    ALTER TABLE ticket ADD COLUMN outcome_ticket TEXT REFERENCES ticket (id) ON DELETE SET NULL;
    ALTER TABLE ticket ADD COLUMN outcome_days INTEGER CHECK (outcome_days BETWEEN 1 AND 365);
    ALTER TABLE ticket ADD COLUMN outcome_source TEXT
        CHECK (outcome_source IN ('board', 'cli', 'rubban', 'migrated'));
    ALTER TABLE ticket ADD COLUMN outcome_suggested INTEGER NOT NULL DEFAULT 0
        CHECK (outcome_suggested IN (0, 1));
    ALTER TABLE ticket ADD COLUMN outcome_at TEXT;
    ALTER TABLE ticket ADD COLUMN suggested_outcome TEXT
        CHECK (suggested_outcome IN ('done', 'dropped', 'replaced'));
    ALTER TABLE ticket ADD COLUMN suggested_note TEXT CHECK (length(suggested_note) <= 500);
    ALTER TABLE ticket ADD COLUMN suggested_ticket TEXT REFERENCES ticket (id) ON DELETE SET NULL;
    ALTER TABLE ticket ADD COLUMN suggested_at TEXT;
    UPDATE ticket SET outcome = 'not_recorded', outcome_source = 'migrated',
        outcome_at = COALESCE(closed_at, last_activity_at)
        WHERE state IN ('closed', 'archived');

    CREATE TABLE ticket_event_v22 (
        id TEXT PRIMARY KEY,
        ticket_id TEXT NOT NULL REFERENCES ticket (id) ON DELETE CASCADE,
        at TEXT NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN (
            'created', 'agent_added', 'agent_removed', 'agent_requested', 'request_approved',
            'request_declined', 'request_expired', 'switched', 'alongside', 'renamed',
            'resumed_in', 'title_proposed', 'title_settled', 'closed', 'reopened', 'archived',
            'unarchived', 'outcome_set', 'outcome_cleared', 'close_suggested',
            'suggestion_dismissed')),
        agent TEXT,
        user_id TEXT,
        source TEXT NOT NULL
            CHECK (source IN ('board', 'cli', 'lead', 'rubban') OR source LIKE 'hook:_%'),
        detail TEXT NOT NULL DEFAULT '{}'
    );
    INSERT INTO ticket_event_v22 (rowid, id, ticket_id, at, kind, agent, user_id, source, detail)
        SELECT rowid, id, ticket_id, at, kind, agent, user_id, source, detail FROM ticket_event;
    DROP TABLE ticket_event;
    ALTER TABLE ticket_event_v22 RENAME TO ticket_event;
    CREATE INDEX ticket_event_by_ticket ON ticket_event (ticket_id, at);
    """,
    # 23: the Comic palette. A column's CHECK cannot be altered, so a new column with the wider
    # CHECK takes every user's palette, the old one is dropped and the new one takes its name;
    # board_user itself is never rebuilt, so nothing that references it is touched.
    23: """
    ALTER TABLE board_user ADD COLUMN palette_v23 TEXT NOT NULL DEFAULT 'ember'
        CHECK (palette_v23 IN ('ember', 'slate', 'tide', 'comic'));
    UPDATE board_user SET palette_v23 = palette;
    ALTER TABLE board_user DROP COLUMN palette;
    ALTER TABLE board_user RENAME COLUMN palette_v23 TO palette;
    """,
    # 24: the Pop palette, the same way.
    24: """
    ALTER TABLE board_user ADD COLUMN palette_v24 TEXT NOT NULL DEFAULT 'ember'
        CHECK (palette_v24 IN ('ember', 'slate', 'tide', 'comic', 'pop'));
    UPDATE board_user SET palette_v24 = palette;
    ALTER TABLE board_user DROP COLUMN palette;
    ALTER TABLE board_user RENAME COLUMN palette_v24 TO palette;
    """,
    # 25: the comic look becomes its own choice, on top of any palette (``comic``); the Comic
    # palette, now only colours, is renamed Candy. A user who had Comic or Pop keeps the look.
    25: """
    ALTER TABLE board_user ADD COLUMN comic INTEGER NOT NULL DEFAULT 0 CHECK (comic IN (0, 1));
    UPDATE board_user SET comic = 1 WHERE palette IN ('comic', 'pop');
    ALTER TABLE board_user ADD COLUMN palette_v25 TEXT NOT NULL DEFAULT 'ember'
        CHECK (palette_v25 IN ('ember', 'slate', 'tide', 'candy', 'pop'));
    UPDATE board_user SET palette_v25 = CASE palette WHEN 'comic' THEN 'candy' ELSE palette END;
    ALTER TABLE board_user DROP COLUMN palette;
    ALTER TABLE board_user RENAME COLUMN palette_v25 TO palette;
    """,
    # 26 (014): the Matrix palette, the same way, and the Cloud halo as its own choice beside the
    # comic look (on unless the user turns it off).
    26: """
    ALTER TABLE board_user ADD COLUMN halo INTEGER NOT NULL DEFAULT 1 CHECK (halo IN (0, 1));
    ALTER TABLE board_user ADD COLUMN palette_v26 TEXT NOT NULL DEFAULT 'ember'
        CHECK (palette_v26 IN ('ember', 'slate', 'tide', 'candy', 'pop', 'matrix'));
    UPDATE board_user SET palette_v26 = palette;
    ALTER TABLE board_user DROP COLUMN palette;
    ALTER TABLE board_user RENAME COLUMN palette_v26 TO palette;
    """,
}

# Versions that rebuild a table other tables reference. They run with foreign keys off, as
# SQLite's documented table rebuild requires: with them on, dropping the old table would delete
# its rows first, cascading into (or failing on) every table that points at it. Each names the
# table it rebuilds: only that table and the tables pointing at it are checked afterwards.
_REBUILDS: dict[int, str] = {15: "launch_record"}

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


def _children(conn: sqlite3.Connection, table: str) -> list[str]:
    """The tables with a foreign key to ``table``, by name."""
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        " ORDER BY name"
    ).fetchall()
    out: list[str] = []
    for (name,) in rows:
        keys = conn.execute(f'PRAGMA foreign_key_list("{name}")').fetchall()
        if any(str(fk[2]) == table for fk in keys):
            out.append(str(name))
    return out


def _check_foreign_keys(conn: sqlite3.Connection, rebuilt: str) -> None:
    """Before a rebuild commits (007 review I1): every key of the rebuilt table and of the
    tables pointing at it still points at a row, as SQLite's documented table rebuild asks; the
    rest of the database is not scanned. Any row that does not fails the migration, which then
    rolls back whole. The message names the table, never a row's content."""
    for table in [rebuilt, *(c for c in _children(conn, rebuilt) if c != rebuilt)]:
        bad = conn.execute(f'PRAGMA foreign_key_check("{table}")').fetchall()
        if bad:
            raise sqlite3.IntegrityError(
                f"foreign_key_check after rebuilding {rebuilt}: {len(bad)} rows in table {table}"
                " point at no row"
            )


def migrate(conn: sqlite3.Connection) -> None:
    """Apply pending migrations under the write lock, reading the version inside it, so two
    processes initialising a fresh database cannot both run the same migration."""
    keys = int(conn.execute("PRAGMA foreign_keys").fetchone()[0])
    # Read before the lock only to decide whether keys go off (a pragma that is a no-op inside
    # a transaction); the version that counts is read again under the lock.
    pending = range(int(conn.execute("PRAGMA user_version").fetchone()[0]) + 1, SCHEMA_VERSION + 1)
    rebuild = keys and any(v in _REBUILDS for v in pending)
    if rebuild:
        conn.execute("PRAGMA foreign_keys=OFF")
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            current = int(conn.execute("PRAGMA user_version").fetchone()[0])
            applied = range(current + 1, SCHEMA_VERSION + 1)
            for version in applied:
                for statement in _split(_MIGRATIONS[version]):
                    conn.execute(statement)
                if (data := _DATA_MIGRATIONS.get(version)) is not None:
                    data(conn)
                conn.execute(f"PRAGMA user_version={version}")
            for rebuilt in dict.fromkeys(_REBUILDS[v] for v in applied if v in _REBUILDS):
                _check_foreign_keys(conn, rebuilt)  # with keys off, nothing else would notice
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    finally:
        if rebuild:
            conn.execute("PRAGMA foreign_keys=ON")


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


def migrate_v19_data(conn: sqlite3.Connection) -> None:
    """011 research R10: give every conversation a ticket, oldest first, without losing one.

    A ``plan_member`` or ``after_clear`` conversation joins its origin's ticket (the same line of
    work); every other conversation starts a ticket of its own. Each project's tickets are
    numbered from 1 in that order. Titles carry over and are settled; the roster is the agents
    with a conversation in the ticket. A ticket whose conversations are all archived is archived.
    Safe to run again: a conversation that has a ticket is left alone."""
    from rubban.store import tickets as tk  # pure helpers, imported only when this runs

    ticket_of: dict[str, str] = {}
    refs: dict[str, list[str]] = {}
    first_agent: dict[str, str] = {}
    for r in conn.execute(
        "SELECT id, workspace, member, title, title_source, state, origin, origin_id,"
        " ticket_id, thread_ref, created_at, last_activity_at FROM conversation"
        " ORDER BY created_at, id"
    ).fetchall():
        agent = r["member"] or tk.LEAD_AGENT
        if r["ticket_id"] is not None:
            ticket_of[r["id"]] = r["ticket_id"]
            refs.setdefault(r["ticket_id"], []).append(r["thread_ref"])
            continue
        joined = r["origin"] in ("plan_member", "after_clear") and r["origin_id"] in ticket_of
        if joined:
            tid = ticket_of[r["origin_id"]]
        else:
            tid = new_id()
            number = int(
                conn.execute(
                    "SELECT COALESCE(MAX(number), 0) + 1 FROM ticket WHERE workspace = ?",
                    (r["workspace"],),
                ).fetchone()[0]
            )
            conn.execute(
                "INSERT INTO ticket (id, workspace, number, title, title_source, title_settled,"
                " state, started_agent, created_at, last_activity_at)"
                " VALUES (?, ?, ?, ?, ?, 1, 'open', ?, ?, ?)",
                (tid, r["workspace"], number, r["title"], r["title_source"], agent, r["created_at"],
                 r["last_activity_at"]),
            )  # fmt: skip
            first_agent[tid] = agent
        thread = tk.next_thread_ref(refs.get(tid, []), agent, first_agent=first_agent.get(tid, ""))
        refs.setdefault(tid, []).append(thread)
        ticket_of[r["id"]] = tid
        conn.execute(
            "UPDATE conversation SET ticket_id = ?, thread_ref = ? WHERE id = ?",
            (tid, thread, r["id"]),
        )
        conn.execute(
            "INSERT OR IGNORE INTO ticket_agent (ticket_id, agent, added_at, added_by, added_how)"
            " VALUES (?, ?, ?, 'start', 'migrated')",
            (tid, agent, r["created_at"]),
        )
        conn.execute(
            "UPDATE ticket SET last_activity_at = MAX(last_activity_at, ?) WHERE id = ?",
            (r["last_activity_at"], tid),
        )
    conn.execute(
        "UPDATE ticket SET state = 'archived' WHERE NOT EXISTS (SELECT 1 FROM conversation c"
        " WHERE c.ticket_id = ticket.id AND c.state != 'archived')"
    )
    conn.execute(
        "INSERT OR REPLACE INTO ticket_counter (workspace, next_number)"
        " SELECT workspace, MAX(number) + 1 FROM ticket GROUP BY workspace"
    )


_DATA_MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {
    9: migrate_v9_data,
    11: migrate_v11_data,
    19: migrate_v19_data,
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
