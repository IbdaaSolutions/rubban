# Service API changes (008)

Every route needs the session cookie; writes also need CSRF.

## Launch settings

The launch `--settings` file gains `statusLine` when the CLI meets `statusline_usage`
(research U2). Nothing else changes. It has no permission key.

## Ingest (Unix socket, existing)

A new envelope kind, `statusline` (research U3): `{v: 2, kind, launch, token, received_at,
session_id, usage}`. The secret and launch are checked as for hooks, and `usage` is validated
again. It is never an observation, and it is never spooled.

## Card

`usage`, `usage_missing`, `rate_limit_resets_at` and `effort` (data-model.md).

## `GET /api/v1/usage/plan`

200: `{five: {pct, resets_at, source} | null, week: {pct, resets_at, source} | null, at,
age_seconds}`, where each window's `source` is `"statusline"` (the only source; Principle I), or
`null` when there is no sample newer than 6 h.

## `GET /api/v1/usage`

Query: `range` = `7d` | `30d` | `all` (default `30d`), plus optional `space`, `project`,
`member`, `model` and `q` (a conversation title search). 200:

```json
{ "range": "30d", "from": "YYYY-MM-DD", "to": "YYYY-MM-DD", "cost_shown": true,
  "source": "statusline", "turns_source": "rubban",
  "headline": { "cost": 14.86, "last7": 3.10, "prev7": 2.40, "change_pct": 29,
                "lines": 5120, "lines_last7": 900, "lines_prev7": 700, "lines_change_pct": 29,
                "cache_ratio": 0.62 },
  "days": [ {"day": "…", "cost": 1.2, "lines_added": 10, "lines_removed": 2, "active_ms": 600000} ],
  "models": [ {"model": "…", "cost": 1.0, "active_ms": 0, "conversations": 3} ],
  "projects": [ {"project": "…", "cost": 0, "lines_added": 0, "conversations": 2} ],
  "members": [ {"project": "…", "member": "…", "cost": 0, "lines_added": 0, "conversations": 1} ],
  "conversations": [ {"id": "…", "title": "…", "project": "…", "member": "…", "model": "…",
                      "cost": 0, "lines_added": 0, "lines_removed": 0, "context_tokens": 0,
                      "turns": 4, "last_day": "…"} ],
  "without_usage": 12 }
```

`change_pct` and `cache_ratio` are null when their denominator is 0. `turns` is counted from
Rubban's own Stop observations ("turns Rubban saw"). Days are sample-attributed (research U5).

`cost` fields are null for projects that don't show cost, and null where Claude Code reported no
cost. Authorisation is BOARD_READ with the project as target; today every signed-in user may read
every project (D-11), and per-project roles will cover this route and `/usage/plan` later.
When only some projects in scope show cost, totals cover those projects and the board says so. `cost_shown` is true when any project
in scope shows cost.

## Project settings

`GET /api/v1/projects/{p}` adds `show_cost`. `PATCH …/settings` accepts `show_cost` (a strict
boolean).
