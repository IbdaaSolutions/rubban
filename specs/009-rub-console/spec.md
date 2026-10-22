# Feature Specification: The rub console on the board

**Feature Branch**: `009-rub-console`

**Created**: 2026-10-20 (written ahead); revised 2026-10-22 against `main` after 006, 007, 008 and 010

**Status**: Draft

**Input**: Maintainer, 2026-10-20: "you know in Rancher or Portainer there's a button that opens the
low level 'kubectl' command … I want something similar for the 'rub' command that opens a high
level terminal within the web interface or the app and be ready for rub commands."

## Context

Everything Rubban does is a `rub` command, and the board covers only part of it. Some things are
CLI only: member settings, scan roots (003), the lead's Remote Control setting, users and
`rub status --show-config`. Today the owner needs a terminal on the host for them. Rancher and
Portainer solve this with a button that opens a terminal already set up for `kubectl` inside the
web page.

009 adds a **rub console**: a terminal on the board that runs `rub` commands and nothing else. It
sits on the web terminal the board already has (ttyd behind the service's sign-in, D-04), and on
the terminal sheet 010 made work on a phone (key bar, text size). It is a *console for Rubban*,
not a shell on the host.

What changed since this spec was first drafted:

- **007 shipped the partner shell**: a real login shell in a member's folder, owner only, behind
  `[terminal] enabled` and the project's partner tool. The owner can therefore already reach a
  full shell from the board when they choose to. The console is the narrower tool: Rubban's own
  commands, with no shell around them.
- **010 made the terminal sheet work on a phone**: a key bar (Esc, Tab, arrows, Ctrl‑C, Enter) and
  a per-device text size. The console uses the same sheet.
- **The design reserves the console's place**: the workbench footer (desktop) and the More screen
  (phone) carry a "rub console" entry (`docs/design/README.md`, 009 placeholders).

Vocabulary is that of 001 to 010. New here:

- **Console**: a board terminal running Rubban's own command prompt, `rub>`. It is not a session
  terminal, not a partner shell and not a system shell.
- **Console record**: the list of commands run in consoles, kept by Rubban without their output.

## Constitution and decisions affected

- **VIII (private by default).** A web terminal is treated as full access to the host. The console
  is off unless the owner turns it on, needs the web terminal to be on as well, is owner only on
  every route (page, HTTP and WebSocket upgrade), and sits behind the board's sign-in and Origin
  check like every other terminal.
- **IV (the user's permissions stand).** The console never types into a session and never answers
  a prompt. `rub` commands that start sessions launch them exactly as `rub` on the host does.
- **II.** The console writes nothing under a member folder by itself. `rub` commands it runs behave
  exactly as they do on the host, under the same opt-ins.
- **V.** The console shows `rub`'s own output and exit status, never a summary or a guess.
- **XI.** The console's controls, entry points and refusals shown on the board are in every locale.
  The terminal text, `rub`'s own output and what the owner types stay as they are: left-to-right,
  untranslated, unaltered.
- **XII.** It works from phone width with the 010 key bar, by touch and by keyboard.

## Clarifications

### Session 2026-10-22

Answered with Codex as the clarifying partner (the maintainer's instruction).

- Q: Should commands that run other programs (`up` runs members' start commands, `brief edit` opens
  the editor, `member edit` stores one) run, ask first, or be refused? → A: Run as
  on the host, recorded; the owner's risk. "Only rub" restricts what the console's prompt starts,
  not what a `rub` command runs by design (an editor's own shell escape is the owner's).
- Q: Does a console belong to one board sign-in or to the owner across devices? → A: One board
  sign-in; each device has its own console.
- Q: What is recorded for a refused line? → A: The refusal reason only, plus the first word when
  it is a `rub` command name; never the rest of the line (it may be a pasted secret).
- Q: How long is the console record kept? → A: A service setting `[console] keep_days`, 1 to 3650,
  default 90; older entries are deleted when the service starts and daily while it runs.
- Q: Can the owner change the console's project while it runs? → A: Yes, with a built-in
  `use <project>`; `-w` on one command overrides it for that command only; board navigation does
  not change it.
- Q (planning, 2026-10-22): Does turning the console off end open consoles at once? → A: No: the
  service reads `[console]` when it starts, as it does `[terminal]`; the restart that applies it
  ends every console.
- Q (raised by Codex): What ends when a console ends? → A: The console and the command running in
  it are stopped. Sessions a command already started (`up`, `lead start`) are independent and keep
  running.
- Q (raised by Codex): Which commands get the project filled in, and from which folder do they
  run? → A: Only commands that take a project option, as declared by the CLI; others run
  unchanged. The console runs in the owner's home folder, so a relative path such as `init .` means
  the home folder, as in a new terminal on the host.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Run rub commands from the board (Priority: P1)

The owner presses **rub console** in the footer (on a phone: More → rub console). A terminal opens
over the board, in the drawer on a wide screen or the full sheet on a phone, at a `rub>` prompt
for the project being viewed. They type `status --show-config`, `member set web --remote-control
on` or `conv list`, and see the same output, colours and prompts (including the tick-box picker
and hidden password entry) as `rub` in a terminal on the host. `help` lists the commands, and
Tab completes command and option names. Closing the sheet leaves the console running until the
idle limit, so reopening on the same device returns to the same screen.

**Why this priority**: it is the request. It also makes every CLI-only setting reachable from a
phone.

**Independent Test**: from a phone-width browser, open the console, run `status`, change a
member's setting and see the change in `status --show-config`, without any other terminal.

**Acceptance Scenarios**:

1. **Given** the owner is signed in and the console is on, **When** they press rub console,
   **Then** a terminal opens at a `rub>` prompt naming the project being viewed, within 2 seconds
   (the first console after the service starts may take longer while its terminal server starts).
2. **Given** the console, **When** the owner types a `rub` command with arguments, **Then** it runs
   as `rub <args>` with the project filled in (unless the owner gave one), and its output streams
   live as it is written.
3. **Given** a command that asks questions (the init picker, a confirmation, `user passwd`),
   **When** it runs, **Then** it works with keys exactly as on the host, including the 010 key bar
   on a phone.
4. **Given** the console was closed, **When** the owner reopens it on the same device within the
   idle limit, **Then** the same console, with its earlier output, is shown.
5. **Given** the owner is at Home (no project being viewed), **When** they open the console,
   **Then** the prompt names no project and commands run without one, as `rub` on the host does
   when no project is given.
6. **Given** a console for project A, **When** the owner types `use B`, **Then** the prompt names B
   and later commands run for B; `use` with an unknown project is refused and changes nothing.

---

### User Story 2 - Only rub, never a shell (Priority: P1)

Anything that is not a `rub` command is refused: `ls`, `bash`, `sudo`, pipes, `;`, `&&`, `||`,
redirection, `$(…)`, backticks, globs that would need a shell, and environment assignments. The
console never starts a shell, and arguments are never passed through one. Commands that would
leave or break the console are refused or handled: `attach` and `conv attach` say to use the
session's own Terminal on the board, `serve` says the service is already running, and `down` (which also stops
the service hosting the console, unless `--keep-service`) asks first and says what will happen.

**Why this priority**: a terminal on the host reachable from a browser is the most powerful thing
the board could have. The console must be no more than Rubban itself.

**Independent Test**: fifty crafted inputs (shell syntax, escapes, control characters, very long
lines, unbalanced quotes, a `rub` argument containing `;rm`) are each either refused before
anything runs or passed to `rub` as literal arguments. The console's prompt starts no program
other than `rub` itself (checked by a process audit in the test); programs a `rub` command runs
by design (start commands, the editor) are that command's, as on the host.

**Acceptance Scenarios**:

1. **Given** the console, **When** the owner types `ls` or `bash`, **Then** it is refused with a
   message that only rub commands run here, and nothing runs.
2. **Given** `conv rename <id> "a; rm -rf ~"`, **When** it runs, **Then** the conversation's
   title is that literal text, and nothing else runs.
3. **Given** a command is running, **When** the owner presses Ctrl‑C, **Then** that command is
   interrupted and the console returns to `rub>`. Ctrl‑C at an empty prompt clears the line.
4. **Given** the prompt, **When** the owner types `exit` or presses Ctrl‑D, **Then** the console
   ends and the sheet says so, never dropping to a shell.
5. **Given** `down` without `--keep-service`, **When** typed, **Then** the console says the board
   and this console will stop and asks for confirmation; only `y` proceeds.

---

### User Story 3 - Owner only, switchable, recorded (Priority: P1)

Only the owner sees the rub console entry and can reach its routes. Every command run there is
recorded with who ran it, when, from which address, for which project, its arguments and its exit
status, but never its output. The owner can list the record with `rub console log`, and the
record follows a retention limit. The console is off until the owner turns it on in the service
config.

**Why this priority**: the console can change everything Rubban manages.

**Independent Test**: a non-owner and a signed-out caller are refused on the page, the HTTP route
and the WebSocket upgrade. After three commands, `rub console log` lists exactly those three, with
their exit statuses.

**Acceptance Scenarios**:

1. **Given** a signed-in non-owner, **When** they open the console's address or its WebSocket,
   **Then** they are refused and learn nothing about whether a console exists; the entry is not
   shown to them.
2. **Given** the console is off (the default) or the web terminal is off, **When** anyone opens
   it, **Then** it is refused, and the entry is not shown.
3. **Given** a console is open, **When** that sign-in is revoked, signed out elsewhere or expires,
   **Then** the console closes within 5 seconds and the sheet asks to sign in again.
4. **Given** three lines were entered (one refused), **When** the owner runs `rub console log`,
   **Then** it lists the two that ran with their arguments and exit statuses, and the refused one
   with its reason only, newest first, with no output from any of them.

---

### Edge Cases

- **Two consoles at once** (desktop and phone, each signed in): each is its own console with its
  own screen, and both are recorded with their own address.
- **A long command** (`up` of a large project): output keeps streaming; the idle limit counts from
  the last output or key, not from the command's start.
- **A right-to-left argument** (an Arabic role): passed to `rub` exactly as typed. The terminal
  stays left-to-right and untranslated (Principle XI); the sheet's controls are translated.
- **The service restarts** while the console is open: the sheet says the connection was lost and
  offers to reopen. A reopened console is a new one; nothing is replayed.
- **The console is turned off** in the service config: it takes effect when the service restarts,
  and the restart ends every console (as for `[terminal]`).
- **A phone keyboard without Tab, arrows or Ctrl**: the 010 key bar offers them.
- **ttyd or tmux missing**: the entry says the console is unavailable and why, as the session
  terminal does, rather than opening an empty sheet.
- **`rub console` typed inside the console**: refused (one console at a time per sheet).
- **A console ends** (idle, `exit`, sign-out, service restart) while a command runs: that command is
  stopped with the console. Sessions it already started keep running.
- **A relative path** (`init .`): relative to the owner's home folder, where the console runs.
- **`brief edit`** (opens the owner's editor) and `up` (runs each member's configured start
  command): they run as on the host, inside the console's terminal. See Assumptions.
- **Escape keys of the line editor** (Esc x, a vi mode, Ctrl‑Z): they do nothing at `rub>`.
- **`help conv rename <id> --`**: refused; `help` takes command names only.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The console MUST run Rubban's own prompt program (`rub console`), never a system
  shell, as the service's user, in the board's web terminal (ttyd on an owner-only Unix socket,
  behind the service's sign-in for HTTP and the WebSocket upgrade, with the Origin check). The
  prompt's own line editing MUST offer no way to run another program or an editor, and MUST NOT
  read the owner's line-editor configuration. Suspending the console (Ctrl‑Z) MUST be impossible.
  Commands run from the console MUST NOT inherit the console's own terminal-multiplexer
  connection.
- **FR-002**: Each line MUST be split with shell-like quoting rules (quotes and backslash escapes
  only) into an argument list and run as `rub <args>` with the argument list passed directly,
  never through a shell. A line containing an unquoted shell operator (`|`, `;`, `&`, `<`, `>`,
  `(`, `)`), a command or variable substitution (`$`, backticks), an unquoted glob (`*`, `?`,
  `[`), a leading environment assignment (`NAME=value`), a control character other than Tab, or
  unbalanced quotes MUST be refused before anything runs, with the reason. A first word that is
  not a `rub` command or a console built-in (`help`, `use`, `exit`, `clear`) MUST be refused.
  The console MUST run in the owner's home folder.
- **FR-003**: The console's entry points (the footer button, the More screen item, the command
  palette, the account menu) and every console route MUST be the owner's only (Constitution VIII, one
  authorisation point). A non-owner, signed-out or cross-origin caller MUST be refused on the
  page, the HTTP route and the WebSocket upgrade: as for every board route, a changing request
  needs the board's CSRF header and the WebSocket upgrade needs an allowed Origin. Revocation,
  sign-out or expiry MUST close open consoles within 5 seconds.
- **FR-004**: The console MUST be off by default and need both a `[console] enabled` service
  setting and `[terminal] enabled`. Its idle limit is the terminal's (`[terminal] idle_minutes`).
  Like `[terminal]`, the setting is read when the service starts: turning it off takes effect at
  the next service start, and a service stop or start MUST end every console. Ending a console
  MUST stop the command running in it; sessions that command already started are not stopped.
- **FR-005**: The project being viewed when the console opens MUST become the console's project,
  and the prompt MUST name it. It is filled in only for commands that take a project option (as
  the CLI declares them), unless the owner gives one on that command (`-w`/`--workspace`). The
  built-in `use <project>` MUST change the console's project (an unknown project is refused) and
  `use -` MUST clear it; board navigation MUST NOT. With no project in view, or with `--all` on a
  command that declares it, none is filled in.
- **FR-006**: Every line the console runs or refuses MUST be recorded in the state database
  (user, time, address, the console's project, the project the command ran for, outcome), never
  its output. A run line is recorded before its command starts. A run line records its argument list
  and exit status. A refused line records only the refusal reason, plus its first word when that
  is a `rub` command name; never the rest of the line. Entries older than `[console] keep_days`
  (1 to 3650, default 90) MUST be deleted when the service starts and daily while it runs.
  Built-ins (`help`, `use`, `exit`, `clear`) and empty lines are not recorded. `rub console log`
  MUST list the record, newest first, with `--json`.
- **FR-007**: `attach` and `conv attach` (any command that would put the console's terminal inside
  a session) MUST be refused with a pointer to the session's own Terminal on the board; the check
  is on the resolved command, not the first word.
  `serve` MUST be refused because the service is already running. `down` that would stop the
  service MUST say so and ask for confirmation first. `console` MUST be refused inside a console.
- **FR-008**: `help` and Tab completion MUST come from the CLI's own command definitions, so they
  never drift from `rub --help`. `help` takes only command names (no options or arguments) and
  never runs a command.
- **FR-009**: Ctrl‑C MUST interrupt the running command and return to `rub>`; Ctrl‑D and `exit`
  MUST end the console. Neither MAY ever leave a shell behind. Ending a console MUST stop every
  process of the command running in it, including one that ignores the hang-up signal, within
  5 seconds.
- **FR-010**: Each signed-in board session MUST get its own console. Closing the sheet MUST NOT end
  it; reopening on that device within the idle limit MUST show the same console. Idle consoles
  (no key and no output for the idle limit) MUST be ended. The sheet MUST also offer to end the
  console at once, and MUST say so when the console has ended or the service cannot be reached,
  with a way to open a new one.
- **FR-011**: The sheet's controls and messages MUST be in every locale (Principle XI). The
  terminal text itself stays left-to-right and untranslated. The sheet MUST work at phone width
  with the 010 key bar and text size (Principle XII). The console's own prompt messages (refusals,
  confirmations) come from the `cli` catalogue like every other `rub` message (D-17).
- **FR-012**: When the console cannot start (ttyd or tmux missing), the entry MUST say it is
  unavailable and why, reachable by touch, never only in a hover tooltip.

### Key Entities

- **Console**: belongs to one board sign-in; project (changed by `use`), opened at, last activity. Lives while it is
  used, ends at the idle limit, on Ctrl‑D/`exit`, at sign-out, or when the service stops or starts.
- **Console record entry**: user, time, address, project, outcome (exit status, or refused with
  a reason), and for a run line its argument list. Kept `[console] keep_days` (default 90).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Every command listed by `rub --help` gives the same `--help` text in the console as
  on the host (a test runs each both ways and compares them).
- **SC-002**: Fifty crafted inputs never make the console's prompt start a program other than
  `rub`, and each is either refused before running or reaches `rub` as literal arguments (a unit
  test of the rules and a test through a real terminal that watches for any program started,
  including by line-editor keys).
- **SC-003**: 100% of console routes refuse non-owners, signed-out callers and foreign origins,
  including the WebSocket upgrade (tests).
- **SC-004**: An owner on a phone opens the console and changes a member setting in under one
  minute.
- **SC-005**: After N non-built-in lines, the console record holds exactly N entries with outcomes, no output,
  and no text of refused lines beyond a `rub` command name (test).
- **SC-006**: A revoked or ended sign-in closes its open console within 5 seconds, and a service
  start leaves no console from before it (tests).

## Assumptions

- ttyd and tmux stay the board's terminal (D-04), already required where the terminal is on.
- The board is reached only over loopback or a private address with sign-in (Principle VIII).
- **Commands that run other programs** (`up` runs members' start commands, `brief edit` opens the
  owner's editor, `member edit` stores a start command a later `up` runs) are allowed as
  the owner's own choice, exactly as on the host (Clarifications, Q1). The console is owner only
  and the owner can already open a full partner shell (007); refusing them would only make the
  console worse than the host's `rub` without making the host safer. They are recorded like every
  other command.
- **"The app"** in the request is the board installed to a home screen (010's installable board),
  which gets the console with the rest of the board. The Claude app is not in scope: a Claude
  session can already run `rub` through its own tools, under its own permission prompts.
- Arguments of a run line are recorded verbatim. No `rub` command takes a secret as an argument
  (passwords are read from a hidden prompt), so there is nothing to redact there. Refused lines
  keep no text (Clarifications, Q3).

## Out of Scope

- A general shell on the host, or any command other than `rub`.
- Running `rub` on another host.
- Scripting: multi-line input, loops, variables, aliases.
- Showing the console record on the board (it is listed with `rub console log`).
- Translating `rub`'s own output (Principle XI allows the CLI to stay English first).
