# Quickstart: validating the rub console

## Prerequisites

- `uv sync`; ttyd and tmux installed (the board terminal's own requirements).
- Board built: `(cd board && npm install && npm run build)`.

## Automated

```bash
uv run pytest tests/unit/test_console.py tests/contract/test_console_api.py \
  tests/integration/test_tmux_driver.py tests/unit/test_retention.py
uv run pytest tests/contract/test_api_auth.py tests/contract/test_ws_security.py   # R8 incl. console
(cd board && npx vitest run && RUBBAN_PYTHON=<python> npx playwright test console)
```

What they prove:

- the fifty crafted inputs (SC-002) and the process audit — `test_console.py`;
- `--help` of every command is the same in the console and from `rub` (SC-001) — `test_console.py`;
- every console route refuses non-owners, signed-out callers and foreign origins (SC-003) — contract tests;
- the record holds exactly N entries, no output, no refused text (SC-005);
- a revoked sign-in ends its console within 5 s; a service start leaves no old console (SC-006);
- the console's tmux server has no prefix or root key but the wheel, an empty `copy-command` and
  `/usr/bin/false` as its default shell (research C2) — `test_tmux_driver.py`.

## By hand (demo board, Chrome)

```bash
scripts/dev.sh demo --terminal --console
```

1. Sign in as `owner`. The footer (wide) shows **rub console**; at 390 px it is in More.
2. Open it: a `rub (<project>)>` prompt within 2 s. Type `status`, then `help`, press Tab after `me`.
3. Type `ls` → refused. Type `conv list`, then `conv rename <id> "a; rm -rf ~"` → runs; `conv list`
   shows the literal title. `Esc x` and `Ctrl‑Z` do nothing.
4. Close the sheet, reopen: the same screen. `exit` → the sheet says the console ended, Open again.
5. Sign in as `brother` (not the owner): no entry; `/console/` and `/api/v1/console` answer 404.
6. Run `uv run rub console log` against the demo's state (the demo prints its env): the lines
   above, refused ones with a reason only.
7. At 390 × 844: the key bar shows; Tab and arrows work at the prompt.
8. Arabic (`/api/v1/me` locale ar): the sheet's controls are Arabic and right-to-left; the
   terminal stays left-to-right.
