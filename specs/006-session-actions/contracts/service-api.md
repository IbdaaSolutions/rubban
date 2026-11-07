# Service API changes (006)

A delta to 002 and 005's service API. Every endpoint keeps the session cookie, and every state
change needs CSRF (`x-rubban-csrf`). Errors are `{"error": <code>, ...params}`. A refusal from a
session's state is 409, with the code the board's catalogue translates.

## Saved prompts

| Method | Path | Body | Success |
|--------|------|------|---------|
| GET | `/api/v1/projects/{p}/prompts` | — | 200 `{prompts: [Prompt]}` |
| POST | `/api/v1/projects/{p}/prompts` | `{scope, member?, label, text}` | 201 `Prompt` |
| PATCH | `/api/v1/projects/{p}/prompts/{id}` | any of `{label, text}` | 200 `Prompt` |
| DELETE | `/api/v1/projects/{p}/prompts/{id}` | — | 204 |

`Prompt` = `{id, scope, member, label, text, created_by, created_at, updated_at}`, where
`created_by` is a display name.

Errors (400): `bad_request`, `bad_scope`, `unknown_member`, `label_empty`, `label_too_long`,
`empty_text`, `text_too_long`, `control_characters`, `slash_not_allowed`. Also 409
`prompt_limit` and 404 `not_found`. The scope is fixed at creation.

## Attachments

| Method | Path | Body | Success |
|--------|------|------|---------|
| POST | `/api/v1/cards/{id}/attachments?name=<display name>` | raw image bytes | 201 `{id, name, size, media_type}` |
| POST | `/api/v1/conversations/{id}/attachments?name=…` | raw image bytes | 201 (same) |
| DELETE | `/api/v1/attachments/{id}` | — | 204, only for an unsent upload by the same user |
| GET | `/api/v1/attachments/{id}` | — | 200, the image |

Errors:

- 413 `attachment_too_large` (`max` = 10485760);
- 415 `not_an_image`;
- 409 `no_conversation`, `locked`, `upload_quota`, `composer_disabled`, `not_running`, and
  `too_old` (the installed Claude Code is older than the version measured to read an image named
  by path, 2.1.306; refused before a byte is read);
- 404 `not_found`.

GET headers: `Content-Type` is the stored media type, plus `X-Content-Type-Options: nosniff`,
`Content-Disposition: inline`, `Cache-Control: private, no-store` and
`Content-Security-Policy: default-src 'none'; img-src 'self'; sandbox`.

## Compose (changed)

The bodies of `POST /api/v1/cards/{id}/compose`, `POST /api/v1/conversations/{id}/compose` and
`POST /api/v1/room` gain an optional `attachments: [id]` (0–5). `text` may be empty when at
least one attachment is given. Errors:

- 400 `too_many_attachments` (`max` = 5) and `bad_attachment` (unknown, sent already, another
  conversation, or another user's upload);
- 400 `text_too_long` when text plus path lines exceed `MAX_CHARS`;
- 409 `locked`.

The delivered text is `text` + (`"\n"` if text) + one absolute path per line.

A text that is exactly `/compact` with no attachments is sent through Compact (same guards and
result codes; success is 202 `{outcome: "sent"}`). `/compact` with anything else gives 400
`slash_not_allowed`. Through the room the same send also answers 409 `too_old` (see Compact).

## Retry

`POST /api/v1/cards/{id}/retry` and `POST /api/v1/conversations/{id}/retry`, with no body.

- 202 `{outcome: "delivered"}`.
- 409 `not_rate_limited`, `locked`, or any composer code (`waiting_on_me`, `working`,
  `offline`, `unknown`, `composer_disabled`, `not_submitted_*`, `tmux_failed`).

## Compact

`POST /api/v1/cards/{id}/compact` and `POST /api/v1/conversations/{id}/compact`, with no body.

- 202 `{outcome: "sent"}`.
- 409 `locked`, `composer_disabled`, `too_old` (the installed Claude Code is older than the
  version measured to run a pasted `/compact`, 2.1.306), `waiting_on_me`, `working`, `offline`,
  `unknown`, `dialog_showing`, `not_submitted_draft`, `not_submitted_dialog`,
  `not_submitted_state_changed`, `tmux_failed`.

## Restart

`POST /api/v1/conversations/{id}/restart` and `POST /api/v1/cards/{id}/restart`. The body is
`{confirm_unknown?: bool}`.

- 202 `{outcome: "restarted", card: <new launch id>}`.
- 409 `waiting_on_me`, `not_running`, `not_resumable` (`reason`), `launch_busy`, and any
  resume preflight code (`board_start_disabled`, `unknown_member`, `missing_path`,
  `worktrees_not_enabled`, `unsupported`, `archived`, `ticket_closed`); nothing is stopped
  for any of these.
- 409 `restart_failed` (`code`): stopped, but the relaunch failed; the conversation is
  resumable.
- 400 `bad_request`.

It never passes a permission flag. The resumed launch keeps the conversation's start mode and the
stopped launch's Remote Control choice.

## Session lock

`POST /api/v1/conversations/{id}/lock` and `POST /api/v1/conversations/{id}/unlock`, with no
body. The card routes `POST /api/v1/cards/{id}/lock` and `/unlock` resolve to the card's
conversation.

- 200 `{session_lock: {by, at} | null}`.
- 409 `already_locked`, `not_locked`, `no_conversation`, `launch_busy` (what the lock holds
  never settles, as for Restart; nothing changes), `not_running` (the card works in no
  conversation only).
- 404 `not_found`.

Every route below answers 409 `locked` while the conversation is locked, before it touches the
session:

- compose (card, conversation, room), attachments upload;
- interrupt (card, conversation);
- remote-control and remote-control/off (card, conversation);
- permission;
- retry and compact.

Stop, restart, resume and the terminal are not affected.

## Timeline

`GET /api/v1/conversations/{id}/timeline` gains `locked` and `unlocked` events
(`{kind, at, user}`).

## Card, conversation and message fields

See data-model.md: `session_lock`, `retry_block_reason`, `compact_block_reason`,
`restart_block_reason`, `attachments` and `kind`.
