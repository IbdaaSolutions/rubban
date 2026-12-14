# Data model: Conversations as tickets

State database schema v18 → v20. Config: workspace TOML gains `[tickets]`.

## Config — `[tickets]` in the workspace file

| Key | Type / default | Notes |
|-----|----------------|-------|
| `prefix` | 1–6 ASCII letters, upper-cased; default (only when free, else a digit is appended): initials of the slug's words split on `-`/`_` when there are 2–4 words, else the slug's first two letters; upper-cased, letters only (`my-web-app` → `MWA`, `rubban` → `RU`) | Unique among configured projects and their historical prefixes (see `ticket_prefix`). |
| `lead_may_add_agents` | bool or absent (absent: as the server says) | Project default for FR-014; a ticket may override. The server's own `[tickets] lead_may_add_agents` in `rubban.toml` (bool, `false`) is the default for a project that sets none: the most specific setting that is set wins (conversation, project, server). Versions before the server setting wrote `lead_may_add_agents = false` into any project file that needed a `[tickets]` block; that stays the project's own "off" until changed (`rub project set --lead-may-add-agents server`, or "As the server says" in the project's settings). |
| `folder_limit` | int 1–8, `3` | Running threads per folder (FR-020a), the lead's folder included. |

Changed with `rub project set --ticket-prefix X --lead-may-add-agents on|off|server --folder-limit N`
and the board's project settings, under `lock.config` (T1.12).

## v19 — new tables and columns

### ticket
| Field | Notes |
|-------|-------|
| `id` | UUIDv7, primary key. |
| `workspace` | Project slug. |
| `number` | Integer ≥ 1, unique per `workspace`; never reused, except the newest number of a dropped unused ticket. |
| `title` | ≤ 200 chars, `''` until the first message. |
| `title_source` | `first_message`, `session`, `user`, `migrated`. |
| `title_settled` | 0/1. Set to 1 by a user rename, after the starting thread's 3rd recorded reply, or by migration. |
| `title_replies` | Recorded replies of the starting thread counted for titles (0–3). |
| `state` | `open`, `closed`, `archived`. |
| `started_agent` | `''` (lead) or member slug. |
| `lead_may_add` | NULL (follow the project, which may follow the server), 0, 1. |
| `bootstrap` | 0/1; 1 only for the lead conversation `rub up` starts (research R9). |
| `created_at`, `last_activity_at`, `closed_at` | |

Unique `(workspace, number)`; index `(workspace, state, last_activity_at DESC)`.

**Transitions**: `open → closed` (close: running threads stopped first) `→ open` (reopen);
`closed → archived → closed`. An unused `bootstrap` ticket (research R9) is hidden from lists
while its lead runs. Once no session works in it, any ticket nothing was ever written in is
dropped by the retention sweep and by every new ticket's start, in its own transaction, before it is numbered (`repo.drop_empty_tickets`), with its conversations and launches;
the counter steps back when it held the newest number. No other ticket is deleted by Rubban.

### ticket_counter
`workspace` PK, `next_number` (≥ 1). Incremented in the ticket-creating transaction.

### ticket_prefix
`prefix` PK → `workspace`, `first_used_at`. Every prefix a project has numbered tickets under,
recorded when its first ticket is created and on `rub project set --ticket-prefix`. **Prefixes are
reserved across projects for good**: a prefix is free only if no other project uses it now or has
a row here. An old reference resolves through this table to its project, then by number (so no
per-ticket alias rows are needed). A ticket refused because its prefix belongs to another project
is `prefix_taken`.

### ticket_agent (roster)
| Field | Notes |
|-------|-------|
| `ticket_id`, `agent` | PK. `agent` = `''` for the lead, member slug otherwise. |
| `added_at`, `added_by` | `start`, `user`, `lead`. |
| `added_how` | `started`, `mention`, `choice`, `lead_request`, `migrated`. |
| `user_id` | Who added or confirmed; NULL for `lead` with the setting on. |
| `removed_at` | NULL while in the roster. |

### ticket_event
`id`, `ticket_id`, `at`, `kind` ∈ `created`, `agent_added`, `agent_removed`, `agent_requested`,
`request_approved`, `request_declined`, `request_expired`, `switched`, `alongside`, `renamed`,
`resumed_in`,
`title_proposed`, `title_settled`, `closed`, `reopened`, `archived`, `unarchived`; `agent`,
`user_id`, `source` (`board`, `cli`, `lead`, `hook:Stop`), `detail` (allow-listed JSON: `from_ticket`,
`reply_n`, `choice`; **never text**).

### agent_request
| Field | Notes |
|-------|-------|
| `id` | UUIDv7; shown as a short ref. |
| `ticket_id`, `agent` | |
| `launch_id` | The verified lead launch that asked. |
| `state` | `pending`, `approved`, `declined`, `expired`. Pending expires after 30 min. |
| `choice` | `start`, `switch`, `alongside` (set on approval). |
| `requested_at`, `decided_at`, `decided_by` | |

One pending request per `(ticket_id, agent)` (partial unique index).

### conversation — added columns
`ticket_id` (→ ticket, NULL only transiently inside migration), `thread_ref` (`''` for the
ticket's first thread; every later thread is `<agent>-N` or `<agent>`: a member's first thread in
the ticket is `backend`, then `backend-2`, …; later threads of the agent the ticket started on are
`<agent>-2`, `-3`, with `lead` as the Lead's agent name, e.g. `lead-2`). Branch and related
conversations start a new ticket; the ticket link is the conversation's existing `origin_id`
(shown on both tickets). Implementation conversations that replace plan conversations (002) join
the same ticket. Unique `(ticket_id, thread_ref)`. A conversation's
title mirrors its ticket's title (kept in step by `repo`), so 002's search triggers keep working
without a `search_doc` rebuild.

### launch_record — added column
`session_name` (the `--name` given; NULL for launches before v19).

## v20 — folder_claim rebuild (in place: no table references it)

| Field | Notes |
|-------|-------|
| `conversation_id` | **Primary key** (one claim per running conversation). |
| `folder` | Canonical spelling; **indexed, not unique**. |
| `launch_id`, `claimed_at` | |

Invariants checked in `claim_folder` inside the launch transaction:
`count(folder) < folder_limit` else `folder_held` (002's refusal, now meaning "full", with every holder); no other running conversation with the same
`(ticket_id, agent)` else `already_in_ticket`.

## Derived (not stored)

- **Thread ID** (fixed label) = `<PREFIX>-<number>` + (`-<thread_ref>` if not `''`).
- **Address** (observed) = the launch's `session_name`: at launch it is `<ref>` for the ticket's
  first thread, else `<ref>-<agent>`, plus `-<worktree>`; it does not change on `/clear`.
- **Agent state in a ticket** (FR-016): `not_started` (in roster, no conversation),
  `starting`, `running` (+001 lane), `stopped`, `busy_elsewhere` (no conversation here but the
  member runs for other tickets — informational now that alongside is allowed), `unknown`.
- **Shared-folder warning** (R8): per running conversation, list of other claims on its folder
  with `write_state` ∈ `read_only`, `changing_now`, `may_change`, `unknown`, and `level` ∈
  `info`, `caution`.

## Relationships

```text
ticket 1─* conversation (thread_ref)      ticket 1─* ticket_agent      ticket 1─* ticket_event
ticket 1─* agent_request                  conversation 1─0..1 folder_claim
ticket_prefix *─1 project (by workspace)
launch_record *─* conversation (launch_conversation, unchanged)
```

## Migration (v19 data step, R10)

Per project, oldest first: create a ticket per conversation, except `plan_member` and
`after_clear` conversations, which join their origin's ticket (thread refs `member`, `member-2`, …).
Roster = the agents that have a conversation in the ticket (`added_how = migrated`). Counter set
to max number + 1. Titles copied, `title_settled = 1`.
