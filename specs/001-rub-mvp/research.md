# Phase 0 Research — 001-rub-mvp

Measured 2026-10-19 on Claude Code **2.1.303**, tmux 3.7c, macOS. Experiments ran in
a throwaway nested folder: a root CLAUDE.md, member A with its own CLAUDE.md, and
member B with only an AGENTS.md. Each used a `--settings` file Rubban-style.
Labels as in `docs/research.md`: MEASURED / INFERRED / GUESSED.

## Experiments

| # | Question | Result | Label |
|---|----------|--------|-------|
| E1 | Does `claudeMdExcludes` passed via `--settings` remove a parent CLAUDE.md from a nested member? | Yes. Without the exclude, member A saw both the parent and its own markers. With it, only its own. | MEASURED |
| E2 | Does a parent CLAUDE.md suppress a member's own AGENTS.md? | Yes. Member B (AGENTS.md only) saw **only the parent** marker. Excluding the parent made B's AGENTS.md load. | MEASURED |
| E3 | Do HTTP hooks fire for SessionStart? | **No.** A SessionStart `type:"http"` hook was never delivered, in `-p` or interactive mode. A SessionStart `type:"command"` hook was. | MEASURED |
| E4 | What identifies the session in payloads? | SessionStart and UserPromptSubmit carry `session_title` = the `--name` value. Every event carries `session_id`, `cwd` and `transcript_path`. SessionStart carries `source` (`startup`), `model` and `scratchpad_dir`. Stop carries `last_assistant_message`. | MEASURED |
| E5 | SessionEnd when the tmux session is killed? | Delivered (HTTP worked), `reason: "other"`. | MEASURED |
| E6 | Turn cost of a **hung** board endpoint (accepts the connection, never answers) on UserPromptSubmit and Stop, with timeout 2 s? | **+2.7 s** per turn (6.47 s vs 3.79 s baseline). That breaks SC-007 (≤ 1 s). A **refused** connection (port closed) added no measurable delay. | MEASURED |
| E7 | Does Arabic typed via `tmux send-keys -l` reach the session unchanged? | Yes. The UserPromptSubmit `prompt` was byte-identical to the sent string, and the session replied in Arabic. | MEASURED |
| E8 | First launch in a folder Claude Code hasn't trusted yet? | A **workspace trust dialog** appears inside the session. The default option is "No, exit". | MEASURED |
| E9 | Does `claude agents --json` show a named tmux-hosted session? | Yes: `name` = `--name`, `status` idle/busy, `pid`, `cwd`, `sessionId`. It isn't documented as a stable interface. | MEASURED (output); GUESSED (stability) |
| E10 | Do injected hooks coexist with user-level hooks? | The docs say hooks merge across layers ("all matching hooks run in parallel"). Not separately measured. | INFERRED |
| E11 | Does `claudeMdExcludes` cover a parent **CLAUDE.local.md**? | Yes. Excluding it removed only that file's content. | MEASURED |
| E12 | Is a parent **AGENTS.md** loaded when the member has its own CLAUDE.md? | No. Only the member's CLAUDE.md loaded. Whether `claudeMdExcludes` can remove a parent AGENTS.md is **not yet measured**. | MEASURED (load); GUESSED (exclude) |
| E13 | Do `@` imports in a parent CLAUDE.md load, and can they be excluded on their own? | Inconclusive: the imported file didn't load in `-p` mode even with no exclude. | GUESSED |
| E14 | Is there a documented sign-in check that doesn't touch credentials? | `claude auth status` prints JSON with `loggedIn`. Rubban reads only that boolean and discards everything else, because the output also holds account details. | MEASURED |
| E15 | Since when does Python have `uuid.uuid7()`? | The official docs say "Added in version 3.14" (docs.python.org/3/library/uuid.html, read 2026-10-19), and it runs on the installed 3.15. Confirms the ≥ 3.14 floor (D-06). | MEASURED (docs read + local run) |

## Decisions

