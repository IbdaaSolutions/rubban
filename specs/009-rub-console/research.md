# Research: The rub console on the board

Labels follow `docs/research.md`: **MEASURED** (source + date), **INFERRED**, **GUESSED**.

## C1. tmux runs a console's program without a shell when given argv

- **MEASURED 2026-10-22, tmux 3.7c**, private server (`-L`, `-f /dev/null`):
  `new-session -d -s p -x 80 -y 20 /bin/sleep 30` (the command as separate arguments). The pane's
  process is `/bin/sleep 30` and its parent is the tmux server: no `sh -c` in between.
- `tmux.create_session` passes one string (`_fresh(argv)`, a `shlex.join`), which tmux runs through
  `default-shell -c`. That is fine for sessions (a web terminal there is full shell access by
  Principle VIII) but not for the console.
- **Decision**: the console's tmux session is created with the program as separate arguments, by a
  helper of its own (`tmux.create_console`), never `create_session`.
- **MEASURED 2026-10-22, tmux 3.7c**: a command of ONE word is still run through
  `default-shell -c` (`cat` alone died under `default-shell /usr/bin/false`; `cat -` ran, with
  `#{pane_start_command}` `cat -`). `create_console` refuses fewer than two words; the console's
  own command line always has more.
- **Alternatives**: ttyd running `rub console` directly (no tmux). Rejected: ttyd starts one
  process per connection and ends it when the socket closes, so closing the sheet would end the
  console (FR-010), and the 010 scroll gate needs tmux copy mode.

## C2. A console's tmux server has no key that reaches a shell

- A tmux client can run any tmux command through the prefix key (`C-b :`, `C-b c` = new window
  with the default shell) and through the mouse menus (`MouseDown3Pane` offers split and respawn).
  On the console's server each of those would be a shell.
- **MEASURED 2026-10-22, tmux 3.7c**: after `unbind-key -a -T prefix` the prefix table no longer
  exists; after `unbind-key -a -T root` the root table has 0 keys. The copy-mode table keeps 75
  bindings; the only ones naming a pipe are `copy-pipe*` (which pipe to `copy-command`, empty by
  default) and `run-shell -d 0.3` with no command (a delay).
- The default copy-mode tables also hold `command-prompt` templates (`g`, `f`, `C-r` …) and the
  root and prefix tables hold menus with Split and Respawn (MEASURED, `list-keys`, 2026-10-22).
- **Decision**: consoles run on a tmux server of their own (`console_server()`, socket
  `<RUBBAN_TMUX_SOCKET>-console`, else `rubban-console`), always with Rubban's own
  `src/rubban/launch/console.tmux.conf` (`-f`, and `source-file` again before every
  `new-session`, so the keys are the locked ones whoever started that server; never the user's
  `tmux.conf`). The file sets `prefix None`, `prefix2 None`, empties the prefix, root, copy-mode
  and copy-mode-vi tables (`unbind -q -a`), then binds only scrolling back and leaving it (root
  `WheelUpPane copy-mode -e`; copy-mode wheel, PageUp/PageDown, Up/Down, and `q`/Escape/C-c to
  cancel), with `copy-command ""`, `default-shell /usr/bin/false`, `status off`, `mouse on`,
  `remain-on-exit off`. `default-shell` as `/usr/bin/false` means any path that would still reach
  "the default shell" ends at once. MEASURED: repeating the file is idempotent (`unbind -q`).
- A test asserts on a live private server that the key tables hold exactly those bindings (a
  planted extra binding fails it), that `copy-command` is empty and `default-shell` is
  `/usr/bin/false`.
- The leave-scroll gate (010 FR-020) works unchanged: `tmux.leave_copy_mode` inside
  `console_server()`.

## C3. Running `rub` from the console

- `rub` is the `rubban.cli:app` Typer entry point (`pyproject.toml`). There is no
  `python -m rubban.cli` today.
- **Decision**: add `src/rubban/cli/__main__.py` calling `app(prog_name="rub")`. The console runs
  each accepted line as `subprocess.Popen([sys.executable, "-P", "-m", "rubban.cli", *args])`, a
  list (`-P`: never a `rubban` package from the current folder first, review 2026-10-22),
  `shell=False`, the console's own stdin/stdout/stderr (the terminal), so colours, the picker and
  hidden password prompts behave as on the host. `prog_name="rub"` keeps help text identical to
  the `rub` script (SC-001 compares them).
- **Alternatives**: calling the Typer app in-process (`standalone_mode=False`). Rejected: a crash,
  `sys.exit` or a stuck command would take the console with it, and Ctrl-C could not interrupt it
  cleanly.

## C4. Ctrl-C and Ctrl-D

- The terminal's Ctrl-C sends SIGINT to the foreground process group: the console and its child.
- **INFERRED (CPython source, `signalmodule.c`)**: CPython installs its KeyboardInterrupt handler
  only when SIGINT is at its default at start-up; an ignored SIGINT stays ignored in a child. So the
  console must not *ignore* SIGINT while a child runs. It installs a Python handler that does
  nothing; `exec` resets caught signals to default, so the child still gets KeyboardInterrupt.
  A unit test proves the child is interrupted and the console survives.
