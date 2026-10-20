# Data Model — 002-spaces-and-history

Extends [../001-rub-mvp/data-model.md](../001-rub-mvp/data-model.md). Unchanged rules: TOML config
is the source of truth for definitions; SQLite state is written only by Rubban; ids are UUIDv7;
times are UTC with millisecond precision; everything lives in Rubban's owner-only folders
(Constitution X).

## Config (TOML)

### Workspace (shown as "Project") — new fields
| Field | Type | Rules |
|-------|------|-------|
| `history.max_age_days` | int, default `365` | 1–3650. FR-006, D-23. |
| `history.max_messages` | int, default `2000` | Per conversation, 50–20000. |
| `board.start_conversations` | bool, default `true` | FR-018. `false` = CLI only. |
| `presets` | list of Preset | P2, FR-019. |

### Member — new fields
| Field | Type | Rules |
|-------|------|-------|
| `brief` | bool, default `false` | FR-051. Shown in `rub status --show-config`. |
| `worktrees` | bool, default `false` | US8 opt-in (Constitution II v1.5.0). Shown on the board and in status. |

### Preset (P2)
`name` (slug), `mode` (`normal`/`plan`), `model` (optional), `brief` (bool, members only),
`side_windows` (bool). No permission field exists, so a bypass cannot be expressed (FR-019).

### Brief (files, not TOML)
`<config>/briefs/<ws>/instructions.md` (≤ 16 KB) and `<config>/briefs/<ws>/docs/` (≤ 50 files,
≤ 10 MB total). Snapshot per revision: `<state>/briefs/<ws>/<rev>/` with a `manifest.json`
(file names + sha256). `brief_revision` rows (below) number them.

### Spaces — `<config>/spaces.toml`
```toml
[[space]]
name = "client-work"        # slug
title = "Client work"       # user text, shown as is
projects = ["harbour", "atlas"]
```
A project appears in at most one space (validated on load); unknown project names are kept and
shown as missing.

## State (SQLite, schema v9; v10 adds `launch_activation` and `launch_record.exited_at`)

### conversation (new)
| Field | Notes |
|-------|-------|
| `id` | UUIDv7. |
| `workspace` | Project slug. Kept when the project is deleted (history stays readable). |
| `member` | Member slug at creation; NULL for the lead. Kept when the member is renamed or removed (→ "Former members" when absent from config). |
| `folder` | Real path the conversation works in (member path, or its separate copy). |
| `worktree` | Separate-copy slug, NULL otherwise (US8). |
| `title`, `title_source` | `title_source` ∈ `first_message`, `user`, `migrated`. ≤ 200 chars. |
| `state` | `running`, `stopped`, `archived`. Derived `running` is re-checked against the live launch; see transitions. |
| `start_mode` | `normal`, `plan`. |
| `origin` | `new`, `branch`, `after_clear`, `plan_member`, `related`, `migrated`. |
| `origin_id` | Conversation it came from (branch, after_clear, plan_member, related). `related` carries nothing over but the link (spec US2 scenario 4). |
| `claude_session_id` | Bound Claude session (R1); NULL until known. |
| `bound_at`, `bound_source` | `launch_flag` (we passed `--session-id`) or `hook` (first verified SessionStart). |
| `brief_revision_started` | Revision given at the conversation's **first** launch; immutable; NULL when the brief was not given. Per-launch revisions live on `launch_record.brief_revision`. "Outdated" = `brief_revision_started` ≠ current revision (a resume does not clear it: the first instructions may persist until compaction, research F4). |
| (resume, branch) | A conversation that started with a brief (`brief_revision_started` not NULL) is given the current brief again on resume or branch even if its member is no longer ticked: it was the conversation's own choice. One that started without is given it only while the member is ticked. |
| `created_at`, `last_activity_at` | `last_activity_at` = latest record row or lifecycle event. |
| `pruned_at` | Set when retention removed any record row (FR-006). |
| `resume_failed` | Last failed resume reason code, cleared by a successful launch. |

