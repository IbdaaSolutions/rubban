# Implementation Plan: Say how a conversation ended

**Branch**: `013-close-outcomes` | **Date**: 2026-10-30 | **Spec**: [spec.md](spec.md)

## Summary

A closed or archived conversation (ticket, 011) gets one current **outcome**: `done`, `dropped`,
`replaced` (with the replacing ticket), `inactive` (auto-close, with its period) or
`not_recorded`, plus an optional note. The Lead can **suggest** an outcome with a new
`rub ticket suggest-close` command (the same identity check as `request-agent`); the board shows
the suggestion and opens the Close dialog filled in. A per-project **auto-close** setting
(`[tickets] auto_close_days`, off by default) lets the service close idle conversations from its
main loop. Everything is stored on the `ticket` row and in `ticket_event`.

## Technical Context

**Language/Version**: Python 3.14 (service, CLI); TypeScript + React (board)
**Primary Dependencies**: FastAPI, Typer, sqlite3; React, Vite, react-i18next
**Storage**: Rubban's SQLite state database (schema 21 → 22)
**Testing**: pytest (unit, contract), vitest, Playwright e2e (`node scripts/e2e.mjs`)
**Target Platform**: macOS / Linux host; board in any modern browser, phone width included
**Constraints**: no conversation text in `ticket_event.detail` (Constitution VI); Truthful State
(V): no outcome is inferred, unknown or stale threads block auto-close
**Scale/Scope**: one migration, ~4 routes touched, 4 CLI commands, 3 board dialogs/views

## Constitution Check

| Principle | How this plan holds |
|---|---|
| II Members not Rubban's | Only the Lead's conversation instructions change; member briefs untouched. |
| IV User's permissions | A suggestion never closes, stops or answers anything; the user confirms. |
| V Truthful State | `not_recorded` for anything not chosen; `inactive` only by the rule, with source `rubban` and the period; a live thread (running, unknown or stale) blocks auto-close. |
| VI Real sessions | The suggested note is the Lead's own words given through `rub`, kept on the ticket row like a title, cleared with the conversation's records; events keep only the outcome word, ref and period. |
| VIII Private | Every route signed in, CSRF-checked, authorised with the existing close/stop action. |
| X Public-safe | No paths or names added to the repo. |
| XI i18n | Every new board and CLI string in en and ar; IDs direction-isolated. |
| XII Every screen | Dialogs are the existing sheets; the filter is a select; checked at phone width. |

No violations; no complexity tracking needed.

## Design

### Data (migration 22)

`ticket` gains (all NULL by default):

| Column | Meaning |
|---|---|
| `outcome` | `done` / `dropped` / `replaced` / `inactive` / `not_recorded`; NULL while open |
| `outcome_note` | ≤ 500 chars, as written |
| `outcome_ticket` | the replacing ticket id (`REFERENCES ticket(id) ON DELETE SET NULL`) |
| `outcome_days` | the auto-close period used (`inactive` only) |
| `outcome_source` | `board` / `cli` / `rubban` / `migrated` |
| `outcome_suggested` | 1 when the user confirmed a Lead suggestion |
| `outcome_at` | when set |
| `suggested_outcome`, `suggested_note`, `suggested_ticket`, `suggested_at` | the current Lead suggestion, NULL when none |

Data step: every `closed` / `archived` ticket gets `outcome = 'not_recorded'`,
`outcome_source = 'migrated'`, `outcome_at = closed_at`.

`ticket_event` is rebuilt (CHECKs cannot be altered) with new kinds `outcome_set`,
`outcome_cleared`, `close_suggested`, `suggestion_dismissed`, and source `rubban` allowed.
`TICKET_EVENT_DETAIL_KEYS` gains `outcome`, `outcome_ref`, `days`, `suggested`, `reason`
(scalars only, never the note).

Rules (repo):
- `set_ticket_state(... → closed|archived)`: if `outcome` is NULL, set `not_recorded` with the
  event's source. `→ open`: clear every `outcome*` column and the suggestion, event
  `outcome_cleared`.
- `set_outcome(conn, ticket_id, outcome, *, note, replaced_by, days, source, user_id,
  suggested=False)`: only while closed/archived (`ConversationError("not_closed")`); `replaced`
  needs another ticket of the same workspace (`replaced_by_invalid`), others must not name one;
  note ≤ 500 (`note_too_long`); user sources may set only `done|dropped|replaced`
  (`bad_outcome`). Event `outcome_set` with `outcome`, `outcome_ref`, `days`, `suggested`.
- `suggest_close(conn, ticket_id, outcome, *, note, replaced_by)`: only while open, same
  validation; replaces any current suggestion; event `close_suggested` (no note).
- `dismiss_suggestion(conn, ticket_id, *, reason, source, user_id)`: reason `dismissed` /
  `user_wrote` / `closed`; event `suggestion_dismissed`.
- `auto_close_candidates(conn, workspace, days, now)`: open tickets whose
  `max(last_activity_at, last reopened event)` is older than `days`, with no live launch in any of
  their conversations, no pending agent request, no current suggestion.
