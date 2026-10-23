# Implementation Plan: Conversations as tickets

**Branch**: `011-conversation-tickets` | **Date**: 2026-10-22 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/011-conversation-tickets/spec.md`

## Summary

A **ticket** sits above 002's per-agent conversations: an ID (`RB-1083`), a title that settles, a
roster and one thread per agent. Agents start on demand (mention, choice, or a Lead request that
the user confirms unless "Lead may add agents" is on). A member folder may hold several running
threads, one per ticket, up to a limit, with an evidence-based shared-folder warning (D-26
changed by the maintainer). Each thread's session name is its address (`RB-1083-backend`), so
the Lead of one ticket never reaches another ticket's thread. Titles come from a marker line in
the starting thread's own final replies (no model call). The board's left pane shows the open
ticket's roster; everything is addressable by ref from the board and CLI.

## Technical Context

**Language/Version**: Python 3.14 (service, CLI); TypeScript 5 / React 19 (board).

**Primary Dependencies**: Typer/Click, FastAPI, sqlite3, tmux, existing board stack. **No new
dependency** (R5, R6 reject MCP for that reason).

**Storage**: state DB schema v18 → v19 (tickets, roster, events, requests, conversation and
launch columns) → v20 (`folder_claim` rebuild). Workspace TOML gains `[tickets]`.

**Testing**: pytest unit (refs, roster rules, title marker, claims, migration), contract (ticket
API, room mentions, request decision, auth), integration (several threads per folder in tmux,
`rub up` lead-only, request-agent env verification), host (H1–H3 with real `claude`); Vitest
(ref parsing, roster ordering, warning wording choice); Playwright (open by ref, roster pane,
request approval, warning, Arabic, phone, axe AA).

**Target Platform**: macOS (Apple silicon) host; Chrome/Safari desktop and phone.

**Project Type**: CLI + local web service + web board.

**Performance Goals**: open a ticket by ref < 5 s end to end (SC-003); roster and warning updates
within one live push (SC-007).

**Constraints**: no model call, no transcript, no tool input stored; no allow-rule added to any
session's permissions; nothing in member folders; every board string in every locale.

**Scale/Scope**: one owner; tens of members per project; folder limit 1–8 (default 3);
thousands of tickets per project over retention.

## Constitution Check

| Principle | Status |
|---|---|
| I Official CLI only | PASS — titles come from the session's own final reply (R5); Rubban never calls a model. |
| II Members not Rubban's | PASS — per-ticket instructions go through `--append-system-prompt-file` from Rubban-owned files (R7); several sessions in one folder are separate `claude` processes Rubban starts as before; Rubban writes nothing in the folder. |
| III One member, one context | PASS — every thread is its own session in its member's folder; nothing merged. "Members MUST NOT share a session" holds: same folder, separate sessions. |
| IV Permissions stand | PASS — `request-agent` runs through the lead's own Bash permission rules; Rubban adds no allow rule (R6). "Lead may add agents" only starts sessions; it never answers a prompt and is named apart from Claude Code's modes (FR-014a). Busy-agent switches need the user. |
| V Truthful state | PASS — warning write states come only from plan mode and observed tool names, else `may_change`/`unknown` (R8); agent states include `unknown`. |
| VI Real sessions only | PASS — threads keep only board messages and final replies; the title marker is read from the reply already kept; the ticket view never merges threads (FR-022) and says linked threads are not a full record. The ticket title labels every thread of the ticket as metadata (like 002's first-message title), never as thread content. |
| VII Documented interfaces | PASS with host tests — `--name` as address, `--append-system-prompt-file`, Stop's `last_assistant_message` are documented; H1 (two names in one folder), H2 (marker line survives), H3 (Bash sees launch env) are MEASURED before use. |
| VIII Private by default | PASS — new routes behind sign-in, Origin, CSRF and `authz`; `request-agent` verifies the launch token, so another local process cannot pose as the lead without it. |
| IX Generic tool | PASS — prefix derived from config; no workspace names in code. |
| X Public-safe | PASS — `rub`'s absolute path is filled at runtime into state files only; docs use placeholders. |
| XI Multilingual | PASS — new keys in every locale; refs, addresses and agent names are isolated LTR islands; titles stored as written. |
| XII Every screen | PASS — roster pane, warnings, request decisions and the busy-agent dialog designed for phone width first. |

**Decisions to record** (docs/decisions.md): **D-29** conversations as tickets (supersedes D-20's
always-full thread list, extends D-23); **D-30** several running threads per folder, folder limit,
shared-folder warning (supersedes D-26 in part; also delivers 004's parked US2 "several lead
conversations"). Maintainer approvals are in the spec's Clarifications (2026-10-22).

Post-design re-check: unchanged.

## Project Structure

### Documentation (this feature)

```text
specs/011-conversation-tickets/
├── spec.md  plan.md  research.md  data-model.md  quickstart.md
├── contracts/cli.md  contracts/api.md  contracts/session-instructions.md
├── checklists/requirements.md
└── tasks.md
```

### Source Code

```text
src/rubban/
├── config/models.py            # TicketsCfg ([tickets] prefix, lead_may_add_agents, folder_limit); prefix uniqueness
├── store/db.py                 # v19 tables/columns, v19 data step, v20 folder_claim rebuild
├── store/repo.py               # tickets, refs, counter, roster, events, requests; claim_folder limit; title mirror
├── store/tickets.py            # new: pure ref parsing/formatting, thread_ref allocation, title marker parsing
├── launch/argv.py              # --name = address; combined append-prompt file
├── launch/conversation.py      # start in ticket; per-thread tmux window; lock per address; folder_held/already_in_ticket
├── launch/lead.py              # generic CLAUDE.md; per-ticket instructions file
├── launch/ticket_template.md   # new (model-facing, contracts/session-instructions.md)
├── launch/ticket_lead_template.md  # new
├── launch/lock.py              # lock key by (ws, address)
├── launch/project.py           # rub up / board up: lead only; stop one window
├── launch/tmux.py              # ticket window naming; kill window
├── service/ingest.py           # title marker on Stop; session_name binding; empty-ticket cleanup
├── service/live.py             # view.ticket; threads per roster; shared-folder warning; ticket push
├── service/summary.py          # agent_request needs-you items
├── service/app.py              # ticket routes, refs resolve, agent requests, room mentions add agents
├── service/reconcile.py        # per-conversation lookups; request expiry
├── cli/ticket.py               # new: rub ticket …
├── cli/conversation.py, cli/session.py, cli/project.py, cli/__init__.py   # refs, rub up, settings, registration
board/src/
├── api.ts                      # ticket types and calls; NeedsYouItem union
├── app/tickets.ts              # new: ref parsing, roster ordering, warning choice (pure)
├── app/router.ts               # #/p/<p>/c/<REF>[/<agent>], legacy #/c/<uuid> redirect
├── app/live.tsx                # view.ticket, ticket message
├── app/ThreadList.tsx          # roster pane, show all agents, add agent
├── app/AddAgent.tsx            # new: add/busy dialog (switch / run alongside)
├── app/SharedFolderNote.tsx    # new: warning in roster rows and above the composer
├── app/Composer.tsx, Thread.tsx, Header.tsx   # ref + title (source, settled), lead-may-add switch, warning slot
├── app/ConversationList.tsx, CommandPalette.tsx, Search.tsx, Queue.tsx, QueueDetail.tsx, App.tsx
i18n/{en,ar}/board.json, cli.json
tests/unit/test_tickets.py (new), test_migration_v9.py, test_ingest.py, test_config.py, test_argv_builder.py, test_lead_roster.py, test_cli_conv.py
tests/contract/test_conversations_api.py, test_room.py, test_api_auth.py
tests/integration/test_folder_claim.py, test_up_down.py, test_conversation_launch.py, test_lead.py
tests/host/test_spike_ticket_names.py (new: H1–H3)
tests/fixtures/board_demo.py    # tickets, requests, shared folder
board/tests/unit/tickets.test.ts (new); board/tests/e2e/board.spec.ts, history.spec.ts
docs/decisions.md (D-29, D-30), README.md, examples/*.toml
```

**Structure Decision**: existing layout; new modules only for the new concern (`store/tickets.py`,
`cli/ticket.py`, two templates, three board files).

## Design notes

1. **Start path**: every new conversation goes through `tickets.start(ws, agent, with_, …)`:
   creates the ticket (counter in the same transaction), the roster row, then `conv.start` with
   `ticket_id`, `thread_ref=''`, address = ref. Adding an agent = roster row + `conv.start` with
   `thread_ref = allocate(member)` and address `ref-member`.
2. **Claims**: `claim_folder(conn, folder, conversation, ticket, agent, limit)` counts and checks
   in the launch transaction (R3); refusals become `LaunchRefusedError(folder_held |
   already_in_ticket)`; exit 4 / HTTP 409 with holders.
3. **One-per-member lookups**: replace `find_session_launch(ws, member)`, `running_in_window`,
   `thread_conversation` uses with conversation-scoped lookups; keep a project-wide "running
   threads of member" query for busy checks and cards.
4. **Room mentions**: before pasting, for each mention not in the roster: add (how `mention`),
   start, wait until its launch is bound (existing start wait), then paste with addresses. A start
   failure aborts the send and reports which agent failed (nothing pasted).
5. **Requests**: CLI `request-agent` verifies env (`RUBBAN_LAUNCH`, token hash compare as hook
   ingest does), writes `agent_request`, pushes a summary revision via the DB revision the service
   already polls, then polls the row until decided or `--wait`.
6. **Titles**: ingest `_record_reply` → if conversation is the ticket's starting thread and rules
   allow, parse marker, update ticket title (+ mirror to its conversations) and `title_replies`;
   settle at 3. `title_from_first_message` writes the ticket title.
7. **Board**: ThreadList receives `TicketDetail` from live; roster order: started agent first,
   then by `added_at`; "show all agents" appends non-roster members (dimmed, with "Add").
   Opening a non-roster member's row offers Add (no auto-start, FR-017).

## Complexity Tracking

No constitution violations. Two deliberate scope costs, recorded for review:

| Cost | Why needed | Simpler alternative rejected because |
|------|------------|-------------------------------------|
| `folder_claim` rebuild + per-thread tmux windows | Maintainer: several agents in one working folder | Worktrees only: maintainer asked for same folder |
| `rub ticket request-agent` env-verified CLI for the lead | Lead must ask mid-turn and get an address back | Reply marker only works at turn end; MCP adds a dependency and a server |