- At the prompt, Ctrl-C raises KeyboardInterrupt in `input()`: the console clears the line and
  prompts again. Ctrl-D raises EOFError: the console exits 0, the tmux session ends (no
  `remain-on-exit`), ttyd's client is closed and the board shows "ended".

## C5. Line editing and completion

- **MEASURED 2026-10-22**: the project's Python 3.14 has `readline.backend == "editline"` (libedit,
  as on stock macOS builds).
- **Decision**: stdlib `readline` (no new dependency). Tab is bound with
  `bind ^I rl_complete` on editline and `tab: complete` on GNU readline, chosen from
  `readline.backend`. See C13 for the editor's own escape routes. Completion candidates come from the Click command tree Typer builds
  (`typer.main.get_command(app)`): command and group names at each level, then option names of
  the resolved command (FR-008). History is in memory only, never written to disk.

## C6. Splitting and refusing a line

- **Decision**: `shlex.shlex(line, posix=True, punctuation_chars=True)` with
  `whitespace_split=True` gives quotes and backslash escapes and returns runs of `();<>|&` as
  separate tokens. Refusal is decided on the **raw line** before splitting, by a scanner that
  tracks quote state: outside single quotes, any `$` or backtick is refused (substitution);
  outside any quotes, `|;&<>()` and unquoted glob characters `*?[` are refused; a first word of
  the form `NAME=value` is refused; any control character other than Tab is refused; unbalanced
  quotes (shlex `ValueError`) are refused. Inside double quotes `$` and backtick are still refused
  (a shell would expand them there), so the owner learns the console is not a shell.
- Each refusal has a stable reason code (`not_rub`, `operator`, `substitution`, `glob`,
  `assignment`, `control`, `quotes`, `too_long`, `tilde` (a word starting with an unquoted `~`, which a shell would expand), `comment` (a word starting with an unquoted `#`), `nested_console` (exactly `console`; `console log` runs), `attach`, `serve`, `help_args`, `group_args` (anything but help between a command group and its sub-command, so Click can never pick a sub-command past these checks, e.g. `conv -- attach`: Codex review 2026-10-22)), printed as
  a `cli:console.refused.*` catalogue message and recorded (FR-006).
- Lines longer than 4096 characters are refused (`too_long`).

## C7. Filling in the project

- Every command that takes a project declares `WORKSPACE_OPTION` (`--workspace`, `-w`)
  (`cli/common.py`).
- **Decision**: resolve the command path through the Click tree, then let the command's own
  parser read the rest (`make_context(..., resilient_parsing=True)`: no callback runs), so an
  option's value is never mistaken for an option (`--remote-control-name -wother` is a name;
  Codex review 2026-10-22). When the parsed `workspace` is empty, the command declares
  `--workspace`, and no `--all` it declares was given, `-w <project>` is inserted right after the
  command path. `down` asks first unless its parsed `keep_service` is set.

## C8. Who ran it, from where

- The service starts each console with hidden options:
  `rub console --project <p> --user-id <id> --address <peer>`. The peer is the address the board
  resolved for the request that opened the console (trusted-proxy aware, `proxyheaders.resolve`).
  `rub console` run directly on the host records user `None` and address `local`.
- The console writes its own record rows (`repo.record_console_line`) on its own connection to the
  state database; the service only prunes (C9).

## C9. Retention

- **Decision**: `[console] keep_days` (1–3650, default 90) in the service config. The service
  deletes older `console_line` rows at start and then once every 24 hours in its main loop
  (`repo.prune_console_lines`).

## C10. One console per sign-in, its life

- **Decision**: the service keeps an in-memory map from board sign-in id to a console: a random
  token (`secrets.token_hex(6)`), the tmux session name `rubcon_<token>`, the project, and its
  ttyd. The sign-in id never appears in a name or a path.
- It ends (tmux session killed, ttyd stopped) when:
  - the program exits (Ctrl-D, `exit`): the session disappears; the next check forgets it;
  - idle: no key through the board and no output (tmux `#{window_activity}`) for
    `[terminal] idle_minutes`, whether or not the sheet is open (FR-010);
  - the sign-in ends (sign-out, revocation, expiry): checked by a task of its own every 1 s (C16),
    which closes every open socket of that sign-in with 4401 first, then stops the programs; the
    socket's own 2 s watch (as the session terminal's) is a second path; within 5 s (SC-006);
  - the service stops (every console session is killed) or starts (the console server's leftover
    sessions are killed before serving).
- Killing the tmux session sends SIGHUP to the pane: the console and its running command end.
  Sessions a command started are on the main tmux server and are untouched.

## C11. The board side

- The session terminal's sheet (`TerminalHost`) is tied to a thread and a card. **Decision**: lift
  the sheet's body (head with size, place and close; the frame; the key bar; the scroll gate) into
  a `TerminalSheet` component that takes a source URL, a title, a leave-scroll call and a close
  action. `TerminalHost` and the new `ConsoleHost` both use it, so the console gets the 010 key bar,
  text size and drawer/overlay choice with no copy.
