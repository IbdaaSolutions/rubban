# Feature Specification: The rub console on the board

**Feature Branch**: `009-rub-console` (not created yet; this spec is written ahead)

**Created**: 2026-10-20

**Status**: Draft (future; not clarified, not planned)

**Input**: Maintainer, 2026-10-20: "you know in Rancher or Portainer there's a button that opens the
low level 'kubectl' command … I want something similar for the 'rub' command that opens a high
level terminal within the web interface or the app and be ready for rub commands."

## Context

Everything Rubban does is a `rub` command, and the board covers only part of it. Some things are
CLI only, for example member settings, scan roots (003), the lead's Remote Control setting and
`rub status --show-config`. Today the owner needs a terminal on the host for them. Rancher and
Portainer solve this with a button that opens a terminal already set up for `kubectl` (or a
container shell) inside the web page.

009 adds a **rub console**: a terminal on the board, opened from the header, that runs `rub`
commands and nothing else. It sits on the web terminal 001 already has (ttyd behind the
service's sign-in, research D-04). It is a *console for Rubban*, not a shell on the host.

Vocabulary is that of 001 to 004. New here:

- **Console**: the board terminal running Rubban's own command prompt, `rub>`. It is not a session
  terminal and not a system shell.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Run rub commands from the board (Priority: P1)

The owner presses **Console** in the header. A terminal opens over the board, in a drawer on a
wide screen or a full sheet on a phone, at a `rub>` prompt for the project being viewed (`-w` is
filled in). They type `status --show-config`, `member set web --remote-control on` or
`conv list`, and see the same output, colours and prompts (including the tick-box picker) as in a
terminal on the host. `help` and Tab completion list the commands. Closing the drawer leaves the
console running for a while, so reopening returns to the same screen.

**Why this priority**: it is the request. It also makes every CLI-only setting reachable from a
phone.

**Independent Test**: from a phone-width browser, open the console, run `status`, change a
member's setting and see it in `status --show-config`, without any other terminal.

**Acceptance Scenarios**:

1. **Given** the owner is signed in, **When** they press Console, **Then** a terminal opens at
   `rub>` for the project being viewed, within 2 seconds.
2. **Given** the console, **When** the owner types a `rub` subcommand with arguments, **Then** it
   runs as `rub <args>` with the project filled in, and its output streams live.
3. **Given** a command that asks questions (the init picker, a confirmation), **When** it runs,
   **Then** it works with keys exactly as on the host.
4. **Given** the console is closed and reopened within the idle limit, **When** it reopens,
   **Then** the same console is shown.

---

### User Story 2 - Only rub, never a shell (Priority: P1)

Anything that is not a `rub` command is refused: `ls`, `bash`, `sudo`, pipes, `;`, `&&`,
redirection, `$(…)`, backticks and environment assignments. The console never starts a shell,
and arguments are never passed through one. Commands that would leave the console are refused
or handled: `attach` opens that session's own board terminal instead, and `serve` and `down` of
the service hosting the console ask first and say what will happen.

Some `rub` commands still run other programs. `rub up` runs each member's configured
`start_command`. `rub brief edit` opens `$VISUAL` or `$EDITOR`. `rub member set --start-command`
can plant a command that a later `rub up` runs. So the console is not a safe sandbox even without
a shell. [NEEDS CLARIFICATION: should the console refuse these commands, ask for confirmation
first, or accept them as the owner's risk? Principle VIII treats a web terminal as full shell
access.]

**Why this priority**: a terminal on the host reachable from a browser is the most powerful thing
the board could have. It must be no more than Rubban itself.

**Independent Test**: fifty crafted inputs (shell syntax, escapes, control characters, very long
lines, a `rub` argument containing `;rm`) are refused or passed to `rub` as one literal argument.
No process other than `rub` is ever started (checked with a process audit in the test).

**Acceptance Scenarios**:

1. **Given** the console, **When** the owner types `ls` or `bash`, **Then** it is refused with
   "Only rub commands run here".
2. **Given** `member set web --role "a; rm -rf ~"`, **When** it runs, **Then** the role is that
   literal text, and nothing else runs.
3. **Given** Ctrl-C during a command, **When** pressed, **Then** that command is interrupted and
   the console returns to `rub>`. Ctrl-D closes the console, never dropping to a shell.

---

### User Story 3 - Owner only, recorded (Priority: P1)

Only the owner sees the Console button and can reach its routes. Every command run there is
recorded with who ran it, when, from which address and its exit status, but never its output.
The owner can turn the console off for the whole service.

**Why this priority**: the console can change everything Rubban manages.

**Independent Test**: a non-owner and a signed-out caller are refused on the page, the HTTP route
and the WebSocket upgrade. After three commands, the record lists exactly three, with exit codes.

**Acceptance Scenarios**:

1. **Given** a non-owner, **When** they open the console's address or its WebSocket, **Then**
   they are refused and learn nothing about it.
2. **Given** `[console] enabled = false`, **When** anyone opens it, **Then** it is refused, and
   the button is not shown.
3. **Given** a session revoked or signed out elsewhere, **When** the console is open, **Then** it
   closes within 5 seconds.

---

### User Story 4 - From the Claude app (Priority: P3)

[NEEDS CLARIFICATION: "or the app". If "the app" means a future Rubban phone app, the console
comes with the board inside it. If it means the Claude app, a Claude session can already run
`rub` through its own Bash tool, under its own permission prompts, but that is a Claude session,
not this console. Confirm which one is meant.]

---

### Edge Cases

- Two consoles open at once (desktop and phone): each is its own, and both are recorded.
- A command that runs for a long time (`up` of a large project): output keeps streaming; the idle
  limit counts from the last output or key, not from the command start.
- A non-UTF-8 or right-to-left argument (an Arabic role): passed through as typed. The terminal
  stays left-to-right and untranslated (Principle XI), and the drawer's controls are translated.
- The service restarts while the console is open: the console says it lost the connection and
  offers to reopen. It never replays commands.
- A phone keyboard without Tab, arrows or Ctrl: a key bar above the keyboard offers them.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The console MUST run a Rubban-owned prompt program (`rub console`), never a system
  shell, under the service's user, in the terminal 001 uses (ttyd on an owner-only Unix socket,
  behind the service's sign-in for HTTP and the WebSocket upgrade).
- **FR-002**: Each line MUST be split with shell-like quoting rules (quotes and escapes only) into
  an argument list and run as `rub <args>` through the CLI's own entry point. Any shell operator,
  substitution, redirection, or environment assignment MUST be refused before running. Arguments
  are passed as a list, never through a shell.
- **FR-003**: Owner only, on every route (Constitution VIII). Revocation or sign-out MUST close
  open consoles.
- **FR-004**: `[console] enabled` (default **off**, like the terminal and the composer), with an
  idle limit (default 15 minutes, as `[terminal]`).
- **FR-005**: Every command MUST be recorded (user, time, address, project, argument list, exit
  status) in the state database, never its output, and follow a retention limit. [NEEDS
  CLARIFICATION: keep arguments verbatim, or redact values of named options such as `--role`?]
- **FR-006**: `attach` MUST open the named session's board terminal instead of attaching inside the
  console. Commands that stop the service hosting the console MUST say so and ask first.
- **FR-007**: Help and Tab completion MUST come from the CLI's own command definitions, so they
  never drift from `rub --help`.
- **FR-008**: The drawer's controls and messages are in every locale (Principle XI). The terminal
  text itself stays left-to-right and untranslated. It works at phone width with a key bar
  (Principle XII).

### Key Entities

- **Console session**: owner, opened at, address, project, last activity. In memory while open.
- **Console command record**: who, when, from where, project, arguments, exit status.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Every command in `rub --help` runs from the console with the same output as on the
  host (a test runs each command's `--help` both ways and compares them).
- **SC-002**: Fifty crafted inputs never start a process other than `rub`.
- **SC-003**: Every console route refuses non-owners and signed-out callers, including the
  WebSocket upgrade (tests).
- **SC-004**: An owner on a phone changes a member setting through the console in under one
  minute.

## Assumptions

- ttyd stays the board's terminal (D-04), already installed where the terminal is turned on.
- The board is reached only over loopback or a private address with sign-in (Principle VIII).

## Out of Scope

- A general shell on the host, or any command other than `rub`.
- Running `rub` on another host.
- Scripting: multi-line input, loops, variables.
