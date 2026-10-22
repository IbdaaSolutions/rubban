# Data model: Session actions (006)

Schema v12 → **v13**: three new tables and one nullable column, `room_message.kind`
(NULL, or `retry`). All live in Rubban's
owner-only state database (Principle VI, X).

## saved_prompt

| Column | Type | Rule |
|--------|------|------|
| id | TEXT PK | UUIDv7 (D-06) |
| workspace | TEXT NOT NULL | the project |
| scope | TEXT NOT NULL | CHECK in (`project`, `member`, `lead`) |
| member | TEXT NULL | set if and only if scope = `member` |
| label | TEXT NOT NULL | 1–80 characters, no control characters |
| text | TEXT NOT NULL | 1–`MAX_CHARS` characters, `text_problem` passes; starts with `/` ⇒ equals `/compact` |
| created_by, created_at | TEXT NOT NULL | user id, ISO time |
| updated_by, updated_at | TEXT NULL | user id, ISO time |

Index `(workspace, scope, member)`. At most 50 rows per `(workspace, scope, member)`: checked
on insert, `prompt_limit`. Deleting a project's config does not delete its rows. They are
inert, and removed when the project is removed from Rubban (existing workspace clean-up, if
present; otherwise kept, which is harmless).

Order on the board: scope match first (member or lead), then project. Within a scope, by label.

## attachment

| Column | Type | Rule |
|--------|------|------|
| id | TEXT PK | UUIDv7 |
| conversation_id | TEXT NOT NULL | FK conversation(id) ON DELETE CASCADE |
| launch_id | TEXT NOT NULL | the launch it was uploaded to |
| state | TEXT NOT NULL | CHECK in (`uploaded`, `sending`, `sent`) |
| reserved_at | TEXT NULL | set on `sending`; a reservation older than 1 h is released |
| message_id | TEXT NULL | room_message(id) once sent |
| uploaded_by, uploaded_at | TEXT NOT NULL | |
| media_type | TEXT NOT NULL | CHECK in (`image/png`, `image/jpeg`, `image/gif`, `image/webp`) |
| size | INTEGER NOT NULL | 1–10,485,760 |
| name | TEXT NOT NULL | display only, sanitised, ≤120 characters |

File: `<state>/attachments/<conversation_id>/<id>.<ext>` (0600, dir 0700). The extension comes
from the media type. Index `(conversation_id)`, `(message_id)`.

Lifecycle:

- `uploaded` (`message_id` NULL) → `sending` (reserved by one compose, atomically) → `sent`
  (`message_id` set in the message's transaction), or back to `uploaded` on refusal or
  failure;
- deleted with its message (retention sweep of orphans), with the record (clear), by its
  uploader while `uploaded`, or after 24 h unsent;
- quota: ≤20 unsent per user, ≤200 MB unsent in total.

## session_lock

| Column | Type | Rule |
|--------|------|------|
| id | TEXT PK | UUIDv7 |
| conversation_id | TEXT NOT NULL | FK conversation(id) ON DELETE CASCADE |
| locked_by, locked_at | TEXT NOT NULL | |
| unlocked_by, unlocked_at | TEXT NULL | both set together |

A unique partial index on `conversation_id WHERE unlocked_at IS NULL` allows at most one open
lock. Lock when already locked returns `already_locked`; unlock when not locked returns
`not_locked`. History is kept for the audit (FR-008), shown in the conversation's timeline as `locked` and
`unlocked` entries, and pruned with the conversation. Clear deletes the conversation's
**closed** `session_lock` rows only. An **open** lock is kept, so Clear never silently unlocks a
conversation.

## Card and conversation fields (additive)

- `card.session_lock`: `{by: string, by_removed: bool, at: ISO}` | null.
- `card.retry_block_reason`: null when Retry may be pressed. Otherwise `not_rate_limited`,
  `locked`, `composer_disabled`, or a composer block code.
- `card.compact_block_reason`: null, or `locked`, `composer_disabled`, `too_old`, `working`,
  `waiting_on_me`, `offline`, `unknown`. (`not_submitted_draft` and `dialog_showing` are
  results of a press, read from the screen at that moment, not block reasons.)
- `card.attach_block_reason`: null, or `locked`, `composer_disabled`, `too_old`,
  `no_conversation`.
- `card.restart_block_reason`: null, or `waiting_on_me`, `no_conversation`, `not_resumable`.
- `conversation.session_lock`: as on the card.
- Message (`message_json`): `attachments: [{id, name, size, media_type}]`, and
  `kind: "retry"` on a Retry message.

## Block precedence (board and service agree)

`locked` > `composer_disabled` > the action's own fixed precondition (`not_rate_limited` for
Retry, `too_old` for Compact and Attach) > `waiting_on_me` > lane reasons. A precondition that
no press can change is reported before a passing state, so the button explains why it will never
work rather than why it does not work right now. Restart ignores `locked` and
`composer_disabled`, because it is a lifecycle action.
