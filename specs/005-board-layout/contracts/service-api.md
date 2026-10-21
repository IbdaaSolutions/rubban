# Service API changes (005)

This is a delta to `specs/002-spaces-and-history/contracts/service-api.md`. Every endpoint keeps
002's auth (session cookie; CSRF on state changes). Every field below is **additive**, so an older
board ignores it.

## New: `GET /api/v1/about`

Any signed-in user may call it. The response is 200:

```json
{ "rubban": "0.1.0.dev0",
  "claude": { "version": "2.1.304", "minimum": "2.1.303", "meets": true } }
```

`version` is null when Claude Code's version could not be read, and `meets` is then null too.
The response never includes paths, hostnames or credentials. Without a session cookie the call
gets 401.

## Card (`GET /api/v1/cards`, live `cards`)

Adds `model` (string|null), `turn_started_at` (ISO|null), `session` (string) and `path`
(string|null). See data-model.md.

## Workspace (live `workspace`)

- `members[]` adds `stopped` (`{source, at}`|null).
- `lead` adds `stopped` and `path`.

## Threads (live `threads.meta`)

- Each meta adds `started_at` (ISO|null).

## Project summary (live `summary`)

- `needs_you_items[]` adds `source`, `observed_at`, `age_seconds`, `tool` and `turn_from`.
  The items are sorted as data-model.md says.
- A new `sessions[]` field: data-model.md.
- **Never** includes `permission`, a command, a digest or any tool input (Principle VI). A test
  asserts this.

## Unchanged and relied on

- `GET /api/v1/cards?project=X` returns full cards for the queue's detail pane.
- `POST /api/v1/cards/{id}/permission`, `/interrupt` and `/remote-control`, and
  `/term/{id}/ws`, are keyed by card id and work for any project.
