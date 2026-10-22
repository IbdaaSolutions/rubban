# Implementation Plan: The rub console on the board

**Branch**: `009-rub-console` | **Date**: 2026-10-22 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/009-rub-console/spec.md`

## Summary

A board terminal that runs only `rub` commands. A Rubban-owned prompt program (`rub console`)
splits each line with quoting rules, refuses anything shell-like, fills in the project, and runs
`rub <args>` as an argument list (`python -m rubban.cli`), recording each line without output. The
service runs one console per board sign-in in a tmux session on a **console-only tmux server whose
key tables are emptied** (no prefix, no menus, `default-shell` `/usr/bin/false`), viewed through
ttyd behind the board's sign-in, owner only, off unless `[console] enabled` and `[terminal]
enabled`. The board opens it from the footer, More, the command palette and the account menu, in
the 010 terminal sheet (key bar, text size, drawer/overlay), lifted into a shared component.

## Technical Context

**Language/Version**: Python 3.14 (service, CLI); TypeScript 5 / React 19 (board).

**Primary Dependencies**: Typer/Click (CLI tree for completion and project fill-in), FastAPI,
sqlite3, httpx and websockets (existing ttyd proxy), stdlib `readline` (editline on macOS,
MEASURED), `shlex`. No new dependency.

**Storage**: state database, schema v17 → v18: table `console_line` (data-model.md). Service config
gains `[console]` (`enabled`, `keep_days`).

**Testing**: pytest (unit: line rules, REPL with a recording `Popen`, completion, project fill-in,
record; contract: routes, owner-only, Origin, 4401 on revocation; integration: console tmux
server lockdown on a private server); vitest (sheet states); Playwright (entry points per layout,
non-owner, axe AA, Arabic).

**Target Platform**: macOS (Apple silicon), Chrome/Safari on desktop and phone.

**Project Type**: CLI + local web service + web board.

**Performance Goals**: console opens within 2 s (US1-1); sign-in end closes it within 5 s (SC-006).

**Constraints**: no shell anywhere on the console path (C1, C2, C6); owner only; nothing private in
the repo; every board string in every locale.

**Scale/Scope**: one owner, a handful of devices; one console per sign-in.

## Constitution Check

| Principle | Status |
|---|---|
| I Official CLI only | PASS — no Claude call; the console runs `rub`, which launches `claude` as it always does. |
| II Members not Rubban's | PASS — the console writes only the state DB, after the CLI's own location check (C17). Commands it runs keep their own opt-ins. R6 still covers launch code; no new file write under members. |
| III One member, one context | PASS — unchanged. |
| IV Permissions stand | PASS — no key into any session; the console's tmux server is separate from the sessions' (C2), its commands do not inherit `TMUX` (C14), and `attach`/`conv attach` are refused by resolved command (FR-007), so a console client cannot reach a session. The R5 key scanner sees no new `send-keys` (leave-scroll reuses `tmux.leave_copy_mode`). |
| V Truthful state | PASS — output is `rub`'s own; the record stores the observed exit status or NULL when none was observed; the sheet shows `ended` from the service's state, never a guess. |
| VI Real sessions only | PASS — the console is not a session view and keeps no output. |
| VII Documented interfaces | PASS — tmux/ttyd behaviour MEASURED (research C1, C2, C5). |
| VIII Private by default | PASS — off by default, needs `[terminal]` too, owner only via `authorize(Action.CONSOLE)`, sign-in + Origin + CSRF, ttyd only on an owner-only Unix socket. A web terminal is full access (VIII): the console narrows it to `rub`, and the remaining reach (start commands, editor) is the owner's choice (Clarifications Q1). |
| IX Generic tool | PASS — no workspace names. |
| X Public-safe | PASS — no paths or hosts in code or docs; the record lives in the state DB. R1/R4 run. |
| XI Multilingual | PASS — board strings in `i18n/*/board.json` for every locale; console messages in `cli` (D-17); the terminal stays LTR and untranslated; arguments pass as typed. |
| XII Every screen | PASS — 010 sheet, key bar and text size reused; entries reachable by touch in every layout; axe AA in e2e. |

Post-design re-check: unchanged (no violation, no justification needed).

## Project Structure

### Documentation (this feature)

```text
specs/009-rub-console/
├── spec.md  plan.md  research.md  data-model.md  quickstart.md
├── contracts/console-api.md  contracts/cli.md
├── checklists/requirements.md
└── tasks.md
```

### Source Code

```text
src/rubban/
├── cli/__main__.py            # new: `python -m rubban.cli` == `rub`
├── cli/__init__.py            # registers console_app
├── cli/console.py             # new: `rub console` (REPL) and `rub console log`
├── cli/consoleline.py         # new: pure line rules (split, refuse, built-ins, project fill-in)
├── config/models.py           # ConsoleCfg, Service.console
├── launch/tmux.py             # console_server(), create_console(), activity(); lockdown commands
├── service/console.py         # new: ConsoleManager (per sign-in), routes, ttyd via TerminalProxy
├── service/terminal.py        # ttyd start generalised to (key, base path, view argv)
├── service/authz.py           # Action.CONSOLE (owner only)
├── service/app.py             # /api/v1/me gains console; mounts console routes; SPA excludes console/
├── service/runner.py          # creates ConsoleManager; per-tick end_dead/idle; prune daily; cleanup at start/stop
├── store/db.py                # schema v18 console_line
└── store/repo.py              # record_console_line, console_lines, prune_console_lines

board/src/
├── api.ts                     # console(), openConsole(), endConsole(), consoleLeaveScroll(); Me.console
├── app/TerminalSheet.tsx      # new: the sheet body lifted from TerminalHost (head, frame, keys, gate)
├── app/TerminalHost.tsx       # uses TerminalSheet
├── app/ConsoleHost.tsx        # new: the console sheet (states: opening, running, ended, off, unavailable)
├── app/consoleStore.ts        # new: open/close store + history entry (Back closes)
├── app/AppFooter.tsx, More.tsx, CommandPalette.tsx, Header.tsx, App.tsx   # entry points, mount
└── theme/app.css              # footer button only if needed (tokens)

i18n/{en,ar}/board.json, cli.json   # console.* keys, cli help + console messages
tests/unit/test_console.py          # new: line rules (50 inputs), REPL audit, help parity, record
tests/contract/test_console_api.py  # new: routes, owner-only, CSRF, Origin, revocation, idle
tests/integration/test_tmux_driver.py   # console server lockdown (live private tmux)
tests/unit/test_config.py, test_retention.py, test_authz.py, tests/contract/test_api_auth.py,
tests/contract/test_ws_security.py   # extended
tests/fixtures/board_demo.py        # --console flag
scripts/dev.sh                      # passes --console through (comment)
board/tests/e2e/console.spec.ts     # new: entry points, non-owner, phone key bar, Arabic, axe
board/tests/unit/workbench.test.tsx # ConsoleHost state rendering
docs/decisions.md                   # D-28: the rub console
examples/rubban.example.toml        # [console] block
.claude/skills/akhiq/SKILL.md       # profile: 009 paths
```

**Structure Decision**: existing single repo layout (Python `src/rubban`, board `board/`), new
modules only where the console is a new concern (`cli/console*.py`, `service/console.py`, board
`ConsoleHost`, `TerminalSheet`).

## Design notes

1. **Line rules** (`consoleline.py`, pure): `parse(line, project, commands) -> Run | Builtin |
   Refused(reason, command)`. Raw-line scanner (research C6) first, then `shlex` split, then
   first-word checks (built-in, refused command, known rub command from the Click tree), then
   project fill-in (C7). `down` without `--keep-service` returns `Run(confirm="down")`.
2. **REPL** (`console.py`): readline with completion from the Click tree; `input()` loop; Ctrl-C
   clears; EOF exits; runs `Popen([sys.executable, "-m", "rubban.cli", *argv])` with a no-op
   SIGINT handler while waiting (C4); records each non-built-in line (C8); prompt from the
   current project. It works on any stdin (tests drive it through pipes).
3. **tmux** (`launch/tmux.py`): `console_server()` ContextVar like `partner_server` (one more state
   of the same switch: main | partner | console); `_base()` uses `-f console.tmux.conf` for the
   console server. `create_console(name, cwd, argv, env)` = `start-server ; source-file <conf> ;
   new-session -d -s name -n console -c cwd -x 200 -y 50 -e … <argv…> ;` session tags (C1, C2).
   `console_pane(name)` reads `#{pane_pid}` and `#{window_activity}`.
4. **Service** (`service/console.py`): `ConsoleManager(runtime, idle_minutes, terminal: TerminalProxy)`
   with `open(session, project, address)`, `get(session)`, `end(session)`, `tick(conn)` (dead
   programs, idle, ended sign-ins), `end_all()` (start and stop: kills every session on the console
   server). Routes per contracts/console-api.md. ttyd through `TerminalProxy.start_view(key,
   base, view_argv)` (generalised from `_start`), so idle, sockets and shutdown are shared.
5. **Board**: `TerminalSheet` is a pure lift of today's sheet; `TerminalHost` behaviour unchanged
   (its e2e stay green). `ConsoleHost` POSTs open with the project being viewed, then shows the
   sheet with `/console/`; polls GET every 3 s; `End console` (DELETE) in the sheet head.

## Complexity Tracking

None.