### R1 — Isolation of inherited instructions
- **Decision**: For each member, Rubban generates a launch settings file in its
  own state folder and passes it with `--settings`. It holds
  `claudeMdExcludes` = the absolute paths of every scanned parent source the
  user left unticked. The init scan reports the E2 effect explicitly ("parent
  CLAUDE.md hides this member's AGENTS.md").
- **Rationale**: E1/E2. No file in the member or root is touched (Constitution II).
- **Alternatives**: `--bare` or `--safe-mode`, rejected because they also drop
  the member's own rules and hooks. Moving folders, rejected because it's a
  user-space change.

### R2 — State signals: async command hooks + a local forwarder (not HTTP hooks)
- **Decision**: Every Rubban hook is a `type:"command"`, `async: true` hook
  running `rub-hook`. That is a small stdlib-only entry point which reads the
  payload on stdin, wraps it with Rubban's own receive time, and sends it to
  the service over a Unix domain socket (owner-only permissions) with a short
  timeout. If the service is unreachable, it appends the envelope to a spool
  file the service replays on start. Events used:
  - SessionStart
  - UserPromptSubmit
  - Notification
  - PermissionRequest
  - Stop
  - StopFailure
  - SessionEnd
  - SubagentStart
  - SubagentStop
  - PreToolUse and PostToolUse (only `tool_name` kept)
  - PermissionDenied
  
  The last three show that a permission request was answered and work
  resumed, and keep long tool runs from looking stale.
- **Rationale**:
  - E3: SessionStart can't use HTTP.
  - E6: synchronous HTTP hooks stall turns when the board hangs.
  - `async` exists only for command hooks (docs/research.md §4.10). Async
    means a hook can never delay a turn (FR-044, SC-007).
  - The spool keeps events with their original times, so gaps are shown
    truthfully (Constitution V).
- **Alternatives**: HTTP hooks (E3, E6). Reading transcripts (unstable,
  Constitution VII).
- **Risk**: async hook ordering isn't guaranteed. The state engine orders by
  receive time per session and uses `prompt_id` where present.

### R3 — Session ↔ member mapping
- **Decision**: Rubban passes `--name <member>` and records, at launch, the
  tmux session it created. The first SessionStart whose `session_title` and
  `cwd` match binds that `session_id` to the member. Events for unknown
  session ids are kept but not shown.
- **Rationale**: E4. `--name` is also the messaging address (docs/research.md §1.2).

### R4 — Liveness reconciliation (beyond hooks)
- **Decision**: Every few seconds the service checks the Rubban-owned tmux
  sessions and panes. Is the pane process alive, and is `claude` in its
  process tree? Pane death means **Offline**, whatever the last hook said.
  `claude agents --json` is an **optional** extra signal: version-checked,
  isolated, and ignored if it fails to parse (Constitution VII).
- **Rationale**: Hooks can't report a crash (no SessionEnd on SIGKILL), and
  E9 isn't documented.

### R5 — Process host: tmux, default server, ownership tags
- **Decision**: Use the user's default tmux server, so plain `tmux attach`
  works (FR-017).
  - **Naming:** one tmux **session per member**, named
    `rub_<workspace>_<member>`. Window `claude` holds the agent, and one
    window per start command sits beside it. The lead is `rub_<workspace>_lead`.
  - **Ownership:** every Rubban session carries the tmux user option
    `@rubban_workspace=<workspace>` and `@rubban_member=<member>`. Stop and
    reconcile act only on sessions carrying the tags.
  - **Name clashes:** an existing untagged session with the same name is a
    clash. Rubban reports it and never adopts or kills it.
- **Alternatives**: a dedicated `tmux -L rubban` server. It is cleaner, but
  plain `tmux attach` wouldn't see Rubban's sessions, which breaks the
  maintainer's stated workflow.

### R6 — Trust dialog on first launch
- **Decision**: `rub up` never answers the trust dialog (Constitution IV).
  - **Detection:** the reconciler recognises it from the absence of
    SessionStart plus a pane-text check for the dialog. The pane check is
    optional and degrades to Unknown.
  - **Display:** the card shows "Waiting on me — folder trust needed".
  - **Warning:** `rub init` warns when a member has never been opened in
    Claude Code.
- **Rationale**: E8.

### R7 — Board composer delivery
- **Decision**: The composer delivers text into the member's `claude` window:
  - **Lock:** deliveries to one session are serialised by a lock.
  - **Guard:** the service re-reads the card state. If it is **Waiting on
    me**, or a PermissionRequest or permission Notification arrived after the
    last Stop, it refuses with an explanation.
  - **Paste:** the text goes in as one **bracketed paste** (`tmux load-buffer`
    + `paste-buffer -p`), never as keystrokes, so embedded newlines can't
    submit part way.
  - **Submit:** the guard is checked again, then exactly one `Enter` is sent.
  - **Attribution:** each composer entry is recorded with its user and outcome
    (FR-065).
- **Rationale**: E7 (Arabic arrives unchanged via tmux). The composer's own
  text box is native browser input, so RTL renders correctly while typing
  (FR-052).
- **Risk (GUESSED)**: a permission prompt appearing between the re-check and
  the Enter. Spike T013 measures how the Claude Code TUI treats a paste and an
  Enter while a permission dialog is open. If either could answer it, the
  composer ships **disabled** (decided at G002, maintainer told), and Remote
  Control remains the RTL input path (FR-052).

### R8 — Web terminal
- **Decision**: ttyd 1.7.7 (MIT) is started on demand per session.
  - **Command:** `ttyd -W -i <unix socket> tmux attach -t <session>`. The
    socket is owner-only.
  - **Proxying:** the service reverse-proxies HTTP **and** WebSocket to it
    after its own auth and authz check. ttyd is never reachable directly.
  - **Shutdown:** idle ttyd processes stop after a timeout.
  - **tmux window size:** set to `latest`, so a phone attach doesn't
    permanently shrink the desktop view.
- **Off by default**: `terminal.enabled = false` (Constitution VIII "off
  unless configured", FR-068).
- **Rationale**: D-04. Constitution VIII. ttyd serves its own xterm.js page,
  so the board embeds it at a proxied path and Rubban carries no terminal code.
- **Fallback**: a Python PTY bridge, only if proxying ttyd proves unworkable.

### R9 — Remote Control link
- **Decision**: Members start with `--remote-control <member>`. The session's
  link format is undocumented (docs/research.md §7.5), so the card shows a
  link only when one has actually been seen (a pane-text match, optional and
  isolated). Otherwise it links to the generic session list at claude.ai/code,
  labelled as such. Rubban never invents a per-session URL (FR-051).
- **Spike**: confirm whether and where the URL is printed in the pane.

### R10 — Lead session
- **Decision**: The lead runs in `<state>/workspaces/<ws>/lead/`, a
  Rubban-owned folder. Rubban writes that folder's `CLAUDE.md` with the roster
  (names, roles, paths) and how to use ListAgents / SendMessage /
  notify_when_idle. It starts with `--name lead` (members' names are their own;
  a member called "lead" is rejected at init) and `--remote-control`.
- **Rationale**: Constitution III. Any member's rules would load only if the
  user chose to (not in the MVP).

### R11 — Minimum Claude Code version
- **Decision**: Require **2.1.303**, the version every experiment above ran
  on. Lower it only after re-measuring (Constitution VII). The features used
  and their documented minimums are:

| Feature | Minimum |
|---|---|
| Cross-session messaging | 2.1.224 |
| `notify_when_idle` | 2.1.236 |
| AGENTS.md handling | 2.1.277 |
| `claudeMdExcludes`, async hooks, `--name`, `--remote-control`, `claude auth status` | verified on 2.1.303 |

The same rule applies to the other tools: minimums are the versions actually
tested — **tmux 3.7** (measured 3.7c) and **ttyd 1.7.7**. Python ≥ 3.14 is
measured (E15).

### R12 — Config, state and secrets locations
- **Decision**:
  - **Config** (TOML, user-editable): `platformdirs.user_config_dir("rubban")`,
    overridable with `RUBBAN_CONFIG_DIR`. It holds `rubban.toml` (service
    settings) and `workspaces/<name>.toml`.
  - **State** (SQLite, generated launch files, spool, sockets, logs):
    `platformdirs.user_state_dir("rubban")`, overridable with
    `RUBBAN_STATE_DIR`. Folders are created with owner-only permissions.
  - **Cookie signing key:** generated on first run into the state folder.
  - **`.env`:** none needed, so no `.env.example` (FR-006a). Example configs
    ship in `examples/`.
- **Rationale**: D-08, Constitution X.

### R13 — Password hashing and sessions
- **Decision**:
  - **Hashing:** Argon2id via `argon2-cffi`.
  - **Sessions:** server-side session rows with an opaque random cookie, set
    HttpOnly, SameSite=Strict, and Secure when the original scheme is HTTPS
    (FR-061, FR-066).
  - **Throttling:** per-username and per-client-address backoff on failed
    sign-ins.
  - **Extension point:** sign-in methods implement one `Authenticator`
    interface, and every request passes through one `authorize(user, action,
    target)` function (FR-064).

### R14 — i18n mechanics
- **Decision**:
  - **Catalogue:** `i18n/<locale>/<namespace>.json` at the repo root, loaded
    by react-i18next.
  - **Locale discovery:** the service discovers locale folders **at
    runtime** and serves the catalogue publicly (the login page needs it),
    so adding a locale needs a restart, not a rebuild. Direction
    comes from `Intl.Locale(...).getTextInfo()` with a catalogue `meta.dir`
    fallback, and there are no hard-coded language codes.
  - **Checks:** `scripts/check_i18n_parity.py` checks key parity. A lint rule
    forbids JSX string literals.
  - **CLI messages:** English, kept in `src/rubban/messages.py` (FR-074).

### R15 — Dependency versions (latest stable, read 2026-10-19 from PyPI, npm, Homebrew)

| Package | Version | Licence |
|---|---|---|
| typer | 0.27.3 | MIT |
| fastapi | 0.148.0 | MIT |
| uvicorn | 0.54.0 | BSD-3 |
| pydantic | 2.14.1 | MIT |
| argon2-cffi | 25.1.0 | MIT |
| tomli-w | 1.2.0 | MIT |
| platformdirs | 4.13.5 | MIT |
| httpx (proxy and tests) | 0.28.1 | BSD-3 |
| pytest | 9.1.1 | MIT |
| pytest-asyncio | 1.4.0 | Apache-2.0 |
| ruff | 0.17.1 | MIT |
| pyright | 1.1.414 | MIT |
| react / react-dom | 19.3.1 | MIT |
| vite | 8.3.4 | MIT |
| typescript | 7.0.2 | Apache-2.0 |
| i18next | 26.5.2 | MIT |
| react-i18next | 17.1.0 | MIT |
| vitest | 5.0.5 | MIT |
| @playwright/test | 1.64.1 | Apache-2.0 |
| @vitejs/plugin-react | 6.1.2 | MIT |
| eslint | 10.13.0 | MIT |
| ttyd (system) | 1.7.7 | MIT |
| gitleaks (system) | 8.30.1 | MIT |

All licences are compatible with an MIT or Apache-2.0 release.

## Open spikes (become early tasks)

1. **R7:** how the Claude Code TUI handles typed input while a permission
   dialog is open. **Blocks shipping the composer.**
2. **R9:** whether and where the Remote Control URL appears in the pane.
3. **E10:** measure that injected hooks run alongside a user-level hook.
4. **R8:** ttyd behind the FastAPI reverse proxy, covering the WebSocket
   upgrade, logout/reconnect, and unauthenticated access refused.
5. **E12/E13 + message-started turns:** can `claudeMdExcludes` remove a
   parent AGENTS.md or an imported file, and does a turn started by a
   cross-session message emit UserPromptSubmit? (task T017)