Indexes: `(workspace, last_activity_at DESC)`, `(workspace, member, last_activity_at DESC)`,
`claude_session_id` unique where not NULL.

**Transitions**

```text
          start / resume / branch(new)          stop | pane dead | session ended
 (none) ───────────────────────────► running ───────────────────────────────────► stopped
                                        ▲                                            │
                                        └──────────── resume (if resumable) ─────────┘
 stopped ──archive──► archived ──unarchive──► stopped        running ──archive──► refused (FR-034)
 running ──/clear observed──► stopped (this one) + new conversation (origin after_clear, running)
```

### folder_claim (new) — FR-012, R4
| Field | Notes |
|-------|-------|
| `folder` | Real path, in `canonical_folder`'s spelling (the folder's own case). **Primary key**: two running conversations can never share a folder. Rows written before that spelling are respelt once by schema migration 11. |
| `conversation_id`, `launch_id`, `claimed_at` | |

Inserted in the same transaction as the launch record; deleted when the launch ends (reconciler:
pane dead, `end_launch`, every tick for ended launches).

### launch_record — changed
Adds `launch_mode` (`new`, `resume`, `branch`; `kind` is unchanged), `permission_mode` (latest
reported, with `permission_mode_at`), `brief_revision` (revision supplied to this launch, NULL if
none) and `board_origin` (bool: requested from the board). A launch is linked to conversations
through `launch_conversation` (below), not a single column, because `/clear` splits one launch
across two conversations. Auxiliary-window launches have no conversation.

### launch_conversation (new) — FR-008
| Field | Notes |
|-------|-------|
| `launch_id`, `conversation_id`, `claude_session_id` | One row per Claude session id seen on a launch. Primary key `(launch_id, claude_session_id)`. |
| `from_at`, `to_at` | When this session id became current on the launch and when it stopped (NULL while current). |

### launch_activation (v10)
`launch_id`, `conversation_id`, `from_at`, `to_at`: one row per time a launch worked in a
conversation, kept by triggers on `launch_conversation` (an in-session `/resume` back to a session
opens a new row instead of overwriting the earlier one). Plan capture and clear judge ownership by
these intervals. `launch_record.exited_at` (v10) records when the session's process was seen gone;
`ended_at` stays NULL for a natural exit (the card shows Offline), while leftovers such as the
launch's brief copy are swept.

Routing rule: every hook event carries `session_id`; ingest finds the row for (launch, session
id) and attributes the event, reply or plan capture to **that** conversation. An event whose
session id is unknown on its launch is dropped (`session_mismatch`), except a verified
SessionStart, which opens a new row and an `after_clear` conversation. A late Stop of the old
session therefore lands in the old conversation, never the new one. Session naming is unchanged; `tmux_window` is `claude` or `wt-<slug>` (R3).

### room_message — changed
Adds `conversation_id` (NOT NULL from v9), set from the routing rule above. `thread` stays for 001
compatibility and is no longer used to select or delete rows: 001's name-based cleanup
(`drop_unknown_threads`) is retired (FR-005). Retention applies per conversation with the
project's limits.

### observation — changed
Adds `claude_session_id` (from the envelope), so a conversation's timeline selects observations by
its own session ids, and observations before a `/clear` stay with the earlier conversation.

### search_doc (new) and record_fts (FTS5)
`search_doc(rowid INTEGER PRIMARY KEY, kind ∈ message|title, ref_id, conversation_id, workspace,
member, author, created_at, text)` is the single content table: one row per retained message and
one per conversation title. `record_fts` is an FTS5 table with `content='search_doc'`,
`content_rowid='rowid'`, column `text`, tokenizer `unicode61 remove_diacritics 0`. Triggers on
`room_message` and `conversation` (insert, title update, delete) maintain `search_doc`, and triggers
on `search_doc` maintain `record_fts`, so clear, retention and renames change the index in the same
transaction (FR-031). Title-only conversations are searchable.

