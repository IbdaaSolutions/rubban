# Implementation Plan: Usage and status facts for each session

**Branch**: `006-session-actions` (shared with 006–008) | **Date**: 2026-10-21 | **Spec**: [spec.md](./spec.md)

## Summary

Claude Code's status-line input carries context, tokens, its own cost estimate, lines changed,
model, effort and the plan windows (research U1, MEASURED). 008 adds a Rubban status-line
wrapper to each launch's settings:

- it forwards an allow-listed reading through the existing secret-verified ingest socket;
- it then runs the owner's own status line unchanged (U2).

The service keeps the newest sample per Claude session, daily rows and the account-wide plan windows
(U4). The board shows them:

- in the status bar, the tiles and the footer;
- as Rate-limited's reset time;
- on a Usage page.

No transcript is read, no git command runs, and no price table is shipped (clarify).

## Technical Context

**Language/Version**: Python ≥ 3.14; TypeScript 6.0.3 / React 19.3.1 (unchanged).
**Primary Dependencies**: unchanged, and no chart library: charts are inline SVG.
**Storage**: schema v13 → v14 (`usage_sample`, `usage_daily`, `plan_usage`); config
`Workspace.show_cost`.
**Testing**:

- pytest: unit, for the allow-list, the samples and daily maths (`tests/unit/test_store.py`,
  `test_ingest.py`);
- contract: statusfwd forwards and prints the owner's output byte for byte
  (`tests/contract/test_hookfwd.py`); launch settings (`test_launch_settings.py`); the usage
  routes (`test_projects_api.py`);
- safety: no path or transcript field is ever stored; no network module in statusfwd;
- host: coexistence with a real `claude` (`tests/host/test_settings_coexistence.py`);
- vitest: formatting and the meter;
- Playwright: `zz-actions.spec.ts` and `i18n.spec.ts` (the usage page, axe AA in en and ar).

**Performance Goals**: the owner's output comes first. The wrapper's added latency is p95 ≤
150 ms (research U7). **Constraints**: a status-line update never changes a lane; samples carry source and age.
**Scale/Scope**: 1 new helper module, 1 new service module (`usage.py`), 3 tables, about 4
board components plus 1 page, about 60 keys per locale.

## Constitution Check

| Principle | Status | How |
|-----------|--------|-----|
| I | PASS | No API call and no credentials. Claude Code's own status-line input only. Cost is Claude Code's figure |
| II | PASS | The owner's settings are read, never written. The status line goes in Rubban's own launch settings file |
| III | PASS | The owner command is resolved per member from that member's own settings |
| IV | PASS | No permission key in settings (the existing test stays). Nothing typed |
| V | PASS | Every fact has source `statusline` and an age; unknown shows "—" with the reason. Samples never move a lane. Reset time only from a full window |
| VI | PASS | No transcript, path or text kept. Samples follow the conversation's clear and retention |
| VII | PASS | The documented status-line interface, measured on 2.1.306, capability `statusline_usage`. Older versions show "—" |
| VIII | PASS | No new listener. The usage routes are signed in. No third-party fetch |
| IX | PASS | No workspace specifics |
| X | PASS | Probe output redacted. No real numbers committed |
| XI | PASS | Numbers and dates use the locale formats. Units are LTR islands. All strings in every locale |
| XII | PASS | The meter has text. Charts have tables. The phone list replaces the table |

No amendment needed.

## Project Structure (changes)

```text
src/rubban/statusfwd.py          # NEW wrapper (stdlib only)
src/rubban/launch/settings.py    # statusLine + owner command resolution
src/rubban/launch/conversation.py
src/rubban/versioncheck.py       # statusline_usage (2,1,306)
src/rubban/service/ingest.py     # StatusLine event → usage.record
src/rubban/service/usage.py      # NEW: record, card fields, plan, dashboard query
src/rubban/store/db.py repo.py   # v14
src/rubban/config/models.py      # show_cost
src/rubban/service/live.py app.py
src/rubban/cli/session.py        # --show-config line
board/src/app/StatusBar.tsx AppFooter.tsx IconNav.tsx More.tsx router.ts App.tsx ProjectSettings.tsx
board/src/app/Usage.tsx           # NEW page
board/src/components/ContextMeter.tsx  # NEW
board/src/components/AgentTile.tsx
i18n/{en,ar}/board.json
tests/fixtures/board_demo.py
```
