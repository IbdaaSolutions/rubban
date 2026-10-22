---
description: "Task list for 009-rub-console"
---

# Tasks: The rub console on the board

**Input**: `specs/009-rub-console/`: spec.md, plan.md, research.md, data-model.md, contracts/, quickstart.md.

**Tests**: required (Constitution workflow: VIII, X, XI behaviour needs automated tests).
- New tests go in the files plan.md names; only `tests/unit/test_console.py`,
  `tests/contract/test_console_api.py` and `board/tests/e2e/console.spec.ts` are new.
- Every new check must first fail on known-bad input.
- Every new string goes in every locale in the same task, Arabic composed by the i18n specialist.

**Chrome validation**: at every [G] from Phase 4 on, run
`scripts/dev.sh demo --terminal --console` and check the console at 2000 wide, 1024 and 390 × 844.

Legend:
- **[P]** can run in parallel with the other [P] tasks of its phase (different files).
- **[V]** run the quick checks for the changed domains after it (akhiq profile, quick tier).
- **[G]** phase gate: `/akhiq.gate`, then `/akhiq.review` (at most twice per boundary).
- **[USn]** the user story the task serves.

## Phase 1: Setup

- [X] T001 [V] `src/rubban/cli/__main__.py`: `python -m rubban.cli` runs `app(prog_name="rub")` (research C3). Test in `tests/unit/test_console.py`: `python -m rubban.cli --help` equals `rub --help` output via `typer.testing.CliRunner` with `prog_name="rub"`.
- [X] T002 [P] [V] `src/rubban/config/models.py`: `ConsoleCfg(_Strict)` with `enabled: bool = False` and `keep_days: int = Field(default=90, ge=1, le=3650)`; `Service.console: ConsoleCfg = ConsoleCfg()`. Tests in `tests/unit/test_config.py`: default off/90, `keep_days = 0` and `3651` rejected, unknown key rejected. `examples/rubban.example.toml` gains a commented `[console]` block.
- [X] T003 [P] [V] `src/rubban/store/db.py`: schema v18 `console_line` exactly as data-model.md (`outcome IN ('ran','refused')`, `CHECK ((outcome = 'ran') = (argv IS NOT NULL))`, `CHECK ((outcome = 'refused') = (reason IS NOT NULL))`, index on `at`); `SCHEMA_VERSION = 18`. `src/rubban/store/repo.py`: `record_console_line(conn, *, user_id, address, workspace, target, outcome, argv=None, exit_code=None, reason=None, command=None) -> str`, `console_lines(conn, limit)` newest first, `prune_console_lines(conn, keep_days) -> int`, `finish_console_line(conn, id, exit_code)` (a run line is written before its command starts and finished after, data-model.md). Tests in `tests/unit/test_store.py` (migration from v17 keeps rows; CHECKs refuse a refused row with argv) and `tests/unit/test_retention.py` (prune by age).
- [X] T004 [G] Phase 1 gate.

## Phase 2: Foundational (console tmux server, ttyd generalised, authorisation)

