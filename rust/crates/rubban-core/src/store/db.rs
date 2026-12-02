//! Port of src/rubban/store/db.py: the SQLite state store. WAL, UUIDv7 ids, forward-only
//! migrations (copied verbatim, so either implementation opens the other's database).
//!
//! The store holds runtime facts only. It never holds conversation text from hooks: observation
//! `detail` is a small allow-listed JSON object (enforced by the ingest layer and checked here).

use std::collections::HashMap;
use std::fs::OpenOptions;
use std::os::fd::AsRawFd;
use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
use std::path::{Path, PathBuf};

use rusqlite::{Connection, OptionalExtension, params};
use serde_json::Value;

use super::{repo, tickets as tk};

/// The forward-only migrations, copied verbatim from db.py (index = version).
pub const SCHEMA_VERSION: i64 = 26;
const MIGRATIONS: [&str; 27] = [
    "", // version 0: nothing
    // 1
    r#"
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
    "#,
    // 2
    r#"
    ALTER TABLE launch_record ADD COLUMN cwd TEXT;  -- folder the process was started in
    "#,
    // 3
    r#"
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
    "#,
    // 4
    r#"
    -- sha256 of the launch's hook secret: events count for a launch only with that secret.
    ALTER TABLE launch_record ADD COLUMN hook_token_hash TEXT;
    -- A lead reply that could not be delivered live (service down): shown as missed, not kept.
    ALTER TABLE room_message ADD COLUMN missed INTEGER NOT NULL DEFAULT 0;
    -- Composer entries keep who, where, when and the outcome; never the text (the room thread
    -- is the only place room text lives, under its retention and clear rules).
    ALTER TABLE composer_entry ADD COLUMN chars INTEGER;
    UPDATE composer_entry SET text = '';
    "#,
    // 5
    r#"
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
    "#,
    // 6
    r#"
    -- Each forwarded hook event has an id: a spool replayed twice never counts twice.
    ALTER TABLE observation ADD COLUMN event_id TEXT;
    CREATE UNIQUE INDEX observation_event ON observation (event_id) WHERE event_id IS NOT NULL;
    -- When the current conversation was bound: an older replayed announcement never rebinds.
    ALTER TABLE launch_record ADD COLUMN bound_at TEXT;
    "#,
    // 7
    r#"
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
    "#,
    // 8
    r#"
    -- A pending permission request's command (from Claude Code's hook) and the fingerprint of
    -- the dialog that showed it. An answer is sent only to that same dialog.
    CREATE TABLE pending_dialog (
        request_id TEXT PRIMARY KEY,
        launch_id TEXT NOT NULL,
        fingerprint TEXT,  -- set once the dialog showing this exact command was seen
        command TEXT NOT NULL,  -- from the PermissionRequest hook (Bash); deleted once not pending
        seen_at TEXT NOT NULL
    );
    "#,
    // 9
    r#"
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
    "#,
    // 10
    r#"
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
    "#,
    // 11
    r#""#,
    // 12
    r#"
    ALTER TABLE launch_record ADD COLUMN ended_by TEXT CHECK (ended_by IN ('cli', 'board'));
    "#,
    // 13
    r#"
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
    "#,
    // 14
    r#"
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
    "#,
    // 15
    r#"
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
    "#,
    // 16
    r#"
    ALTER TABLE board_user ADD COLUMN palette TEXT NOT NULL DEFAULT 'ember'
        CHECK (palette IN ('ember', 'slate', 'tide'));
    "#,
    // 17
    r#"
    ALTER TABLE launch_record ADD COLUMN permission_mode_event TEXT;
    "#,
    // 18
    r#"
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
    "#,
    // 19
    r#"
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
    "#,
    // 20
    r#"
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
    "#,
    // 21
    r#"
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
    "#,
    // 22
    r#"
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
    "#,
    // 23
    r#"
    ALTER TABLE board_user ADD COLUMN palette_v23 TEXT NOT NULL DEFAULT 'ember'
        CHECK (palette_v23 IN ('ember', 'slate', 'tide', 'comic'));
    UPDATE board_user SET palette_v23 = palette;
    ALTER TABLE board_user DROP COLUMN palette;
    ALTER TABLE board_user RENAME COLUMN palette_v23 TO palette;
    "#,
    // 24
    r#"
    ALTER TABLE board_user ADD COLUMN palette_v24 TEXT NOT NULL DEFAULT 'ember'
        CHECK (palette_v24 IN ('ember', 'slate', 'tide', 'comic', 'pop'));
    UPDATE board_user SET palette_v24 = palette;
    ALTER TABLE board_user DROP COLUMN palette;
    ALTER TABLE board_user RENAME COLUMN palette_v24 TO palette;
    "#,
    // 25
    r#"
    ALTER TABLE board_user ADD COLUMN comic INTEGER NOT NULL DEFAULT 0 CHECK (comic IN (0, 1));
    UPDATE board_user SET comic = 1 WHERE palette IN ('comic', 'pop');
    ALTER TABLE board_user ADD COLUMN palette_v25 TEXT NOT NULL DEFAULT 'ember'
        CHECK (palette_v25 IN ('ember', 'slate', 'tide', 'candy', 'pop'));
    UPDATE board_user SET palette_v25 = CASE palette WHEN 'comic' THEN 'candy' ELSE palette END;
    ALTER TABLE board_user DROP COLUMN palette;
    ALTER TABLE board_user RENAME COLUMN palette_v25 TO palette;
    "#,
    // 26
    r#"
    ALTER TABLE board_user ADD COLUMN halo INTEGER NOT NULL DEFAULT 1 CHECK (halo IN (0, 1));
    ALTER TABLE board_user ADD COLUMN palette_v26 TEXT NOT NULL DEFAULT 'ember'
        CHECK (palette_v26 IN ('ember', 'slate', 'tide', 'candy', 'pop', 'matrix'));
    UPDATE board_user SET palette_v26 = palette;
    ALTER TABLE board_user DROP COLUMN palette;
    ALTER TABLE board_user RENAME COLUMN palette_v26 TO palette;
    "#,
];