- The console opens as an overlay state (a small store like `openTool`), not a route, so it can
  open over any page; a history entry is pushed so Back closes it.
- Entry points (owner only, console on): the footer (wide), the More screen (phone), the command
  palette (every layout) and the account menu (every layout; the split layout has no footer).
- State comes from GET `/api/v1/console` (`off`, `unavailable` with a reason, `none`, `running`).
  While the sheet is open it polls every 3 s; `running` → `none` shows "This console has ended"
  with Open again.

## C12. Versions

- tmux 3.7c, ttyd 1.7.7 (MEASURED 2026-10-22, `tmux -V`, `ttyd --version`) — the versions 010
  measured with. No new Python or npm dependency.

## C13. The line editor's own escape routes (Codex review, 2026-10-22)

- **MEASURED 2026-10-22** (`readline.parse_and_bind("bind")`, Python 3.14 editline): the emacs map
  binds `^[x` and `^[X` to `ed-command` (editline's own command line: `bind`, `edit`, `settc`,
  `setty` …, from which `bind -v` reaches vi mode, whose `v` is `vi-histedit`: it runs
  `$EDITOR`/`vi` on the line), and `^Z` to `rl_tstp` (suspend). libedit also reads `$EDITRC` or
  `~/.editrc` when it starts; GNU readline reads `$INPUTRC`/`~/.inputrc`.
- **Decision**: the console process is started with `EDITRC=/dev/null` and `INPUTRC=/dev/null`.
  On editline it then applies `bind -e` (the default emacs map), binds `^[x`, `^[X` and `^Z` to
  `ed-unassigned`, and binds `^I` to `rl_complete`. With `ed-command` unreachable, no key can
  switch to vi mode or reach `vi-histedit`. INFERRED, not measured (no GNU-readline build here):
  on GNU readline it binds `"\ex"`, `"\C-x\C-e"`
  (edit-and-execute) and `"\C-z"` to nothing. It also sets the terminal's suspend characters
  (`VSUSP`, `VDSUSP`) to disabled and installs a no-op SIGTSTP handler.
- **MEASURED 2026-10-22** (a pty, Python 3.14 editline, `PATH` holding a stand-in `vi`): on a
  plain `input()` prompt, `Esc x`, `bind -v` Enter, `x`, `Esc`, `v` runs `vi /tmp/histedit.*` —
  `vi` from `PATH`, not `$EDITOR`. An `EDITRC` file holding `bind -v` was **not** read by this
  build; the console sets `EDITRC`/`INPUTRC` to `/dev/null` anyway, for builds that do.
- **Test**: through a real pseudo-terminal, with `EDITOR`/`VISUAL` set to a script that writes a
  marker file, the keys `Esc x`, `Esc X`, `Ctrl‑X Ctrl‑E`, `Ctrl‑Z` and `Esc x bind -v` + `v` start
  nothing (no marker) and the prompt still answers. A plain editline prompt with the same keys
  does run `vi` (the known-bad). The GNU-readline branch has no known-bad yet: on such a build
  the check is untrusted until proved.

## C14. The console's `TMUX` must not reach its commands (Codex review)

- The console runs inside a tmux pane, so its environment carries `TMUX` (and `TMUX_PANE`) naming
  the console server. `tmux.py`'s `_base()` adds `-L` only when `RUBBAN_TMUX_SOCKET` is set; with it
  unset (real use), a child `rub up` would talk to the **console** server.
- **Decision**: every command the console runs gets an environment without `TMUX` and `TMUX_PANE`.
  A test with `RUBBAN_TMUX_SOCKET` unset checks the child's environment.

## C15. Ending a console ends its command (Codex review)

- SIGHUP from killing the pane can be ignored. **Decision**: `end()` reads the pane's process id
  (`#{pane_pid}`, the console, its own process group as the pane's session leader), sends SIGTERM
  to that group, waits up to 2 s, then SIGKILL to the group, then kills the tmux session. Sessions a
  command started live on the main tmux server (their own process groups) and are untouched.
  Integration test: a pane program whose child ignores SIGHUP and SIGTERM is gone after `end()`.
- Residual (accepted): a process that leaves the group itself (`setsid`, e.g. a job-control shell
  inside an allowed editor) is not reached. It is the owner's own program, as on the host.

## C16. Concurrency and clocks (Codex review)

- One `asyncio.Lock` per sign-in guards open, end and the tick's ending, so two POSTs never make
  two consoles and an end never races a create; the sign-in is re-checked under the lock before a
  new console is published.
- Idle uses wall-clock seconds on both sides: `last_key` is `time.time()`, tmux
  `#{window_activity}` is epoch seconds.
- The sign-in watch is a task of its own, every 1 s, separate from reconciliation, so a slow
  reconcile cannot delay the 5 s close (SC-006).
- Console-server leftovers are killed at every service start, **whatever** the switches (a crash
  then a restart with the console off leaves none).

## C17. Location safety for the record (Codex review)

- The console writes the state database. **Decision**: at start it resolves locations with the
  CLI's own `ready_all(locs, skip_unreadable=True)` (checked against every project's root and
  members, Constitution II) before opening the database, as other CLI commands do.
