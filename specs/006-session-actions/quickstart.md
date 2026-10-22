# Quickstart: validating 006

## Run

```bash
scripts/dev.sh demo --composer --terminal --answer   # http://127.0.0.1:8432 · owner / demo-password-123
```

The demo (invented projects "harbour" and "atlas") gains, for 006:

- two saved prompts for the project and one for the member `studio`;
- a sent message with one image attachment in `studio`'s thread;
- a locked conversation on member `infra`;
- the existing `rate_limit` member `app`.

## Automated

```bash
uv run pytest tests/contract/test_composer.py tests/contract/test_conversation_actions.py tests/unit/test_store.py tests/safety
(cd board && npx vitest run && npx playwright test tests/e2e/zz-actions.spec.ts)
uv run python scripts/check_i18n_parity.py
```

## Scenarios (checked in Chrome at the phase boundaries)

| # | Width | Steps | Expected |
|---|-------|-------|----------|
| A1 | 390 | Open `studio`'s thread | Chips: studio's prompt, then the project's, then "+ New". Tap one: the box fills, nothing is sent. Send: it is delivered (SC-001, two taps) |
| A2 | 1440 | "+ New" → label "Lint", text "/permissions", scope project | Refused: "Only /compact can be saved as a command" |
| A3 | 390 | Attach a PNG, then Send | A chip with a thumbnail and size while it uploads; Send waits. The record shows the message with its thumbnail. The service's spool holds the path line (SC-002) |
| A4 | 1440 | Attach a `.txt` renamed to `.png` | Refused: "This file isn't an image" |
| A5 | 1440 | `app` (Rate-limited) | Retry on the row, tile and thread notice, with the note. Press it: "Sent". The draft is kept |
| A6 | 1440 | `studio` Ready to review → status bar Compact | Confirm, then "Compact sent". While Working it is disabled with the reason |
| A7 | 1440 | Restart `studio` | Confirm, then the conversation stops and resumes. A new card, the same thread |
| A8 | 1440 | Lock `studio` from the toolbar | Lock marks on the row, tile, tab and header. The message box, chips, Attach, Retry, Compact and Interrupt are disabled with "Locked from the board by owner at HH:MM". Terminal still opens. Unlock restores them |
| A9 | 390 ar | Repeat A1, A3 and A8 in Arabic | Mirrored layout. Paths and sizes are LTR islands. axe AA passes |

## Recorded results (2026-10-21)

- SC-002: a 5 MB PNG uploaded and then delivered with a message on the demo over loopback in
  0.46 s (upload 11 ms, deliver 448 ms). The budget is 10 s on a home network.
- A1–A8 were checked in Chrome at 1440. A9 (390, Arabic) is covered by the Playwright `phone-390`
  i18n case with axe. The Chrome window here cannot be narrowed below its minimum width.
- Bugs found in Chrome and fixed:
  - the prompt editor's form was nested in the composer's form and submitted natively; it is now
    portalled;
  - the demo agent treated a newline inside a paste as Enter and echoed paste marks; it now uses
    bracketed paste and has ECHOCTL off, as Claude Code does.
