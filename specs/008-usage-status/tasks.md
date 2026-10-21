---
description: "Task list for 008-usage-status"
---

# Tasks: Usage and status facts

**Input**: `specs/008-usage-status/`. Legend, test rules and the i18n rule are as in 006's
tasks.md: [P] parallel, [V] quick checks, [G] gate plus Chrome. Tests go in existing per-area
files. Research items U1–U8 are cited by number.

## Phase 1: Service

- [x] T101 Failing tests, `tests/contract/test_hookfwd.py` (statusfwd section):
  - the owner's stdout is byte for byte, with identical stdin, including stdin over 1 MiB
    (owner gets all of it; no telemetry);
  - the owner runs first, even when parsing or the socket send raises (U2 order);
  - no owner prints nothing;
  - a 10 s timeout kills the process group and prints the partial output;
  - the envelope holds only the U3 fields: a payload stuffed with paths, nested objects, NaN,
    unknown keys and path-like model strings forwards none of them;
  - it always exits 0;
  - the down-socket case.
- [x] T102 `src/rubban/statusfwd.py` (U2, U3), stdlib only, AF_UNIX only, and SIGTERM is forwarded to
  the owner's process group. A safety test in `tests/safety/test_no_forbidden_calls.py` scans
  `statusfwd.py` and `service/usage.py` for non-UNIX socket families, HTTP/URL modules and any
  `git` subprocess (FR-004, SC-003; shown to fail on a planted `AF_INET` and a planted `git`
  call). [V]
- [x] T103 `launch/settings.py`:
  - `owner_status_line(folder, config_dir, managed_path)` (U2 precedence, explicit null, managed,
    malformed, unsupported) returning an outcome;
  - `build(..., status_line=…)` adds `statusLine` with `shlex.join` argv and the copied
    `padding`/`refreshInterval` (validated);
  - `write(...)` takes the actual launch folder and config dir;
  - capability `statusline_usage` (2,1,306) in `versioncheck.py`.

  Tests:
  - `tests/contract/test_launch_settings.py`: the key set, no permission key, metacharacter
    commands round-trip through `shlex.split` and reach `sh -c` unchanged;
  - `tests/contract/test_launch_settings.py`: the precedence table, including null in
    local over a command in user. [V]
- [x] T104 Launch plumbing in `launch/conversation.py`:
  - pass the recorded launch folder (member, separate copy, or the lead's folder) and
    `CLAUDE_CONFIG_DIR` (or `~/.claude`) to `settings.write`;
  - record `launch_record.statusline`.

  Tests for a member, the lead, a resume after a settings change and a worktree launch. [V]
- [x] T105 Schema v14 (data-model) and repo:
  - `record_usage(conn, launch_id, session_id, usage, at, *, branch_first)` upserts the sample,
    the daily row (key session, day, model) and plan_usage, in one transaction;
  - `usage_for_session`, `plan_usage`;
  - `clear_usage(conn, conversation_id)`, called from `plans.clear_record`, also nulls
    `plan_usage.launch_id`;
  - an age-based prune in the retention sweep.

  Tests in `tests/unit/test_store.py` and `tests/unit/test_retention.py`: migration, upserts,
  clear through the real clear path, retention. [V]
- [x] T106 Ingest (`service/ingest.py`):
  - `kind: "statusline"` → v2 secret check → re-validate (U3) → bind the session id to a
    conversation via the existing binding → `record_usage`;
  - never an observation (lane unchanged, tested);
  - never spooled (a spooled line is dropped);
  - an unbound session id is kept with no conversation.

  Tests in `tests/unit/test_ingest.py`. [V]
- [x] T107 `Workspace.show_cost` (config, dump, GET project, PATCH settings), with tests in
  `tests/contract/test_projects_api.py` (owner only, strict bool). [V]
- [x] T108 `service/usage.py`:
  - card fields `usage`, `usage_missing`, `rate_limit_resets_at`, `effort` (U6);
  - the live `plan_usage` message;
  - `GET /api/v1/usage/plan`;
  - the `rub status --show-config` status-line line.

  Tests:
  - every missing reason;
  - reset time only from a full window in the future;
  - Rate-limited clears on new activity (existing derive, test added);
  - a stale plan (>6 h) is null;
  - the `usage.stale` rule (U8a);
  - fractional plan percentages are rounded. [V]
- [x] T109 `GET /api/v1/usage` (U5 maths). Tests in `tests/contract/test_projects_api.py`:
  - deltas across a resume (the same session id over two launches) and `/clear` (a new id);
  - a counter reset;
  - a branch baseline;
  - a model switch;
  - a range filter with an earlier baseline;
  - midnight;
  - cost hidden per project;
  - `without_usage`;
  - turns from Stop observations;
  - `change_pct` null on a zero week. [V]
- [x] T110 Demo seed (quickstart): samples over 14 days for harbour, plan_usage, show_cost on
  harbour, and `billing` Rate-limited with a full 5-hour window. [V]
- [x] G101 [G] Gate.

## Phase 2: Board

- [x] T111 [P] `api.ts` types and calls (`usage`, `planUsage`, project `show_cost`, the
  `plan_usage` live message).
- [x] T112 [P] `components/ContextMeter.tsx`:
  - status bar facts (effort, context with meter, lines with their label, cost with "Claude
    Code's estimate" when shown);
  - "—" plus the reason for each missing state and for null fields;
  - stale values dimmed with "as of {{age}}";
  - numbers and units as `Ltr` islands;
  - the AgentTile meter or "Context —";
  - "resets {{time}}" wherever Rate-limited shows.

  Keys `usage.*` in every locale. Vitest for formatting and reasons. [V]
- [x] T113 [P] AppFooter plan windows (wide) and the More screen (phone), hidden client-side
  after 6 h, with a past reset shown as "—". [V]
- [x] T114 The Usage page (`router.ts`, `App.tsx`, `IconNav`, `More`):
  - filters, cards, SVG bars with tables, the conversation list;
  - the footnote on sources and sample-attributed days. [V]
- [x] T115 ProjectSettings "Show cost" switch. [V]
- [x] G102 [G] Gate + Chrome quickstart U1–U6.

## Phase 3: Polish

- [x] T116 Host test in `tests/host/test_settings_coexistence.py`. With a project status line
  that prints a marker, a real session shows the marker and the service records a sample. Also
  measure the wrapper's added latency (p95 over 20 runs, U7) and record it in research.
- [x] T117 [P] Playwright: the usage page at 390 and 1440, the status bar facts, axe AA in
  light/dark and en/ar.
- [x] T118 [P] i18n-specialist review of the ar entries and `_review.json`. Docs: README
  "Usage" (including that the owner's own status-line command is the owner's, outside
  Rubban's network guarantee), research index U1.
- [x] G103 [G] Final gate.