### plan_version (new) — FR-045, Constitution VI plan exception
| Field | Notes |
|-------|-------|
| `conversation_id`, `sha256`, `name`, `captured_at`, `size`, `truncated` | Primary key `(conversation_id, sha256)`. |
| file | `<state>/plans/versions/<conversation_id>/<sha256>.md` (≤ 256 KB copy). |

Capture: lead plan conversations write to `<lead folder>/plans/<launch_id>/` (`plansDirectory` =
`./plans/<launch_id>`, per launch — Claude Code honours it only inside the project root, S3, so
member plan files are not captured and `~/.claude/plans` is never read); only files written after
the conversation took over the launch (`launch_conversation.from_at`) are taken; on each verified Stop and on each board open, the service copies the newest file whose
hash is new into the conversation that the routing rule names. At most 20 versions per
conversation (oldest dropped). **Retention**: a version older than the project's
`max_age_days` is deleted on read and by the reconciler's retention sweep (every 10 minutes), so an
idle conversation's plans still expire; clear deletes all versions and the launch folders.

### pin (new)
`user_id`, `conversation_id`, `pinned_at`. Primary key `(user_id, conversation_id)`. Per user.

### plan_review (new) — FR-042, FR-045
| Field | Notes |
|-------|-------|
| `id`, `conversation_id`, `user_id`, `reviewed_at` | |
| `target_kind` | `reply` or `plan_file`. |
| `target_ref` | `room_message.id`, or `<file name>@<sha256>` of the plan document. |

A newer reply or a changed file hash has no review until marked again.

### lifecycle_event (new) — FR-017, FR-036
| Field | Notes |
|-------|-------|
| `id`, `conversation_id`, `at` | |
| `kind` | `started`, `resumed`, `branched`, `stopped`, `ended`, `archived`, `unarchived`, `renamed`, `cleared`, `resume_failed`, `start_refused`, `plan_reviewed`, `brief_changed`, `implementation_started`. |
| `user_id` | NULL when observed rather than requested. |
| `source` | `board`, `cli`, `hook:<Event>`, `tmux`. |
| `detail` | Small JSON: refusal code, failure class, new title length (never text). |

The timeline (FR-036) merges these with the conversation's launches' `observation` rows (001),
which never hold content.

### brief_revision (new)
`workspace`, `revision` (int, increasing), `created_at`, `user_id`, `sha256` (of the snapshot
manifest). Primary key `(workspace, revision)`.

### Removed / changed behaviour
- `<state>/active.lock` (host-wide active workspace) is retired; per-project locks
  `<state>/locks/<ws>.lock` serialise `up`/`down` of one project (R4).

## Derived views

- **Conversation list item**: `{id, title, member, state, start_mode, live lane (001 card for its
  running launch), permission_mode (+source, age), resumable (available/no/unknown + reason), pinned,
  archived, last_activity_at, brief_outdated}`.
- **Project summary** (Home): `{project, space, state (running / partly / stopped), needs_you,
  last_activity_at, running_conversations}`; `needs_you` uses the board header's one rule
  (`service/summary.py` `needs_you`): Waiting on me, Ready to review, a failed turn, or Unknown
  other than "starting" (no signal), for the viewer; items carry `kind` (lead or member).
- **Resumable** (R6): `available` when bound + version supported + the transcript path is a
  non-empty regular file readable by the user (never opened); `no` with reason (`never_bound`,
  `expired`, `version`, `failed` after an observed failed resume); `unknown` when the check cannot
  run. `available` is a candidate signal, labelled as such: a resume that then fails sets `no` /
  `failed` with the observed reason.

## Relationships

```text
Space 1─* Project(workspace) 1─* Member
Project 1─* Conversation *─1 Member (nullable: lead; kept after member removal)
Conversation *─* launch_record via launch_conversation;  launch_record 1─* observation
Conversation 1─* room_message (record) ── record_fts
Conversation 0..1─ folder_claim (while running)
Conversation 1─* lifecycle_event, plan_review, plan_version;  board_user *─* Conversation via pin
Conversation *─1 Conversation (origin_id: branch, after_clear, plan_member, related)
Project 1─* brief_revision
```
