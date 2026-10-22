# Data model: Usage and status (008)

Schema v13 → **v14**. Everything lives in the owner-only state database. Field rules are in
research U3.

## usage_sample (newest per Claude session)

| Column | Type | Rule |
|--------|------|------|
| session_id | TEXT PK | Claude Code session id (UUID form) |
| launch_id | TEXT NOT NULL | FK launch_record(id) ON DELETE CASCADE; the latest launch that reported it |
| conversation_id | TEXT NULL | FK conversation(id) ON DELETE CASCADE, from the binding |
| at | TEXT NOT NULL | received (UTC ISO) |
| model, effort, version | TEXT NULL | |
| cost_usd | REAL NULL | |
| lines_added, lines_removed, duration_ms | INTEGER NULL | cumulative for the session |
| context_size, context_tokens, context_pct | INTEGER NULL | current, not cumulative |
| cur_input, cur_output, cur_cache_write, cur_cache_read | INTEGER NULL | the latest call |
| five_pct, five_resets_at, week_pct, week_resets_at | INTEGER NULL | the session's view of the plan windows; resets in epoch seconds (converted to ISO only in API output) |
| baseline | INTEGER NOT NULL DEFAULT 0 | 1 if its first daily row is a baseline (branch launch) |

## usage_daily

Primary key `(session_id, day, model)`. Columns:

- `day` (`YYYY-MM-DD` local) and `utc_offset_min`;
- `model` (`''` when unknown);
- `conversation_id`, `launch_id`, `workspace` and `member`;
- `at` (the last update that day);
- `cost_usd`, `lines_added`, `lines_removed` and `duration_ms`: the **amounts** added that day
  for that model (research U9); null when nothing was reported.

Index `(day)` and `(workspace, day)`. Deleted by the conversation's clear and by the age-based
retention sweep.

## plan_usage

Single row `id = 1`: `at`, `launch_id` (NULL after its conversation is cleared), `five_pct`,
`five_resets_at`, `week_pct` and `week_resets_at` (epoch seconds or NULL; ISO in API output).

## launch_record.statusline (new column)

TEXT NULL, CHECK in (`installed`, `too_old`, `owner_off`, `owner_unsupported`, `managed`). It is
set at launch. NULL means the launch predates v14 (`started_before`).

## Config

`Workspace.show_cost: bool = False`, dropped from the dump when false.

## Card fields (additive)

- `usage`: `{at, age_seconds, stale, source: "statusline", model, effort, context_pct,
  context_tokens, context_size, lines_added, lines_removed, cost_usd}` | null. `cost_usd` is
  null unless the project shows cost. It is the newest sample of the card's current session id.
- `usage_missing`: null when `usage` is set; otherwise `too_old`, `started_before`,
  `owner_off`, `owner_unsupported`, `managed` or `not_reported`.
- `rate_limit_resets_at`: ISO | null (research U6).
- `effort`: `usage.effort` or null.
- `cost_shown`: bool, whether the project shows cost (so a null `cost_usd` with `cost_shown`
  reads "—, not reported" rather than being hidden).

## Live feed

A message `{"type": "plan_usage", "plan": {five: {pct, resets_at} | null, week: {pct,
resets_at} | null, at, age_seconds} | null}`. It is sent on change and on connect. The board ages it client-side.