- `list_tickets(..., outcome=None)` and `list_conversations(..., outcome=None)` filter by the
  ticket's outcome (`outcome` given implies archived ones are included).
- Clearing a ticket's records (`DELETE /tickets/{id}/record`) also nulls `outcome_note` and
  `suggested_note`.

### Close flow

`launch.conversation.close_ticket(..., outcome=None, note=None, replaced_by=None,
suggested=False)` validates the outcome **before** stopping any thread, then stops, closes, sets
the outcome (or `not_recorded`) and dismisses any suggestion (`closed`).
`auto_close(locs, conn, ws, now)` closes each candidate with `outcome='inactive'`,
`outcome_days`, source `rubban` (nothing to stop: candidates have no live launch).

Runner: `AUTO_CLOSE_EVERY = 15 * 60`; first pass at start; for every project with
`tickets.auto_close_days` set; broadcast when anything closed.

Ingest: a `prompt_submitted` whose origin is the user (`user` / `board`) in any conversation of a
ticket with a current suggestion older than the prompt dismisses it (`user_wrote`).

### API (board)

- `POST /api/v1/tickets/{id}/close` body (all optional): `{"outcome": "done"|"dropped"|"replaced",
  "replaced_by": "<ticket id or ref>", "note": "...", "suggested": true}` → 202 as today.
  Errors: 400 `bad_outcome` / `note_too_long`, 409 `replaced_by_invalid`.
- `PUT /api/v1/tickets/{id}/outcome` body `{"outcome", "replaced_by"?, "note"?}` → 200
  `TicketDetail`; 409 `not_closed`. Action: the same as close.
- `DELETE /api/v1/tickets/{id}/suggestion` → 200 `TicketDetail` (dismiss).
- `TicketItem` gains:
  - `outcome`: `{"value", "note", "replaced_by": {"id","ref","title"}|null, "days", "source",
    "suggested", "at"}` or `null`;
  - `replaces`: `[{"id","ref","title"}]` (tickets whose outcome is `replaced` by this one);
  - `suggestion`: `{"outcome", "note", "replaced_by": {...}|null, "at"}` or `null`.
- `ConversationItem` gains `ticket_outcome` (the value or `null`);
  `GET /api/v1/conversations?outcome=<value>` filters.
- Project settings: `tickets.auto_close_days` (`number | null`) in GET and PATCH (null = off,
  1–365).

### CLI

- `rub ticket close REF [--outcome done|dropped|replaced] [--by REF] [--note TEXT]`.
- `rub ticket outcome REF OUTCOME [--by REF] [--note TEXT]` (closed/archived only).
- `rub ticket list [--outcome VALUE]`; `list` and `show` print the outcome.
- `rub project set --auto-close-days N` and `--auto-close-off`.
- Lead only: `rub ticket suggest-close done|dropped|replaced [--by REF] [--note TEXT]` → prints
  `suggested` or `refused <reason>` (protocol words, untranslated).
- `ticket_lead_template.md` gains a short "Closing" section telling the Lead to run it when the
  user's request is complete or abandoned, and that only the user closes.

### Board

- `CloseDialog`: the thread list as today, then "How did it end?" radios (Done, Dropped, Replaced
  by), a conversation picker when Replaced by (type a ref, resolved with the existing refs route,
  or pick from the project's recent conversations), an optional note (`dir="auto"`, 500), the
  "Suggested by the Lead" label when prefilled. Close disabled until an outcome is chosen.
- `OutcomeDialog` ("Change how it ended") in the ⋯ menu of a closed/archived conversation.
- Suggestion bar in the thread view under the heading: "The Lead suggests closing: Done", the note,
  its age, "Close as suggested", "Dismiss".
- `TicketLine`: "Closed · Done" etc.; "Replaced by TA-9" and "Replaces TA-7" as links.
- "All conversations": an outcome tag on rows with `ticket_outcome`, and an Outcome select
  (Any, Done, Dropped, Replaced, No activity, Not recorded).
- Project settings, Conversations section: "Close conversations with no activity" switch and days.

## Project Structure

### Documentation (this feature)

```text
specs/013-close-outcomes/
├── spec.md
├── plan.md
├── tasks.md
└── checklists/requirements.md
```

The data model and contracts live in this plan's Design section (small feature: no separate
research, data-model, contracts or quickstart files).

### Source Code (touched)

```text
src/rubban/store/db.py                 # migration 22
src/rubban/store/repo.py               # outcome, suggestion, candidates, filters
src/rubban/config/models.py            # TicketsCfg.auto_close_days
src/rubban/launch/conversation.py      # close_ticket outcome, auto_close
src/rubban/launch/ticket_lead_template.md
src/rubban/cli/ticket.py, cli/project.py
src/rubban/service/ticket_routes.py, live.py, app.py (conversations filter, settings), ingest.py, runner.py
board/src/api.ts
board/src/app/TicketActions.tsx, TicketLine.tsx, Thread.tsx, ConversationList.tsx, ProjectSettings.tsx
i18n/{en,ar}/board.json, i18n/{en,ar}/cli.json, i18n/ar/_review.json
tests/unit/test_tickets*.py / existing area files; board/tests (existing files)
```