- [X] T005 [V] `src/rubban/launch/tmux.py`: the server switch generalised (`main | partner | console`); `console_server()`; `console_socket()` = `<RUBBAN_TMUX_SOCKET>-console` else `rubban-console`; on the console server `_base()` always uses `-f src/rubban/launch/console.tmux.conf` (never the user's), and `create_console(name, cwd, argv, env)` runs `start-server ; source-file <conf> ; new-session -d -s <name> -n console -c <cwd> -x 200 -y 50 -e … <argv as separate args>` plus the session tags (two or more words only: tmux runs one word through the default shell, MEASURED). The conf empties every key table, then binds only scrolling back and leaving it; `prefix None`, `copy-command ""`, `default-shell /usr/bin/false`, `status off`, `mouse on`. `console_sessions()`, `console_pane(name) -> (pid, window_activity)`, `kill_console(name)`. No `send-keys` in Python (R5). Tests in `tests/integration/test_tmux_driver.py` on a private server: no shell above the program, exactly the scroll/leave keys (a planted `bind -T root F1 new-window` fails the check), `copy-command` empty, `default-shell` `/usr/bin/false`, main server untouched, one-word argv refused.
- [X] T006 [P] [V] `src/rubban/service/terminal.py`: split `_start(launch)` into `start_view(key, base, view_argv)` (shared start lock, `procs`, idle, `stop_all`) used by the existing routes unchanged; `-b` takes `base`. Existing terminal tests stay green (`tests/integration/test_terminal_ttyd.py`, `tests/contract/test_ws_security.py`).
- [X] T007 [P] [V] `src/rubban/service/authz.py`: `Action.CONSOLE = "console"` in `OWNER_ONLY`. Test in `tests/unit/test_authz.py`.
- [X] T008 [P] [V] `src/rubban/cli/consoleline.py` (pure): the raw-line scanner and split of research C6 and the decision of plan.md design note 1: `parse(line, project, tree) -> Run(argv, confirm) | Builtin(name, arg) | Empty | Refused(reason, command)`; reasons `not_rub`, `operator`, `substitution`, `glob`, `assignment`, `control`, `quotes`, `too_long` (> 4096 chars), `nested_console`, `attach` (resolved command path `attach` or `conv attach`), `serve`, `help_args` (help with anything but command names); project fill-in of research C7 (only commands whose Click params include `--workspace`, never when `-w`/`--workspace`/`--workspace=`/`-wX` is present, inserted after the command path); `down` without `--keep-service` → `confirm="down"`; `command` set only when the first word is a rub command name. Tests in `tests/unit/test_console.py`: the fifty crafted inputs of SC-002 (shell syntax, escapes, control characters, long lines, unbalanced quotes, `;rm` inside quotes, Arabic arguments) each refused with the right reason or split to literal argv; fill-in cases; `conv attach x` refused; `help conv rename x --` refused `help_args`; the effective target project is returned for the record.
- [X] T009 [G] Phase 2 gate.

## Phase 3: User Story 2 - Only rub, never a shell (Priority: P1)

**Goal**: the `rub console` prompt program, usable in any terminal on the host.
**Independent test**: `rub console` in a host terminal runs `status`, refuses `ls`, Ctrl-C interrupts, Ctrl-D exits; the process audit sees only `python -m rubban.cli`.

- [X] T010 [US2] `src/rubban/cli/console.py`: `console_app` (Typer, `invoke_without_command=True`); the callback runs the REPL with `--project` and hidden `--user-id`, `--address` (default none, `local`). REPL: prompt `rub> ` / `rub (<project>)> `; `input()` loop; KeyboardInterrupt at the prompt clears the line; EOFError and `exit` end with 0; built-ins `help [cmd…]` (command names only; prints the resolved command's help through Click, runs nothing), `use [p]` (prints, or sets after checking `cfg.list_workspaces`; unknown → refused message, unchanged), `clear`; `down` confirmation (`y` only); runs `subprocess.Popen([sys.executable, "-m", "rubban.cli", *argv], env=<environ without TMUX, TMUX_PANE>)` (list, no shell) with a no-op SIGINT handler while waiting (research C4, C14); disables `VSUSP`/`VDSUSP` and ignores SIGTSTP (C13); resolves locations with `ready_all(locs, skip_unreadable=True)` before opening the database (C17); records each non-built-in line through `repo.record_console_line` before running it and `repo.finish_console_line` after (refused: reason and rub command word only). Register in `src/rubban/cli/__init__.py`. Messages in `i18n/*/cli.json` (`cli:console.*`, `cli:help.console*`), every locale.
- [X] T011 [US2] `src/rubban/cli/console.py`: readline completion from `typer.main.get_command(app)` (commands, sub-commands, then options of the resolved command); editline vs GNU binding by `readline.backend` (research C5); the editor lockdown of research C13 (`bind -e`, `^[x`, `^[X`, `^Z` unassigned on editline; `\ex`, `\C-x\C-e`, `\C-z` on GNU); history in memory only (never `write_history_file`). The service starts the console with `EDITRC=/dev/null` and `INPUTRC=/dev/null` (T015).
- [X] T012 [US2] [V] Tests in `tests/unit/test_console.py`: drive the REPL with piped stdin and a recording `Popen`: only `[sys.executable, "-m", "rubban.cli", …]` is ever started (process audit, SC-002), `conv rename x "a; rm -rf ~"` reaches argv as one literal; `attach`/`serve`/`console`/`ls` refused and recorded with reason only; `down` without `y` runs nothing; `use` changes the fill-in; Ctrl-C (a real child `python -c` sleeping, SIGINT to the group) interrupts the child and the REPL prompts again; completion candidates for `""`, `me`, `member s`, `member set --r`; the child environment has no `TMUX`/`TMUX_PANE` with `RUBBAN_TMUX_SOCKET` unset; SC-001: for every command and group in the Click tree, `--help` through the console equals `rub … --help`.
- [X] T013 [US2] [V] PTY tests in `tests/unit/test_console.py` (`pty.fork`, real `rub console`, `EDITOR`/`VISUAL` = a marker-writing script): `Esc x`, `Esc X`, `Ctrl‑X Ctrl‑E`, `Ctrl‑Z`, `Esc x` + `bind -v` + `v` start nothing and the prompt answers (a planted `bind ^[x ed-command` fails it, research C13); a hidden prompt (`user passwd <u>` against a temp state) reads without echo; Ctrl-C at a `typer.prompt` returns to `rub>`.
- [X] T014 [G] Phase 3 gate (US2 complete on the host).

## Phase 4: User Story 1 - Run rub commands from the board (Priority: P1) 🎯 MVP

**Goal**: the owner opens the console from the board and uses it in the 010 sheet.
**Independent test**: phone-width browser, open console, run `status`, change a member setting, see it in `status --show-config`.

- [X] T015 [US1] `src/rubban/service/console.py`: `ConsoleManager(runtime, idle_minutes, terminal)` per plan.md design note 4: `open(session, project, address)` (reuse while its tmux session lives; else `create_console("rubcon_<token>", home, [sys.executable, "-P", "-m", "rubban.cli", "console", "--project", p, "--user-id", uid, "--address", addr])` on the console server), `get`, `end` (process-group TERM → 2 s → KILL, then kill the session; research C15), `end_all`; a per-sign-in `asyncio.Lock` with the sign-in re-checked before publishing (C16); the tmux session is created with `-e EDITRC=/dev/null -e INPUTRC=/dev/null`; view argv = `tmux.view_argv(name, CONSOLE_WINDOW)` under `console_server()`.
- [X] T016 [US1] `src/rubban/service/console.py` routes per `contracts/console-api.md`: GET/POST/DELETE `/api/v1/console`, POST `/api/v1/console/leave-scroll`, GET `/console/{rest}`, WebSocket `/console/ws` (Origin 4403, signed out 4401, not owner or off 404/4403, no console 4404, keys update `last_key`, 2 s sign-in watch → 4401). `src/rubban/service/app.py`: mount when both switches are on, otherwise the same addresses answer exactly as for a non-owner (401 signed out, 403 without CSRF on a change, else 404; the WebSocket 4401/4403); `/api/v1/me` gains `console` for the owner only (`on`, `off`, `unavailable`); SPA fallback excludes `console/`.
- [X] T017 [US1] `src/rubban/service/runner.py`: kill every console-server session before serving **whatever the switches** (C16); create the manager when `console.enabled and terminal.enabled`; `end_all()` in `finally`; a separate task every 1 s runs `await manager.tick(conn)` (program exited → forget; idle by `max(last_key, tmux activity)` in wall-clock seconds > `idle_minutes` → end; sign-in not alive → end); prune `console_line` at start and every 24 h with `keep_days` (prune runs even when the console is off).
- [X] T018 [US1] [V] Tests in `tests/contract/test_console_api.py` (fake ttyd/tmux as the terminal tests do): open reuses per sign-in, two sign-ins get two consoles, unknown project 404, `me.console` values, DELETE ends, idle ends, service start ends leftovers, leave-scroll only for this console; concurrent opens give one console and opens and ends racing leave none untracked (`test_open_and_end_at_once_leave_no_console_untracked`). Integration in `tests/integration/test_tmux_driver.py`: `end()` stops a pane child that ignores SIGHUP and SIGTERM, while a session on the main server survives; enabled → leftover → restart with the console off leaves no console session.
- [X] T019 [P] [US1] `board/src/app/TerminalSheet.tsx`: lift the body of `TerminalHost` (head with size/place/close, frame, key bar, scroll gate, see-through, phone viewport fit, focus return) into a component taking `{title, src, leaveScroll, onClose, extraActions}`; `board/src/app/TerminalHost.tsx` uses it with no behaviour change (existing e2e and `board/tests/unit/workbench.test.tsx` stay green).
- [X] T020 [US1] `board/src/api.ts` (`console`, `openConsole`, `endConsole`, `consoleLeaveScroll`, `Me.console`), `board/src/app/consoleStore.ts` (open/close store, pushState so Back closes), `board/src/app/ConsoleHost.tsx` (POST with the project being viewed; states opening, running, ended with Open again, unreachable (the service did not answer) with Open again, off, unavailable with reason; polls GET every 3 s while open; End console action), mounted in `board/src/app/App.tsx`.
- [X] T021 [US1] Entry points, owner and `me.console !== "off"` only: footer button in `board/src/app/AppFooter.tsx` (wide), row in `board/src/app/More.tsx` (phone), command in `board/src/app/CommandPalette.tsx`, item in the account menu in `board/src/app/Header.tsx`; `unavailable` shows its reason in text on press (FR-012), never only a tooltip. Strings `console.*` in `i18n/*/board.json`, every locale (Arabic by the i18n specialist).
- [X] T022 [US1] [V] `board/tests/unit/workbench.test.tsx`: ConsoleHost renders each state; entries hidden for a non-owner and when off. `tests/fixtures/board_demo.py`: `--console` writes `[console] enabled = true`; `scripts/dev.sh` comment lists it.
- [X] T023 [US1] `board/tests/e2e/console.spec.ts`: wide footer → sheet with `rub (<project>)>` prompt (a reopen measured under 2 s; the first open, which starts the terminal server, under 5 s); phone More → full sheet with key bar; palette entry; account-menu entry at 1024; axe AA; Arabic UI with LTR terminal.
- [X] T024 [G] Phase 4 gate + Chrome validation (quickstart "By hand" 1–4, 7, 8).

## Phase 5: User Story 3 - Owner only, switchable, recorded (Priority: P1)

**Goal**: only the owner reaches it; it is off by default; every line is recorded and listable.
**Independent test**: non-owner and signed-out refused on page, HTTP and WebSocket; three lines → `rub console log` lists three.

- [X] T025 [US3] [V] `src/rubban/cli/console.py`: `rub console log [--limit N (1..1000, default 50)] [--json]` per `contracts/cli.md`; text lines from catalogue messages. Tests in `tests/unit/test_console.py`: N lines → N entries, refused ones without text beyond the command word, no output anywhere (SC-005); `--json` shape.
- [X] T026 [P] [US3] [V] `tests/contract/test_api_auth.py` and `tests/contract/test_console_api.py` (the console's own WebSocket cases live there, not in `test_ws_security.py`): every console route refuses signed-out (401/4401), non-owner (404/4403, body says nothing about a console), foreign Origin (4403), missing CSRF on POST/DELETE (403); console off or terminal off → 404 for the owner too; a revoked sign-in closes the socket with 4401 and ends the console within 5 s (SC-003, SC-006). Prove: a planted route without the owner check fails the suite.
- [X] T027 [US3] Chrome: sign in as the demo's non-owner, no entry anywhere, `/console/` 404 (quickstart 5); `rub console log` against the demo state (quickstart 6).
- [X] T028 [G] Phase 5 gate.

## Phase 6: Polish & cross-cutting

- [X] T029 [P] `docs/decisions.md`: D-28 "The rub console" (owner only, off by default, own tmux server with no keys, no shell on the path, record without output). `docs/research.md`: link `specs/009-rub-console/research.md` C1–C2 measurements. `README.md`: one line on `[console]` if the terminal is described there.
- [X] T030 [P] `.claude/skills/akhiq/SKILL.md` Project profile: list the 009 paths (as for 002).
- [X] T031 Run quickstart.md end to end; `/akhiq.ralph` one sweep.
- [X] T032 [G] Final gate (full tier), then `/akhiq.review` up to three times, fixing every finding.

## Dependencies

- Phase 1 → Phase 2 → Phase 3 (US2: the prompt program) → Phase 4 (US1 needs the program) → Phase 5 (US3 adds the log command and auth proofs over US1's routes) → Phase 6.
- US2 is listed before US1 because US1 hosts US2's program; both are P1.

## Parallel examples

- Phase 1: T002 and T003 together.
- Phase 2: T006, T007, T008 together after T005 starts (different files).
- Phase 4: T019 (board lift) alongside T015–T018 (service).

## Implementation strategy

The minimum shippable increment is Phases 1–5: Phase 4 makes the console usable, but FR-006's
`rub console log` and the authorisation and revocation proofs the constitution requires are in
Phase 5. Phase 6 is docs and the final review.
