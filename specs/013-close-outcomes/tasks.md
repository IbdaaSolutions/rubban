# Tasks: Say how a conversation ended

**Input**: [plan.md](plan.md), [spec.md](spec.md)
**Lean**: few, rich tasks; tests written with the code (one or two per behaviour that matters), in
existing per-area test files; run once at the end. One final verification and one review.

## Phase 1: Service and CLI (US1, US2, US3)

- [x] T001 [US1] Migration 22 and store rules in `src/rubban/store/db.py`, `src/rubban/store/repo.py`:
  outcome and suggestion columns, `ticket_event` rebuild (kinds, `rubban` source, detail keys),
  data step for existing closed/archived tickets, `set_outcome`, state-change rules (closed →
  `not_recorded` when unset, open → cleared), `suggest_close`, `dismiss_suggestion`,
  `auto_close_candidates`, outcome filters on `list_tickets` / `list_conversations`, notes cleared
  with a ticket's records. Tests: migration keeps existing closed tickets as `not_recorded`;
  close → reopen → close cycle; replaced-by validation; candidates skip live/pending/suggested.
- [x] T002 [US1][US3] `TicketsCfg.auto_close_days` (None or 1–365) in `src/rubban/config/models.py`;
  `close_ticket` outcome (validated before any stop) and `auto_close` in
  `src/rubban/launch/conversation.py`; runner pass every 15 min and at start in
  `src/rubban/service/runner.py`. Test: auto-close closes an idle ticket as `inactive` with its
  days and leaves one with a live thread open.
- [x] T003 [US1][US2] CLI in `src/rubban/cli/ticket.py`, `src/rubban/cli/project.py`: close
  options, `outcome`, `list --outcome`, outcome in `list` / `show`, `suggest-close` (Lead only,
  `_caller`), project `--auto-close-days` / `--auto-close-off`; "Closing" section in
  `src/rubban/launch/ticket_lead_template.md`; en CLI strings. Test: `suggest-close` from a
  non-lead is refused; from the Lead it records the suggestion.
- [x] T004 [US1][US2][US3] Service in `src/rubban/service/ticket_routes.py`, `live.py`, `app.py`,
  `ingest.py`: close body, `PUT …/outcome`, `DELETE …/suggestion`, `outcome` / `replaces` /
  `suggestion` in `TicketItem`, `ticket_outcome` and `?outcome=` on conversations, settings
  `tickets.auto_close_days`, ingest dismisses a suggestion when the user writes. Contract test:
  close with `replaced` links both tickets; bad outcome refused; user prompt dismisses.

## Phase 2: Board (US1, US2, US3)

- [x] T005 [US1][US2] `board/src/api.ts` types and calls; `TicketActions.tsx` Close dialog with
  outcome, picker, note and suggested prefill, `OutcomeDialog` and menu entry; suggestion bar in
  `Thread.tsx`; outcome and links in `TicketLine.tsx`; outcome tag and filter in
  `ConversationList.tsx`; auto-close setting in `ProjectSettings.tsx`; CSS in existing theme
  files; en board strings. Tests in existing files: unit for the Close dialog (Close disabled
  until chosen, suggested prefill); e2e main path (close as Done shows "Closed · Done") at all
  sizes.

## Phase 3: Locales and verification

- [x] T006 Arabic for every new board and CLI key, composed in Arabic, listed in
  `i18n/ar/_review.json`; parity check.
- [x] T007 Final verification: ruff, pyright, pytest, tsc, eslint, build, vitest, e2e, i18n parity,
  private data, gitleaks; one review of the whole branch; fix findings.

## Dependencies

T001 → T002 → T003/T004 (parallel) ; T005 needs only the plan's API contract (parallel with
Phase 1, joined before T007) ; T006 after T003–T005 ; T007 last.