/// `launch_conversation.claude_session_id` while a launch has not reported its session yet (part
/// of the primary key, so it cannot be NULL). Never a real session id.
pub const NO_SESSION: &str = "";

/// Versions that rebuild a table other tables reference: they run with foreign keys off, as
/// SQLite's documented table rebuild requires, and only that table and its children are checked.
fn rebuilds(version: i64) -> Option<&'static str> {
    match version {
        15 => Some("launch_record"),
        _ => None,
    }
}

/// Keys allowed inside observation.detail (contracts/hook-ingest.md). Anything else is dropped.
pub const DETAIL_KEYS: &[&str] = &[
    "notification_type",
    "tool_name",
    "reason",
    "error",
    "source",
    "exit_code",
    "status",
    "refused", // 002: why a v2 event was not bound (launch_mismatch, session_mismatch)
];

/// Every refusal the store raises, with the Python exception class as the variant and its
/// language-neutral `code` (Constitution XI).
#[derive(Debug, thiserror::Error)]
pub enum StoreError {
    #[error(transparent)]
    Sqlite(#[from] rusqlite::Error),
    #[error(transparent)]
    Io(#[from] std::io::Error),
    /// paths.UnsafeLocationError
    #[error("{code}: {}", path.display())]
    UnsafeLocation { code: &'static str, path: PathBuf },
    /// ValueError(code) (bad_cursor, unknown_setting, bad_source, not_absolute, ...)
    #[error("{0}")]
    Value(String),
    /// sqlite3.IntegrityError raised by the store itself (a migration's foreign-key check).
    #[error("{0}")]
    Integrity(String),
    /// ConversationError
    #[error("{code}{}", conversation_id.as_ref().map(|c| format!(": {c}")).unwrap_or_default())]
    Conversation { code: String, conversation_id: Option<String> },
    /// FolderHeld (a ConversationError, code "folder_held")
    #[error("folder_held: {holder}")]
    FolderHeld { folder: String, holder: String, holders: Vec<String> },
    /// AlreadyInTicket (a ConversationError, code "already_in_ticket")
    #[error("already_in_ticket: {holder}")]
    AlreadyInTicket { holder: String },
    #[error("{0}")]
    Prompt(String),
    #[error("{0}")]
    Attachment(String),
    #[error("{0}")]
    Note(String),
    /// AgentNameError
    #[error("{code}: {name}")]
    AgentName { code: String, name: String },
    /// search.BadCursor
    #[error("bad_cursor")]
    BadCursor,
}

impl StoreError {
    /// The language-neutral code, for the errors that carry one.
    pub fn code(&self) -> Option<&str> {
        Some(match self {
            Self::UnsafeLocation { code, .. } => code,
            Self::Value(c) | Self::Integrity(c) | Self::Prompt(c) | Self::Attachment(c) => c,
            Self::Note(c) => c,
            Self::Conversation { code, .. } | Self::AgentName { code, .. } => code,
            Self::FolderHeld { .. } => "folder_held",
            Self::AlreadyInTicket { .. } => "already_in_ticket",
            Self::BadCursor => "bad_cursor",
            Self::Sqlite(_) | Self::Io(_) => return None,
        })
    }

    /// True for every ConversationError subclass (FolderHeld, AlreadyInTicket included).
    pub fn is_conversation_error(&self) -> bool {
        matches!(
            self,
            Self::Conversation { .. } | Self::FolderHeld { .. } | Self::AlreadyInTicket { .. }
        )
    }

    pub(crate) fn conversation(code: &str, id: Option<&str>) -> Self {
        Self::Conversation { code: code.to_owned(), conversation_id: id.map(str::to_owned) }
    }
}

impl From<crate::paths::LocationError> for StoreError {
    fn from(e: crate::paths::LocationError) -> Self {
        match e {
            crate::paths::LocationError::Unsafe(u) => StoreError::UnsafeLocation { code: u.code, path: u.path },
            crate::paths::LocationError::Io(e) => StoreError::Io(e),
        }
    }
}

pub type Result<T, E = StoreError> = std::result::Result<T, E>;

pub fn new_id() -> String {
    uuid::Uuid::now_v7().to_string()
}

/// UTC timestamp, millisecond precision, ISO 8601 (Python `isoformat(timespec="milliseconds")`).
pub fn now() -> String {
    chrono::Utc::now().format("%Y-%m-%dT%H:%M:%S%.3f+00:00").to_string()
}

/// Python-compatible helpers: `datetime.isoformat`/`fromisoformat` and `json.dumps` output, so
/// strings stored by either implementation compare and read the same.
pub mod py {
    use chrono::{DateTime, FixedOffset, NaiveDate, NaiveDateTime, TimeZone, Timelike, Utc};
    use serde_json::Value;
    use std::fmt::Write;

    /// `datetime.fromisoformat` for what Rubban stores (aware, or naive taken as UTC).
    pub fn fromisoformat(s: &str) -> Option<DateTime<FixedOffset>> {
        if let Ok(dt) = DateTime::parse_from_rfc3339(s) {
            return Some(dt);
        }
        for f in ["%Y-%m-%dT%H:%M:%S%.f%:z", "%Y-%m-%d %H:%M:%S%.f%:z", "%Y-%m-%dT%H:%M%:z"] {
            if let Ok(dt) = DateTime::parse_from_str(s, f) {
                return Some(dt);
            }
        }
        for f in ["%Y-%m-%dT%H:%M:%S%.f", "%Y-%m-%d %H:%M:%S%.f", "%Y-%m-%dT%H:%M"] {
            if let Ok(n) = NaiveDateTime::parse_from_str(s, f) {
                return Some(Utc.from_utc_datetime(&n).fixed_offset());
            }
        }
        NaiveDate::parse_from_str(s, "%Y-%m-%d")
            .ok()
            .and_then(|d| d.and_hms_opt(0, 0, 0))
            .map(|n| Utc.from_utc_datetime(&n).fixed_offset())
    }

    /// `datetime.isoformat()`: microseconds only when non-zero, offset as `+HH:MM`.
    pub fn isoformat(dt: &DateTime<FixedOffset>) -> String {
        let micros = dt.nanosecond() / 1000 % 1_000_000;
        if micros == 0 {
            dt.format("%Y-%m-%dT%H:%M:%S%:z").to_string()
        } else {
            format!("{}.{:06}{}", dt.format("%Y-%m-%dT%H:%M:%S"), micros, dt.format("%:z"))
        }
    }

    /// `(datetime.fromisoformat(at) - delta).isoformat()`, the cutoffs retention compares with.
    pub fn minus(at: &str, delta: chrono::TimeDelta) -> String {
        let base = fromisoformat(at).unwrap_or_else(|| Utc::now().fixed_offset());
        isoformat(&(base - delta))
    }

    /// `json.dumps(value)`: `", "` and `": "` separators, non-ASCII escaped.
    pub fn dumps(value: &Value) -> String {
        dumps_with(value, true, ", ", ": ")
    }

    /// `json.dumps(value, ensure_ascii=False)`; maps keep their order (sort first for sort_keys).
    pub fn dumps_unicode(value: &Value) -> String {
        dumps_with(value, false, ", ", ": ")
    }

    /// `json.dumps(value, separators=(",", ":"))`, the cursors' form.
    pub fn dumps_compact(value: &Value) -> String {
        dumps_with(value, true, ",", ":")
    }

    /// `json.dumps(list_of_str)`.
    pub fn dumps_strs<S: AsRef<str>>(items: &[S]) -> String {
        dumps(&Value::Array(items.iter().map(|s| Value::String(s.as_ref().to_owned())).collect()))
    }

    pub fn dumps_with(value: &Value, ensure_ascii: bool, item: &str, key: &str) -> String {
        let mut out = String::new();
        write_value(&mut out, value, ensure_ascii, item, key);
        out
    }

    fn write_value(out: &mut String, v: &Value, ascii: bool, item: &str, key: &str) {
        match v {
            Value::Null => out.push_str("null"),
            Value::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
            Value::Number(n) => {
                if let Some(f) = n.as_f64().filter(|_| n.is_f64()) {
                    out.push_str(&float_repr(f));
                } else {
                    out.push_str(&n.to_string());
                }
            }
            Value::String(s) => write_str(out, s, ascii),
            Value::Array(a) => {
                out.push('[');
                for (i, x) in a.iter().enumerate() {
                    if i > 0 {
                        out.push_str(item);
                    }
                    write_value(out, x, ascii, item, key);
                }
                out.push(']');
            }
            Value::Object(m) => {
                out.push('{');
                for (i, (k, x)) in m.iter().enumerate() {
                    if i > 0 {
                        out.push_str(item);
                    }
                    write_str(out, k, ascii);
                    out.push_str(key);
                    write_value(out, x, ascii, item, key);
                }
                out.push('}');
            }
        }
    }

    /// Python's float repr for the values Rubban stores (finite).
    fn float_repr(f: f64) -> String {
        if f.is_nan() {
            return "NaN".into();
        }
        if f.is_infinite() {
            return if f > 0.0 { "Infinity" } else { "-Infinity" }.into();
        }
        let s = format!("{f:?}");
        if s.contains('e') {
            // Rust "1e-7" -> Python "1e-07"
            let (m, e) = s.split_once('e').unwrap_or((&s, "0"));
            let (sign, digits) = e.strip_prefix('-').map(|d| ("-", d)).unwrap_or(("+", e));
            return format!("{m}e{sign}{digits:0>2}");
        }
        s
    }

    fn write_str(out: &mut String, s: &str, ascii: bool) {
        out.push('"');
        for c in s.chars() {
            match c {
                '"' => out.push_str("\\\""),
                '\\' => out.push_str("\\\\"),
                '\n' => out.push_str("\\n"),
                '\r' => out.push_str("\\r"),
                '\t' => out.push_str("\\t"),
                '\u{8}' => out.push_str("\\b"),
                '\u{c}' => out.push_str("\\f"),
                c if (c as u32) < 0x20 => {
                    let _ = write!(out, "\\u{:04x}", c as u32);
                }
                c if ascii && !(' '..='~').contains(&c) => {
                    let mut buf = [0u16; 2];
                    for unit in c.encode_utf16(&mut buf) {
                        let _ = write!(out, "\\u{unit:04x}");
                    }
                }
                c => out.push(c),
            }
        }
        out.push('"');
    }

    /// `str.splitlines()`: every Unicode line boundary Python splits on.
    pub fn splitlines(s: &str) -> Vec<&str> {
        let mut out = Vec::new();
        let mut start = 0;
        let mut it = s.char_indices().peekable();
        while let Some((i, c)) = it.next() {
            let brk = matches!(
                c,
                '\n' | '\r' | '\u{b}' | '\u{c}' | '\u{1c}' | '\u{1d}' | '\u{1e}' | '\u{85}'
                    | '\u{2028}' | '\u{2029}'
            );
            if brk {
                out.push(&s[start..i]);
                let mut end = i + c.len_utf8();
                if c == '\r' && it.peek().map(|(_, n)| *n) == Some('\n') {
                    it.next();
                    end += 1;
                }
                start = end;
            }
        }
        if start < s.len() {
            out.push(&s[start..]);
        }
        out
    }
}

/// `os.path.realpath` (non-strict): links resolved where the path exists, the rest kept as given.
pub fn realpath(path: &str) -> String {
    let p = Path::new(path);
    let abs = if p.is_absolute() {
        p.to_path_buf()
    } else {
        std::env::current_dir().map(|d| d.join(p)).unwrap_or_else(|_| p.to_path_buf())
    };
    let mut out = PathBuf::from("/");
    let mut parts: Vec<std::ffi::OsString> =
        abs.components().filter_map(|c| match c {
            std::path::Component::Normal(s) => Some(s.to_owned()),
            std::path::Component::ParentDir => Some("..".into()),
            _ => None,
        }).collect();
    parts.reverse();
    let mut hops = 0;
    while let Some(part) = parts.pop() {
        if part == ".." {
            out.pop();
            continue;
        }
        let next = out.join(&part);
        match std::fs::symlink_metadata(&next) {
            Ok(m) if m.file_type().is_symlink() && hops < 40 => {
                hops += 1;
                if let Ok(target) = std::fs::read_link(&next) {
                    if target.is_absolute() {
                        out = PathBuf::from("/");
                    }
                    let mut more: Vec<std::ffi::OsString> = target
                        .components()
                        .filter_map(|c| match c {
                            std::path::Component::Normal(s) => Some(s.to_owned()),
                            std::path::Component::ParentDir => Some("..".into()),
                            _ => None,
                        })
                        .collect();
                    more.reverse();
                    parts.extend(more);
                } else {
                    out = next;
                }
            }
            _ => out = next,
        }
    }
    out.to_string_lossy().into_owned()
}

fn with_suffix(db_path: &Path, suffix: &str) -> PathBuf {
    let mut name = db_path.file_name().unwrap_or_default().to_os_string();
    name.push(suffix);
    db_path.with_file_name(name)
}

/// Never let SQLite follow a planted link or open a file someone else can read.
fn check_db_file(db_path: &Path) -> Result<()> {
    for p in [db_path.to_path_buf(), with_suffix(db_path, "-wal"), with_suffix(db_path, "-shm")] {
        let st = match std::fs::symlink_metadata(&p) {
            Ok(st) => st,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => continue,
            Err(e) => return Err(e.into()),
        };
        if st.file_type().is_symlink() || !st.file_type().is_file() {
            return Err(StoreError::UnsafeLocation { code: "not_a_real_file", path: p });
        }
        if st.uid() != unsafe { libc::getuid() } {
            return Err(StoreError::UnsafeLocation { code: "wrong_owner", path: p });
        }
        if st.mode() & 0o077 != 0 {
            return Err(StoreError::UnsafeLocation { code: "wrong_mode", path: p });
        }
    }
    Ok(())
}

/// Open (creating owner-only if needed) and migrate the state database.
pub fn connect(db_path: &Path) -> Result<Connection> {
    if let Some(parent) = db_path.parent() {
        crate::paths::ensure_private_dir(parent)?;
    }
    // Create the file owner-only before SQLite touches it (SQLite gives -wal/-shm the same mode).
    match OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .custom_flags(libc::O_NOFOLLOW)
        .open(db_path)
    {
        Ok(_) => {}
        Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => {}
        Err(e) => return Err(e.into()),
    }
    check_db_file(db_path)?;
    let conn = Connection::open(db_path)?;
    conn.busy_timeout(std::time::Duration::from_secs(10))?;
    conn.execute_batch("PRAGMA busy_timeout=10000")?;
    conn.execute_batch("PRAGMA foreign_keys=ON")?;
    // Deleted rows are overwritten in the file, not just unlinked (Constitution VI).
    conn.execute_batch("PRAGMA secure_delete=ON")?;
    // Switching to WAL and migrating can fail with "database is locked" without honouring the
    // busy timeout when several processes open a fresh file at once, so serialise that step.
    let lock = OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .mode(0o600)
        .open(with_suffix(db_path, ".init-lock"))?;
    // SAFETY: flock on a descriptor we own for the duration of this call.
    if unsafe { libc::flock(lock.as_raw_fd(), libc::LOCK_EX) } != 0 {
        return Err(std::io::Error::last_os_error().into());
    }
    let result = conn
        .query_row("PRAGMA journal_mode=WAL", [], |_| Ok(()))
        .map_err(StoreError::from)
        .and_then(|()| migrate(&conn));
    unsafe { libc::flock(lock.as_raw_fd(), libc::LOCK_UN) };
    result?;
    Ok(conn)
}

/// The tables with a foreign key to `table`, by name.
fn children(conn: &Connection, table: &str) -> Result<Vec<String>> {
    let names: Vec<String> = conn
        .prepare(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
             ORDER BY name",
        )?
        .query_map([], |r| r.get(0))?
        .collect::<rusqlite::Result<_>>()?;
    let mut out = Vec::new();
    for name in names {
        let mut stmt = conn.prepare(&format!("PRAGMA foreign_key_list(\"{name}\")"))?;
        let parents: Vec<String> =
            stmt.query_map([], |r| r.get::<_, String>(2))?.collect::<rusqlite::Result<_>>()?;
        if parents.iter().any(|p| p == table) {
            out.push(name);
        }
    }
    Ok(out)
}

/// Before a rebuild commits: every key of the rebuilt table and of the tables pointing at it
/// still points at a row. The message names the table, never a row's content.
fn check_foreign_keys(conn: &Connection, rebuilt: &str) -> Result<()> {
    let mut tables = vec![rebuilt.to_owned()];
    tables.extend(children(conn, rebuilt)?.into_iter().filter(|c| c != rebuilt));
    for table in tables {
        let mut stmt = conn.prepare(&format!("PRAGMA foreign_key_check(\"{table}\")"))?;
        let bad = stmt.query_map([], |_| Ok(()))?.count();
        if bad > 0 {
            return Err(StoreError::Integrity(format!(
                "foreign_key_check after rebuilding {rebuilt}: {bad} rows in table {table} point at no row"
            )));
        }
    }
    Ok(())
}

fn user_version(conn: &Connection) -> Result<i64> {
    Ok(conn.query_row("PRAGMA user_version", [], |r| r.get(0))?)
}

/// Apply pending migrations under the write lock, reading the version inside it, so two
/// processes initialising a fresh database cannot both run the same migration.
pub fn migrate(conn: &Connection) -> Result<()> {
    let keys: i64 = conn.query_row("PRAGMA foreign_keys", [], |r| r.get(0))?;
    let pending = user_version(conn)? + 1..=SCHEMA_VERSION;
    let rebuild = keys != 0 && pending.clone().any(|v| rebuilds(v).is_some());
    if rebuild {
        conn.execute_batch("PRAGMA foreign_keys=OFF")?;
    }
    let result = (|| -> Result<()> {
        conn.execute_batch("BEGIN IMMEDIATE")?;
        let applied = (|| -> Result<()> {
            let current = user_version(conn)?;
            let mut rebuilt: Vec<&str> = Vec::new();
            for version in current + 1..=SCHEMA_VERSION {
                conn.execute_batch(MIGRATIONS[version as usize])?;
                match version {
                    9 => migrate_v9_data(conn)?,
                    11 => migrate_v11_data(conn)?,
                    19 => migrate_v19_data(conn)?,
                    _ => {}
                }
                conn.execute_batch(&format!("PRAGMA user_version={version}"))?;
                if let Some(t) = rebuilds(version).filter(|t| !rebuilt.contains(t)) {
                    rebuilt.push(t);
                }
            }
            for t in rebuilt {
                check_foreign_keys(conn, t)?; // with keys off, nothing else would notice
            }
            Ok(())
        })();
        match applied {
            Ok(()) => Ok(conn.execute_batch("COMMIT")?),
            Err(e) => {
                let _ = conn.execute_batch("ROLLBACK");
                Err(e)
            }
        }
    })();
    if rebuild {
        conn.execute_batch("PRAGMA foreign_keys=ON")?;
    }
    result
}

struct LegacyLaunch {
    id: String,
    started_at: String,
    ended_at: Option<String>,
    claude_session_id: Option<String>,
    cwd: Option<String>,
    bound_at: Option<String>,
}

/// Research R11: give every 001 session a conversation, without creating or losing a message.
/// Safe to run again: existing rows are reused.
pub fn migrate_v9_data(conn: &Connection) -> Result<()> {
    type Key = (String, Option<String>);
    struct Found {
        threads: Vec<(String, String, String)>, // thread, first, last
        launches: Vec<LegacyLaunch>,
    }
    let mut order: Vec<Key> = Vec::new();
    let mut groups: HashMap<Key, Found> = HashMap::new();
    let mut entry = |key: Key, order: &mut Vec<Key>| {
        if !groups.contains_key(&key) {
            order.push(key.clone());
            groups.insert(key.clone(), Found { threads: vec![], launches: vec![] });
        }
        key
    };
    let mut threads = Vec::new();
    {
        let mut stmt = conn.prepare(
            "SELECT workspace, thread, MIN(created_at) AS first, MAX(created_at) AS last \
             FROM room_message GROUP BY workspace, thread",
        )?;
        let rows = stmt.query_map([], |r| {
            Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?, r.get::<_, String>(2)?, r.get::<_, String>(3)?))
        })?;
        for row in rows {
            threads.push(row?);
        }
    }
    let mut keyed_threads = Vec::new();
    for (ws, thread, first, last) in threads {
        let member = if thread == repo::ROOM { None } else { Some(thread.clone()) };
        let key = entry((ws, member), &mut order);
        keyed_threads.push((key, (thread, first, last)));
    }
    let mut launches = Vec::new();
    {
        let mut stmt = conn.prepare(
            "SELECT * FROM launch_record WHERE kind IN ('member_session', 'lead_session') \
             ORDER BY started_at, id",
        )?;
        let rows = stmt.query_map([], |r| {
            let kind: String = r.get("kind")?;
            let member: Option<String> = r.get("member")?;
            Ok((
                r.get::<_, String>("workspace")?,
                if kind == "member_session" { member } else { None },
                LegacyLaunch {
                    id: r.get("id")?,
                    started_at: r.get("started_at")?,
                    ended_at: r.get("ended_at")?,
                    claude_session_id: r.get("claude_session_id")?,
                    cwd: r.get("cwd")?,
                    bound_at: r.get("bound_at")?,
                },
            ))
        })?;
        for row in rows {
            launches.push(row?);
        }
    }
    let mut keyed_launches = Vec::new();
    for (ws, member, lr) in launches {
        let key = entry((ws, member), &mut order);
        keyed_launches.push((key, lr));
    }
    for (key, t) in keyed_threads {
        groups.get_mut(&key).expect("grouped").threads.push(t);
    }
    for (key, lr) in keyed_launches {
        groups.get_mut(&key).expect("grouped").launches.push(lr);
    }

    for key in order {
        let found = &groups[&key];
        let (workspace, member) = (&key.0, &key.1);
        let mut times: Vec<&str> = found.threads.iter().map(|t| t.1.as_str()).collect();
        times.extend(found.threads.iter().map(|t| t.2.as_str()));
        for lr in &found.launches {
            times.push(&lr.started_at);
            if let Some(e) = &lr.ended_at {
                times.push(e);
            }
        }
        let latest = found.launches.last();
        let mut claude = latest.and_then(|l| l.claude_session_id.clone());
        if let Some(c) = &claude {
            let taken = conn
                .query_row("SELECT 1 FROM conversation WHERE claude_session_id = ?", [c], |_| Ok(()))
                .optional()?
                .is_some();
            if taken {
                claude = None; // already another conversation's: never bind one id twice
            }
        }
        let existing: Option<String> = conn
            .query_row(
                "SELECT id FROM conversation WHERE workspace = ? AND member IS ? AND origin = 'migrated'",
                params![workspace, member],
                |r| r.get(0),
            )
            .optional()?;
        let cid = match existing {
            Some(id) => id,
            None => {
                let cid = new_id();
                let running = found.launches.iter().any(|l| l.ended_at.is_none());
                // Python's truthiness: an empty session id is not a binding.
                let bound = claude.as_deref().is_some_and(|c: &str| !c.is_empty());
                conn.execute(
                    "INSERT INTO conversation (id, workspace, member, folder, title, title_source, \
                     state, start_mode, origin, claude_session_id, bound_at, bound_source, \
                     created_at, last_activity_at) VALUES \
                     (?, ?, ?, ?, ?, 'migrated', ?, 'normal', 'migrated', ?, ?, ?, ?, ?)",
                    params![
                        cid,
                        workspace,
                        member,
                        latest.and_then(|l| l.cwd.clone()),
                        member.clone().unwrap_or_default(),
                        if running { "running" } else { "stopped" },
                        claude,
                        if bound { latest.and_then(|l| l.bound_at.clone()) } else { None },
                        if bound { Some("hook") } else { None },
                        times.iter().min().copied(),
                        times.iter().max().copied(),
                    ],
                )?;
                cid
            }
        };
        for lr in &found.launches {
            conn.execute(
                "INSERT OR IGNORE INTO launch_conversation (launch_id, conversation_id, \
                 claude_session_id, from_at, to_at) VALUES (?, ?, ?, ?, ?)",
                params![
                    lr.id,
                    cid,
                    lr.claude_session_id.as_deref().filter(|s| !s.is_empty()).unwrap_or(NO_SESSION),
                    lr.bound_at.as_deref().filter(|s| !s.is_empty()).unwrap_or(&lr.started_at),
                    lr.ended_at
                ],
            )?;
        }
        // Newest first, so if two old launches still claim one folder the newest keeps it.
        for lr in found.launches.iter().rev() {
            if let (None, Some(cwd)) = (&lr.ended_at, lr.cwd.as_deref().filter(|c| !c.is_empty())) {
                conn.execute(
                    "INSERT OR IGNORE INTO folder_claim (folder, conversation_id, launch_id, \
                     claimed_at) VALUES (?, ?, ?, ?)",
                    params![realpath(cwd), cid, lr.id, now()],
                )?;
            }
        }
        for t in &found.threads {
            conn.execute(
                "UPDATE room_message SET conversation_id = ? \
                 WHERE workspace = ? AND thread = ? AND conversation_id IS NULL",
                params![cid, workspace, t.0],
            )?;
        }
    }
    Ok(())
}

/// Claims recorded before canonical_folder knew about case are respelt once.
pub fn migrate_v11_data(conn: &Connection) -> Result<()> {
    repo::normalise_claims(conn)
}

/// 011 research R10: give every conversation a ticket, oldest first, without losing one.
/// Safe to run again: a conversation that has a ticket is left alone.
pub fn migrate_v19_data(conn: &Connection) -> Result<()> {
    struct Row {
        id: String,
        workspace: String,
        member: Option<String>,
        title: String,
        title_source: String,
        origin: String,
        origin_id: Option<String>,
        ticket_id: Option<String>,
        thread_ref: String,
        created_at: String,
        last_activity_at: String,
    }
    let rows: Vec<Row> = conn
        .prepare(
            "SELECT id, workspace, member, title, title_source, state, origin, origin_id, \
             ticket_id, thread_ref, created_at, last_activity_at FROM conversation \
             ORDER BY created_at, id",
        )?
        .query_map([], |r| {
            Ok(Row {
                id: r.get("id")?,
                workspace: r.get("workspace")?,
                member: r.get("member")?,
                title: r.get("title")?,
                title_source: r.get("title_source")?,
                origin: r.get("origin")?,
                origin_id: r.get("origin_id")?,
                ticket_id: r.get("ticket_id")?,
                thread_ref: r.get("thread_ref")?,
                created_at: r.get("created_at")?,
                last_activity_at: r.get("last_activity_at")?,
            })
        })?
        .collect::<rusqlite::Result<_>>()?;
    let mut ticket_of: HashMap<String, String> = HashMap::new();
    let mut refs: HashMap<String, Vec<String>> = HashMap::new();
    let mut first_agent: HashMap<String, String> = HashMap::new();
    for r in rows {
        let agent = r.member.clone().unwrap_or_else(|| tk::LEAD_AGENT.to_owned());
        if let Some(t) = &r.ticket_id {
            ticket_of.insert(r.id.clone(), t.clone());
            refs.entry(t.clone()).or_default().push(r.thread_ref.clone());
            continue;
        }
        let joined_to = r
            .origin_id
            .as_ref()
            .filter(|_| matches!(r.origin.as_str(), "plan_member" | "after_clear"))
            .and_then(|o| ticket_of.get(o))
            .cloned();
        let tid = match joined_to {
            Some(t) => t,
            None => {
                let tid = new_id();
                let number: i64 = conn.query_row(
                    "SELECT COALESCE(MAX(number), 0) + 1 FROM ticket WHERE workspace = ?",
                    [&r.workspace],
                    |x| x.get(0),
                )?;
                conn.execute(
                    "INSERT INTO ticket (id, workspace, number, title, title_source, title_settled, \
                     state, started_agent, created_at, last_activity_at) \
                     VALUES (?, ?, ?, ?, ?, 1, 'open', ?, ?, ?)",
                    params![tid, r.workspace, number, r.title, r.title_source, agent, r.created_at,
                            r.last_activity_at],
                )?;
                first_agent.insert(tid.clone(), agent.clone());
                tid
            }
        };
        let existing: Vec<String> = refs.get(&tid).cloned().unwrap_or_default();
        let fa = first_agent.get(&tid).cloned().unwrap_or_default();
        let thread = tk::next_thread_ref(&existing, &agent, &fa);
        refs.entry(tid.clone()).or_default().push(thread.clone());
        ticket_of.insert(r.id.clone(), tid.clone());
        conn.execute(
            "UPDATE conversation SET ticket_id = ?, thread_ref = ? WHERE id = ?",
            params![tid, thread, r.id],
        )?;
        conn.execute(
            "INSERT OR IGNORE INTO ticket_agent (ticket_id, agent, added_at, added_by, added_how) \
             VALUES (?, ?, ?, 'start', 'migrated')",
            params![tid, agent, r.created_at],
        )?;
        conn.execute(
            "UPDATE ticket SET last_activity_at = MAX(last_activity_at, ?) WHERE id = ?",
            params![r.last_activity_at, tid],
        )?;
    }
    conn.execute(
        "UPDATE ticket SET state = 'archived' WHERE NOT EXISTS (SELECT 1 FROM conversation c \
         WHERE c.ticket_id = ticket.id AND c.state != 'archived')",
        [],
    )?;
    conn.execute(
        "INSERT OR REPLACE INTO ticket_counter (workspace, next_number) \
         SELECT workspace, MAX(number) + 1 FROM ticket GROUP BY workspace",
        [],
    )?;
    Ok(())
}

/// The JSON text an allow-listed detail map keeps: scalar values (null, string, integer, bool)
/// of the allowed keys only, `json.dumps(ensure_ascii=False, sort_keys=True)`.
pub fn keep_scalars(detail: &serde_json::Map<String, Value>, allowed: &[&str]) -> String {
    let kept: serde_json::Map<String, Value> = detail
        .iter()
        .filter(|(k, v)| {
            allowed.contains(&k.as_str())
                && match v {
                    Value::Null | Value::String(_) | Value::Bool(_) => true,
                    Value::Number(n) => n.is_i64() || n.is_u64(),
                    _ => false,
                }
        })
        .map(|(k, v)| (k.clone(), v.clone()))
        .collect::<std::collections::BTreeMap<_, _>>() // Python: sort_keys=True
        .into_iter()
        .collect();
    py::dumps_unicode(&Value::Object(kept))
}

/// Serialise observation detail, keeping only allow-listed scalar fields.
pub fn clean_detail(detail: &serde_json::Map<String, Value>) -> String {
    keep_scalars(detail, DETAIL_KEYS)
}


#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    fn private_dir() -> tempfile::TempDir {
        let d = tempfile::tempdir().expect("tempdir");
        std::fs::set_permissions(d.path(), std::fs::Permissions::from_mode(0o700)).expect("chmod");
        d
    }

    #[test]
    fn fresh_database_reaches_schema_version() {
        let d = private_dir();
        let path = d.path().join("state").join("rubban.db");
        let conn = connect(&path).expect("connect");
        assert_eq!(user_version(&conn).unwrap(), SCHEMA_VERSION);
        let mode = std::fs::metadata(&path).unwrap().permissions().mode() & 0o777;
        assert_eq!(mode, 0o600);
        let journal: String = conn.query_row("PRAGMA journal_mode", [], |r| r.get(0)).unwrap();
        assert_eq!(journal, "wal");
        drop(conn);
        // Opening again migrates nothing and keeps the version.
        assert_eq!(user_version(&connect(&path).unwrap()).unwrap(), SCHEMA_VERSION);
        // RUBBAN_RS_DB: also create one there, for the Python side to open (schema parity).
        if let Ok(out) = std::env::var("RUBBAN_RS_DB") {
            connect(Path::new(&out)).expect("create");
        }
    }

    /// A version-8 database with 001 rows migrates forward: every thread gets a conversation and
    /// a ticket (data steps 9 and 19), the launch_record rebuild (15) keeps its rows.
    #[test]
    fn old_database_migrates_forward_with_its_rows() {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch("PRAGMA foreign_keys=ON").unwrap();
        for v in 1..=8 {
            conn.execute_batch(MIGRATIONS[v]).unwrap();
        }
        conn.execute_batch(
            "PRAGMA user_version=8;
             INSERT INTO launch_record (id, workspace, member, kind, tmux_session, tmux_window, argv,
               started_at, claude_session_id) VALUES ('L1', 'ws', 'api', 'member_session', 's', 'w',
               '[]', '2026-01-01T00:00:00.000+00:00', 'S1');
             INSERT INTO room_message (id, workspace, thread, author, text, created_at)
               VALUES ('M1', 'ws', 'api', 'user', 'hello there', '2026-01-01T00:00:01.000+00:00');
             INSERT INTO observation (id, launch_id, source, kind, received_at)
               VALUES ('O1', 'L1', 'tmux', 'pane_alive', '2026-01-01T00:00:02.000+00:00');",
        )
        .unwrap();
        migrate(&conn).unwrap();
        assert_eq!(user_version(&conn).unwrap(), SCHEMA_VERSION);
        let (cid, tid, session): (String, String, String) = conn
            .query_row("SELECT id, ticket_id, claude_session_id FROM conversation", [], |r| {
                Ok((r.get(0)?, r.get(1)?, r.get(2)?))
            })
            .unwrap();
        assert_eq!(session, "S1");
        let msg_conv: String =
            conn.query_row("SELECT conversation_id FROM room_message", [], |r| r.get(0)).unwrap();
        assert_eq!(msg_conv, cid);
        let number: i64 = conn.query_row("SELECT number FROM ticket WHERE id = ?", [&tid], |r| r.get(0)).unwrap();
        assert_eq!(number, 1);
        let obs: i64 = conn.query_row("SELECT COUNT(*) FROM observation WHERE launch_id = 'L1'", [], |r| r.get(0)).unwrap();
        assert_eq!(obs, 1);
        let hits: i64 = conn
            .query_row("SELECT COUNT(*) FROM record_fts WHERE record_fts MATCH '\"hello\"'", [], |r| r.get(0))
            .unwrap();
        assert_eq!(hits, 1);
    }

    /// Set RUBBAN_PY_DB to a database the Python implementation created (and used): the Rust
    /// store opens it and reads it without migrating anything.
    #[test]
    fn python_created_database_opens() {
        let Ok(path) = std::env::var("RUBBAN_PY_DB") else { return };
        let conn = connect(Path::new(&path)).expect("open the Python database");
        assert_eq!(user_version(&conn).unwrap(), SCHEMA_VERSION);
        for c in repo::list_conversations(&conn, &["demo"], &Default::default()).unwrap().items {
            repo::conversation_messages(&conn, &c.id, None, 200, None, None).unwrap();
            if let Some(t) = &c.ticket_id {
                repo::require_ticket(&conn, t).unwrap();
                repo::ticket_events(&conn, t).unwrap();
            }
        }
        for l in repo::active_launches(&conn, "demo").unwrap() {
            repo::observations(&conn, &l.id).unwrap();
        }
    }

    #[test]
    fn detail_keeps_only_allowed_scalars() {
        let detail = serde_json::json!({
            "tool_name": "Bash", "prompt": "secret conversation text",
            "tool_input": {"command": "rm -rf /"}, "exit_code": 2, "status": 1.5,
        });
        let kept = clean_detail(detail.as_object().unwrap());
        assert_eq!(kept, r#"{"exit_code": 2, "tool_name": "Bash"}"#);
        assert_eq!(py::dumps_strs(&["\u{e9}"]), "[\"\\u00e9\"]");
        assert_eq!(py::isoformat(&py::fromisoformat("2026-01-01T00:00:00.120+00:00").unwrap()),
                   "2026-01-01T00:00:00.120000+00:00");
    }
}
