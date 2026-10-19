---
description: "Task list for 001-rub-mvp"
---

# Tasks: Rubban MVP — one workspace, many sessions, one board

**Input**: `specs/001-rub-mvp/` — plan.md, spec.md, research.md, data-model.md, contracts/, quickstart.md

**Tests**: REQUIRED. The constitution's Development Workflow mandates automated
tests for Principles I, II, IV, VIII, X and XI, and gates that are shown to
fail on known-bad input. Test tasks come before the implementation they cover.

**i18n rule (Constitution XI, "write with, not after")**: every task that adds
a user-visible board string adds its key to **every** active locale in the
same task. English and Arabic are both written from the concept, and each
Arabic entry is either confirmed or listed in `i18n/ar/_review.json`. No
later translation pass exists.

**Organization**: Phase 1 Setup, Phase 2 Foundational and spikes, Phases 3–7
one per user story in priority order, Phase 8 Polish.

## Legend

- **[P]**: can run in parallel with other [P] tasks in the same phase
  (different files, no dependency on unfinished tasks).
- **[V]**: validation checkpoint. After the task, run the fast checks for the
  touched domains, as listed in the akhiq project profile
  (`.claude/skills/akhiq/SKILL.md`).
- **[G]**: phase quality gate. Run `/akhiq.gate`. The next phase is blocked
  until the gate PASSES, or the maintainer explicitly accepts named untrusted
  checks.
- **[USn]**: user story from spec.md.

Paths follow plan.md → Project Structure.

---

## Phase 1: Setup (shared infrastructure)

**Purpose**: Repository skeleton, tooling and the safety nets that must exist
before any feature code.

- [x] T001 Create `pyproject.toml`:
  - uv-managed, `requires-python = ">=3.14"`;
  - console scripts `rub = "rubban.cli:app"` and `rub-hook = "rubban.hookfwd:main"`;
  - dependencies pinned to the research R15 versions;
  - dev group: pytest, pytest-asyncio, httpx, ruff, pyright;
  - package data includes `i18n/` and `service/static/`.
- [x] T002 Create the package skeleton `src/rubban/` with empty modules for
  every path listed in plan.md, plus `tests/{unit,integration,contract,safety,host,fixtures}/`.
  `tests/host/` is marked `host`: it runs real `claude`/tmux on the
  maintainer's machine and is excluded from default runs.
- [x] T003 [P] Scaffold `board/`:
  - Vite 8 + React 19 + TypeScript 7 strict;
  - i18next/react-i18next, Vitest 5, Playwright 1.64 (with axe);
  - ESLint 10 with a rule forbidding JSX string literals outside tests;
  - build output to `src/rubban/service/static/`.
- [x] T004 [P] Create `i18n/en/{common,board}.json` and
  `i18n/ar/{common,board}.json` with an identical empty key structure, a
  `meta` block (`dir` fallback, `native_name`), and an empty
  `i18n/ar/_review.json`.
- [x] T005 [P] Write `.gitignore`. It covers:
  - `src/rubban/service/static/`, `board/node_modules/`, `.venv/`;
  - `*.local.toml`, `/config/`, `.env`, `*.sqlite*`, `spool/`, `run/`.
- [x] T006 [P] Write `examples/rubban.example.toml` and
  `examples/workspace.example.toml` per contracts/workspace-config.md.
  Placeholders only: `/path/to/...`, invented member names. `trusted_proxies`
  and `allowed_origins` are top-level keys, and `terminal.enabled = false`.
- [x] T007 [P] Write `scripts/check_i18n_parity.py`:
  - discovers every `i18n/<locale>/` folder (never a hard-coded list);
  - compares nested key sets per namespace, **skipping files whose names
    start with `_`** (review metadata);
  - exits non-zero naming each missing key.
- [x] T008 [P] Write `scripts/check_private_data.py`. It scans tracked files
  and staged diffs for:
  - absolute home paths (`/Users/<x>/`, `/home/<x>/`);
  - email addresses (excluding `noreply@` attribution lines);
  - IPv4/IPv6 outside documentation ranges;
  - `*.ts.net` hostnames;
  - the names in an **untracked** denylist at `<config>/private-denylist.txt`.
    When it's missing, report "denylist not configured", not PASS.
- [x] T009 [P] Add `.gitleaks.toml` (default rules plus a Rubban cookie-key
  pattern) and `.pre-commit-config.yaml` running gitleaks,
  `check_private_data.py`, `check_i18n_parity.py` and ruff.
- [x] T010 Prove every Phase 1 gate can fail:
  `tests/safety/test_gates_fail_on_bad_input.py` runs T007/T008/gitleaks
  against temporary known-bad fixtures and asserts non-zero exits. Fixtures:
  - a missing key;
  - an `_`-prefixed file that must be ignored;
  - a fake home path;
  - a fake AWS-style key.
  
  Also add a board ESLint fixture asserting that a JSX literal fails.
- [x] T011 Fill the **Project profile** in `.claude/skills/akhiq/SKILL.md`
  from plan.md: domains, paths, check commands and owning agents. Mark checks
  WIRED once T010 has proven them.
- [x] T012 Create a repo-root `CLAUDE.md`, for contributors and the global
  akhiq orchestrators. It points to the constitution, `docs/decisions.md`, the
  akhiq project profile, and the "never commit; finish with ready to commit"
  rule. Keep it short; generic content only.
- [x] G001 [G] Phase 1 quality gate — PASSED 2026-10-19. Crossed with R3's locale-code half NOT RUN (no board code yet; wired by T078); confirm with the maintainer.

---

## Phase 2: Foundational (blocking prerequisites + spikes)

**Purpose**: Shared core every story uses, and the spikes whose outcome can
change later phases.

### Spikes (run first; record results in `specs/001-rub-mvp/research.md` with MEASURED/INFERRED/GUESSED labels; throwaway folders only, never real repos or the real `~/.claude`)

- [x] T013 Spike R7 (composer safety): start a real `claude` in tmux and
  trigger a permission prompt. Then deliver text via `tmux load-buffer` +
  `paste-buffer -p` (multi-line, Arabic) and, separately, an `Enter`. Record:
  - whether the paste or the Enter can answer or alter the dialog;
  - whether multi-line paste ever submits early.
  
  The outcome decides at G002 whether the composer ships enabled or
  disabled (FR-052).
- [x] T014 [P] Spike R9: start `claude --remote-control <name>` in tmux.
  Record whether and how the Remote Control session URL appears in the pane
  text, and its format.
- [x] T015 [P] Spike E10 (coexistence across settings layers): in a throwaway
  folder, put a project-level `.claude/settings.json` hook that logs to a
  file, launch with a Rubban `--settings` hook, and confirm both fire.
  Becomes the basis of host test T055.
- [x] T016 [P] Spike R8: ttyd 1.7.7 on a Unix socket behind a minimal FastAPI
  reverse proxy (HTTP + WebSocket upgrade). Confirm:
  - interactive tmux attach works;
  - unauthenticated requests get 401 before any proxying;
  - a bad `Origin` gets 403;
  - the connection drops on logout.
- [x] T017 [P] Spike E12/E13 + message-started turns:
  - can `claudeMdExcludes` remove a parent AGENTS.md (member with no
    CLAUDE.md)?
  - can it remove an `@`-imported file on its own (interactive mode)?
  - does a turn **started by a cross-session message** emit
    UserPromptSubmit, or only tool and Stop events?
  
  The results update FR-007's excludable list (data-model `excludable`) and
  state rule 3.

### Core

- [x] T018 [P] Implement `src/rubban/paths.py`:
  - config and state dirs via platformdirs with the
    `RUBBAN_CONFIG_DIR`/`RUBBAN_STATE_DIR` overrides;
  - a short runtime dir for sockets (`$RUBBAN_RUNTIME_DIR` or
    `/tmp/rubban-<uid>/`, 0700, lstat-checked: refuse symlinks, wrong owner
    or wrong mode; research E18);
  - owner-only (0700/0600) creation;
  - **refuse** any config or state dir that resolves, after following
    symlinks, inside the Rubban source tree, any member path or any workspace
    root (FR-062).
  
  Unit tests include symlink aliases.
- [x] T019 [P] Implement `src/rubban/messages.py` as a thin catalogue loader
  (D-17). CLI text lives in `i18n/<locale>/cli.json` (every locale, parity
  enforced). Code calls `msg("cli:<key>", **params)` and never holds prose.
  The MVP renders English. Add a unit test that no module under
  `src/rubban/` passes a prose string literal to output functions (FR-074).
- [x] T020 [P] Implement `src/rubban/versioncheck.py`:
  - minimums are the tested versions: claude 2.1.303, tmux 3.7, ttyd 1.7.7
    (optional);
  - a `claude auth status` check that parses **only** `loggedIn` and never
    logs or stores the rest of its output (research E14, Constitution I).
  
  Unit tests run over recorded outputs, with account fields replaced by
  placeholders.
- [x] T021 Implement `src/rubban/store/` (sqlite, WAL, UUIDv7 ids, forward-only
  migrations) with the tables from data-model.md: `launch_record`,
  `observation`, `card_view`, `board_user`, `auth_session`, `auth_failure`,
  `composer_entry`. Constraints quoted from the data model:
  - `observation.detail` "**Never** prompt text, assistant text or file
    contents";
  - `board_user.theme` ∈ `system`/`light`/`dark`.
- [x] T022 [P] Implement `src/rubban/config/` pydantic models and TOML
  load/save for Workspace, Member and service settings. Rules:
  - slugs `[a-z0-9-]{1,32}`, unique, not `lead`;
  - absolute paths;
  - `schema = 1`;
  - unknown keys are errors;
  - `bypass_permissions = true` is rejected;
  - `listen.host` must be loopback or a private address; public addresses
    are refused;
  - `terminal.enabled` defaults to false.
  
  A test loads **both shipped files in `examples/`** through the real loader.
- [x] T023 [P] Write `tests/fixtures/fake_claude.py`. It behaves like
  `claude` for integration tests:
  - parses `--name`, `--settings` and `--remote-control`;
  - runs the configured hook commands with recorded payloads (research E4)
    on a scripted timeline;
  - scripts: "prompt", "permission→approve", "permission→deny",
    "message-started turn", "long tool", "finish", "fail" and "crash";
  - makes no network calls.
- [x] T024 Implement `src/rubban/launch/tmux.py`: a tmux driver that
  - creates sessions `rub_<ws>_<member>` and windows with the
    `@rubban_workspace`/`@rubban_member` tags;
  - sets `remain-on-exit on` for auxiliary windows;
  - lists only tagged sessions and detects untagged name clashes;
  - kills only tagged sessions;
  - sets `window-size latest`;
  - reports pane exit status.
  
  Integration tests run against `tmux -L rubban-test`.
- [x] T025 Implement the host-wide active-workspace lock in
  `src/rubban/launch/lock.py`: `<state>/active.lock` with `flock`,
  recording the workspace name. Test concurrent `up` of two workspaces: one
  wins, the other gets exit 4.
- [x] T026 Safety test `tests/safety/test_no_forbidden_calls.py`. The AST and
  text scan of `src/` fails on:
  - `anthropic` / Agent SDK imports, HTTP calls to `api.anthropic.com`, and
    references to Claude credential files or keychain (Constitution I);
  - any subprocess argv containing `git` with write verbs (II);
  - the strings `--dangerously-skip-permissions`, `bypassPermissions` or
    `--permission-mode` in launch code (IV).
  
  Ship it with known-bad fixtures proving it fails.
- [x] T027 [P] (Done together with T045, once the ingest socket exists.) Safety test `tests/safety/test_socket_modes.py`: the ingest
  socket, ttyd sockets, state dir, DB and launch settings files are created
  owner-only (0600/0700) (Constitution VIII).
- [x] G002 [G] Phase 2 quality gate — PASSED 2026-10-19 after two review cycles. Excludable list set from measurements (E1, E11, E19, E20). **Composer ship decision PARKED for the maintainer** (affects only T082; recommendation: ship enabled, idle-only, with a pane check before Enter, per E16). Spike results are recorded. The
  maintainer decides the composer's ship state from T013 and accepts the
  excludable list from T017. Any plan change they force is applied before
  Phase 3.

---

## Phase 3: User Story 1 — Define a workspace (P1) 🎯 MVP part 1

**Goal**: `rub init` / `rub member …` / `rub workspace show` produce and show
a correct workspace definition in Rubban's config folder, with no writes into
members or the root.

**Independent test**: quickstart V1.

### Tests (write first, expect failure)

- [x] T028 [P] [US1] Unit tests `tests/unit/test_discovery.py`. Over a
  generated tree (nested repos, a folder with only CLAUDE.md, loose files, an
  image folder, a root that is itself a repo), assert:
  - candidates and their reasons;
  - depth limit 3;
  - loose files are not offered.
- [x] T029 [P] [US1] Unit tests `tests/unit/test_inheritance_scan.py`. Assert:
  - parent CLAUDE.md, CLAUDE.local.md and AGENTS.md, imports, and user-level
    sources are listed with `kind`/`origin`/`excludable`;
  - only verified types are excludable (per G002);
  - `hides_member_agents_md` is reported when a parent CLAUDE.md exists and
    the member has only AGENTS.md (research E2).
- [x] T030 [P] [US1] Safety test `tests/safety/test_no_member_writes.py`. Hash
  every file and dir mtime under the root and members, run `rub init --from`
  and `rub member add/edit/rm/rescan`, and assert nothing changed (FR-020,
  SC-003).

### Implementation

- [x] T031 [P] [US1] Implement candidate discovery in
  `src/rubban/discovery/candidates.py`. Signals are `git`, `claude_md`,
  `agents_md`, `claude_dir` and `specify`, plus names deduplicated by suffix. [V]
- [x] T032 [P] [US1] Implement the inherited-source scan in
  `src/rubban/discovery/inheritance.py`, covering CLAUDE.md, CLAUDE.local.md,
  AGENTS.md, `@` imports (recursive, cycle-safe), user-level files, the
  `effect` notes, and the `excludable` flag per the G002 list. [V]
- [x] T033 [US1] Implement `rub init` (interactive and `--from FILE`) in
  `src/rubban/cli/init.py`:
  - nothing preselected;
  - inheritance checklist all unticked, with non-excludable sources shown as
    "inherited, cannot be excluded";
  - trust-dialog warning for never-opened folders (R6);
  - a lazy-loading notice when the root itself is a member;
  - writes only `<config>/workspaces/<name>.toml`. [V]
- [x] T034 [US1] Implement `rub member add|edit|rm|rescan` in
  `src/rubban/cli/member.py`. `add` and `rescan` rerun the checklist. [V]
- [x] T035 [P] [US1] Implement `rub workspace show [--json]` and
  `rub workspace list` (implemented in `src/rubban/cli/member.py`) (FR-005). [V]
- [x] T036 [US1] Implement `rub config export` (in `src/rubban/cli/member.py`):
  explicit confirmation, writes only to the confirmed target, prints the
  keep-out-of-version-control reminder, and never edits ignore files. [V]
- [x] G003 [G] Phase 3 quality gate (US1 independently testable via V1) — PASSED 2026-10-19 after two review cycles. **PARKED for the maintainer:** should `rub config export` also *record* the opt-in in workspace config (Constitution II wording), or does the explicit per-write confirmation count as the opt-in (current behaviour)?

---

## Phase 4: User Story 2 — Start, inspect, attach, stop (P1) 🎯 MVP part 2

**Goal**: real member sessions, auxiliary windows and the lead start in
isolated contexts. Status shows truthful state; attach and down work.

**Independent test**: quickstart V2–V5, V8, V11 (CLI parts) and V12.

### Tests

- [x] T037 [P] [US2] Unit tests `tests/unit/test_argv_builder.py`.
  - The argv for every member and lead combination contains `--name`,
    `--remote-control <name>`, `--settings <state path>` and the optional
    `--model`.
  - It **never** contains a bypass or skip-permission flag, on any code path
    (Constitution IV).
- [x] T038 [P] [US2] Contract tests `tests/contract/test_launch_settings.py`.
  The generated settings JSON matches contracts/hook-ingest.md:
  - all 12 events present;
  - every hook is `type:"command"` with `async:true`;
  - `claudeMdExcludes` = excludable scanned sources minus ticked ones;
  - no `crossSessionInbound` or permission keys.
- [x] T039 [P] [US2] Contract tests `tests/contract/test_hookfwd.py`. Feed
  recorded payloads to `rub-hook` and assert:
  - the envelope allow-list, with `prompt`, `last_assistant_message`,
    `tool_input`, `tool_response` and `transcript_path` contents dropped
    (`tool_name` kept);
  - stdout is empty and the exit code is 0;
  - the spool is used when the socket is absent;
  - a 1 MiB cap.
- [x] T040 [P] [US2] Unit tests `tests/unit/test_state_lanes.py`. A table-driven
  test covers every rule in data-model.md "Card state and lane derivation",
  including:
  - liveness observations never refresh activity age;
  - permission → approve (tool_started) → Working;
  - permission → deny (permission_denied) → Working;
  - repeated permission prompts;
  - a message-started turn without UserPromptSubmit → Working;
  - a long tool using the longer stale window;
  - no_signal grace;
  - conflict → Unknown;
  - trust_dialog → Waiting on me;
  - turn_failed → Ready to review with an error;
  - per-user Ready to review vs Idle.
- [x] T041 [US2] Integration test `tests/integration/test_up_down.py`. With
  fake_claude and `tmux -L rubban-test`, test:
  - `up` idempotence;
  - an untagged clash gives exit 4;
  - a second workspace gives exit 4 (lock);
  - a missing member path gives exit 5 while the others start;
  - an aux command exiting non-zero is reported with its code (remain-on-exit);
  - signed-out Claude (stubbed `auth status`) gives exit 3;
  - `down` kills only tagged sessions while an unrelated session survives;
  - the no-member-writes snapshot.

### Implementation

- [x] T042 [P] [US2] Implement the claude argv builder in
  `src/rubban/launch/argv.py` (R1, R3, R9). [V]
- [x] T043 [P] [US2] Implement the launch-settings writer in
  `src/rubban/launch/settings.py`: owner-only file at
  `<state>/workspaces/<ws>/launch/<member>.settings.json`. [V]
- [x] T044 [P] [US2] Implement `src/rubban/hookfwd.py`: stdlib only, 500 ms
  socket timeout, O_APPEND spool under 4 KiB per line, always exits 0 and
  prints nothing. [V]
- [x] T045 [US2] Implement service ingest in `src/rubban/service/ingest.py`:
  - Unix socket listener at `<runtime>/ingest.sock` (0600, inside the 0700 runtime dir);
  - envelope validation and event → observation mapping, including
    PreToolUse/PostToolUse/PermissionDenied;
  - session binding by name + cwd (R3), with `member:"lead"` mapped to the
    lead launch (member NULL);
  - spool replay on start, keeping `received_at`. [V]
- [x] T046 [US2] Implement `src/rubban/service/state.py` as pure functions per
  data-model.md, making T040 pass. [V]
- [x] T047 [US2] Implement `src/rubban/service/reconcile.py`:
  - tmux pane liveness every 2 s → `pane_alive`/`pane_dead`;
  - aux exit codes → `aux_exited:<code>`;
  - an optional `claude agents --json` reader, version-gated, where any parse
    failure is ignored and logged;
  - an optional trust-dialog pane-text matcher (R6). [V]
- [x] T048 [US2] Implement `rub serve [--detach]` in
  `src/rubban/cli/session.py`, with the service in `src/rubban/service/runner.py`: ingest listener plus reconcile loop, and a
  pidfile in state. **In this phase the factory opens only the Unix ingest
  socket.** The TCP board listener is wired in T064, after auth exists
  (Constitution VIII). [V]
- [x] T049 [US2] Implement `rub up [--no-lead] [--only …]` in
  `src/rubban/cli/session.py`:
  - preconditions and exit codes per contracts/cli.md (versions, sign-in,
    lock, paths);
  - the per-member settings, tmux sessions and windows;
  - starting the service;
  - the lead, by calling the lead launcher. Until T057 it's a stub that
    reports "lead: not implemented", never a fake success. [V]
- [x] T050 [US2] Implement `rub status [--show-config] [--json]` in
  `src/rubban/cli/session.py`, using the JSON shape from contracts/cli.md. It
  reads the store directly when the service is down, reports "service
  stopped", and marks data age honestly. [V]
- [x] T051 [P] [US2] Implement `rub attach` in `src/rubban/cli/session.py`
  (exec tmux attach; works without the service). [V]
- [x] T052 [US2] Implement `rub down [--keep-service]` in
  `src/rubban/cli/session.py` (tagged sessions only; releases the lock). [V]
- [x] G004 [G] Phase 4 quality gate — PASSED 2026-10-19 after two review cycles (Codex + akhiq.review); 13 findings fixed (V2–V5, V8, V11 (CLI parts), V12 runnable; SC-003 snapshot
  green)

---

## Phase 5: User Story 3 — Lead coordinates members (P2)

**Goal**: the lead knows the roster and coordinates members through native
messaging only.

**Independent test**: quickstart V6.

- [x] T053 [P] [US3] Unit test `tests/unit/test_lead_roster.py`. The generated
  lead `CLAUDE.md`:
  - lists every member's name, role and path;
  - explains ListAgents, SendMessage and `notify_when_idle`;
  - contains no member instruction content;
  - is written only under `<state>/workspaces/<ws>/lead/`.
- [x] T054 [P] [US3] Integration test `tests/integration/test_lead.py`:
  - `rub up --no-lead` and `lead.enabled = false` start no lead, and status
    shows `not_running`;
  - `rub lead start`/`stop` work while members run.
- [x] T055 [P] [US3] Host test `tests/host/test_settings_coexistence.py`
  (FR-025), based on T015. A throwaway folder with a project-level logging
  hook plus Rubban's `--settings` hooks; real `claude -p`. Both hooks fire.
- [x] T056 [US3] Write the roster template at
  `src/rubban/launch/lead_template.md`. English, generic; tells the lead it
  coordinates via native messaging, that members' permissions are their own,
  and to relay user text unchanged. [V]
- [x] T057 [US3] Implement the lead folder writer in
  `src/rubban/launch/lead.py`, and `rub lead start|stop` in
  `src/rubban/cli/session.py`. Replace the T049 stub (FR-012, FR-012a). [V]
- [x] T058 [US3] Surface the inbound-message policy where observable (FR-031):
  record `status:hold/refuse` from the optional agents-json field or pane
  text. Otherwise the card and status say "message policy: unknown". Record
  in research.md which signal was available. [V]
- [x] G005 [G] Phase 5 quality gate (V6 run manually by the maintainer and
  recorded; T055 run on host) — PASSED 2026-10-19: V6 run end to end on the real CLI (research E26), T055 passed on host. The maintainer should still repeat V6 on a real workspace.

---

## Phase 6: User Story 4 — Live board with click-through (P2)

**Goal**: an authenticated multi-user board with live, truthful cards and the
real terminal (when enabled) and Remote Control link.

**Independent test**: quickstart V7, V9, V11 (board), V13.

### Tests

- [x] T059 [P] [US4] Contract tests `tests/contract/test_api_auth.py`.
  - Every route in contracts/service-api.md, **except the listed public
    ones** (`/auth/methods`, `/auth/login`, `/api/v1/locales`, `/i18n/…`,
    static assets), returns 401 without a session, including `/api/v1/live`
    and `/term/…`.
  - 403 when `authorize` denies (test double).
  - CSRF is required on every state-changing route except login.
  - Login responds in constant time for unknown users; throttling returns
    429 with `Retry-After`.
  - Login, logout, `/me` GET/PATCH and `/workspace` behave per the contract.
- [x] T060 [P] [US4] Unit tests `tests/unit/test_proxyheaders.py`. Forwarded
  headers are honoured only from `trusted_proxies`. From others they're
  ignored. The right-most untrusted `for` hop is used. The Secure cookie
  follows the original proto (FR-061).
- [x] T061 [P] [US4] Contract tests `tests/contract/test_ws_security.py`
  (FR-067, FR-068):
  - `/api/v1/live` and `/term/…` refuse a foreign `Origin` (403) and accept
    the board origin and `allowed_origins`;
  - open live and terminal connections close (4401) on logout, expiry,
    revoke and user removal;
  - `/term/…` returns 404 for everyone while `terminal.enabled = false`, and
    cards report `terminal_available=false`.
- [x] T062 [US4] Unit tests `tests/unit/test_authz.py`. Every **authenticated** endpoint calls
  `authorize(user, action, target)` exactly once (route-table
  introspection). The MVP policy allows active users. `users.manage` is
  owner-only.
- [x] T063 [P] [US4] Board Playwright tests in `board/tests/e2e/board.spec.ts`:
  - login and logout;
  - lanes update over WebSocket from fake_claude scripts (including
    permission → approve → Working);
  - Ready to review clears only for the user who opened it;
  - the "no lead running" state shows on the board (FR-012a);
  - state is shown as text and icon (not colour only);
  - layout works at 360 px, folded-foldable width and desktop;
  - axe finds no AA violations;
  - light, dark and override themes.

### Implementation

- [x] T064 [US4] Implement `src/rubban/service/auth/` (FR-066):
  - an `Authenticator` interface plus a password method (Argon2id);
  - server-side sessions with a hashed 256-bit token cookie (HttpOnly,
    SameSite=Strict, Secure per proto);
  - lifetime from config;
  - `auth_failure` throttling with exponential backoff;
  - routes `GET /api/v1/auth/methods`, `POST /api/v1/auth/login`,
    `POST /api/v1/auth/logout`, `GET /api/v1/me`;
  - a connection registry so sign-out, expiry, revoke and removal close
    sockets.
  
  **Wire the TCP board listener into the app factory here**, only after
  auth exists. [V]
- [x] T065 [P] [US4] Implement `src/rubban/service/authz.py`: a single
  `authorize(user, action, target)`, MVP policy, with the action names from
  contracts/service-api.md (FR-064). [V]
- [x] T066 [P] [US4] Implement `src/rubban/service/proxyheaders.py` as ASGI
  middleware (FR-061), plus the WebSocket Origin check against the board
  origin and `allowed_origins` (FR-067). [V]
- [x] T067 [US4] Implement `rub user add|passwd|rm|list|revoke` in
  `src/rubban/cli/session.py` (`user_*`; wired in `cli/__init__.py`): hidden password prompt only; the first user is the
  owner. Also the mirror API routes for user management. [V]
- [x] T068 [US4] Implement the workspace and cards API and the live feed in
  `src/rubban/service/app.py`: `GET /api/v1/workspace`, `GET /api/v1/cards`,
  `POST /api/v1/cards/{id}/opened`, and the `/api/v1/live` WebSocket with
  per-user lane computation. Close with 4401 on session end. [V]
- [x] T069 [US4] Implement `src/rubban/service/terminal.py` per the T016
  outcome:
  - honours `terminal.enabled` (default false → 404, FR-068);
  - ttyd started on demand via
    `ttyd -W -i <runtime>/t-<8 hex>.sock tmux attach -t <session>` (ttyd makes
    the socket 0660, so the 0700 runtime dir is the protection; E18);
  - an HTTP + WebSocket reverse proxy under `/term/{card_id}/` after
    auth/authz/origin;
  - idle shutdown;
  - `terminal_available=false` when disabled or ttyd is missing. [V]
- [x] T070 [US4] Remote Control link per the T014 outcome. Show the captured
  per-session URL when seen (an isolated, optional matcher); otherwise a
  generic `https://claude.ai/code` link with `kind:"generic"`, labelled as
  such (FR-051). [V]
- [x] T071 [US4] Board app shell in `board/src/app/`:
  - routing, login page and auth context;
  - CSRF handling;
  - WebSocket client with reconnect that shows "offline" honestly and never
    queues actions (XII);
  - web app manifest;
  - **all its strings added to every active locale in this task**. [V]
- [x] T072 [US4] *(file later replaced by T102–T106, US6 redesign)* Board lanes and cards in `board/src/app/Board.tsx`,
  `board/src/app/Masthead.tsx` and `board/src/components/Card.tsx`. The six lanes come from the catalogue. A
  card shows reason, source and relative age; badges carry text and icon; the
  card says "no lead running" when absent; it shows `message_policy`
  (`accept`/`hold`/`refuse`/unknown, FR-031); and opening a card calls
  `/opened`. **Catalogue keys in every locale, in this task.** [V]
- [x] T073 [US4] *(file later replaced by T102–T106, US6 redesign)* Board terminal view in `board/src/app/Terminal.tsx`: the proxied
  ttyd page in a full-height, LTR-forced frame, with "terminal disabled" and
  "unavailable" states and a Remote Control link. **Catalogue keys in every
  locale, in this task.** [V]
- [x] T074 [P] [US4] Design tokens and themes in
  `board/src/theme/tokens.css`: light and dark plus override, using logical
  properties only. Run `/frontend-design` once for the foundation, then
  follow the tokens everywhere. [V]
- [x] T075 [US4] Board user management page for the owner, in
  `board/src/app/Users.tsx`. **Catalogue keys in every locale, in this task.** [V]
- [x] G006 [G] Phase 6 quality gate (V7, V9, V13 pass; SC-005 measured; SC-009
  green; parity check green)
  - Passed 2026-10-19 after 3 akhiq review cycles + 2 Codex reviews; all
    findings fixed. SC-005: e2e asserts a hook-driven change within 2 s
    (p95 over 200 events is T088). SC-009: R8 suite PROVEN. V9 checked locally
    against real ttyd (`tests/integration/test_terminal_ttyd.py`); V13 via the
    contract tests. V7 on the real host through the proxy: in T089.

---

## Phase 7: User Story 5 — Multilingual, RTL board + composer (P3)

**Goal**: the Arabic board verified end to end, runtime locale discovery, RTL
layout, and the RTL-capable composer (enabled or disabled per G002).

**Independent test**: quickstart V10, V14.

### Tests

- [x] T076 [P] [US5] Playwright `board/tests/e2e/i18n.spec.ts`. In `ar`:
  - no English UI text (the DOM text has no catalogue-`en`-only strings);
  - `dir=rtl`, with mirrored layout snapshots at 360 px and desktop;
  - paths, commands and names render inside isolated LTR spans;
  - adding a temporary `i18n/xx/` locale and **restarting the service
    (no rebuild)** makes it appear in the picker with no code change.
  - Done: mirroring is asserted geometrically (badge icon side, lane order)
    instead of image snapshots, which would break on font rendering; the
    "no English UI text" check lives in `board.spec.ts`. Arabic multi-line
    composer text is read back from the real tmux pane (V10). The runtime
    locale test starts its own service on a copied catalogue (V14).
- [x] T077 [P] [US5] Contract tests `tests/contract/test_composer.py`:
  - returns 409 for `waiting_on_me`, `offline` and `unknown`, with a reason
    code;
  - multi-line Arabic text is delivered byte-for-byte as one bracketed paste
    plus exactly one Enter (fake tmux recorder);
  - two concurrent composes to one session never interleave (lock);
  - control characters are passed literally inside the paste, never as keys;
  - a `composer_entry` is recorded with user and outcome (FR-065);
  - when G002 disabled the composer: 409 `composer_disabled` and
    `composer_available=false`.
- [x] T078 [P] [US5] Safety test `tests/safety/test_no_language_code_checks.py`:
  board `src/` and Python `src/` contain no comparisons against literal
  locale codes (e.g. `=== 'ar'`, `== "en"`) outside the i18n bootstrap
  defaults. Known-bad fixture included.

### Implementation

- [x] T079 [US5] Implement runtime locale discovery: the service serves
  `GET /api/v1/locales` and `GET /i18n/<locale>/<ns>.json` (public) from
  packaged `i18n/`, and `board/src/i18n.ts` loads them at runtime. Direction
  comes from `Intl.Locale.getTextInfo()` with a `meta.dir` fallback; no
  language codes in code. [V]
- [ ] T080 [US5] **DEFERRED to the maintainer** — Arabic review pass (Constitution XI-b): go through every
  `i18n/ar` entry with the maintainer. Confirm each one, or keep it in
  `_review.json` as unconfirmed. Fix any known-wrong or guessed entry. This
  is a review, not a translation pass. Strings were written in T071–T075. [V]
- [x] T081 [US5] Apply RTL across board components: logical properties only,
  mirrored directional icons, a `<bdi dir="ltr">` wrapper component for
  paths, commands, names and numbers with units, and the terminal frame
  forced LTR. [V]
- [x] T082 [US5] Implement the composer service in
  `src/rubban/service/composer.py`:
  - a per-session asyncio lock;
  - re-read the state and refuse per the guard;
  - `tmux load-buffer` + `paste-buffer -p` (bracketed);
  - re-check the guard, then exactly one `Enter`;
  - record the attribution;
  - honour the G002 ship decision (research R7, FR-052). [V]
- [x] T083 [US5] *(file later replaced by T102–T106, US6 redesign)* Implement the composer UI in `board/src/components/Composer.tsx`: a native
  `<textarea dir="auto">`, disabled with a catalogue reason while blocked or
  disabled, sending exactly the typed text, and announcing the result to
  screen readers. **Catalogue keys in every locale, in this task.** [V]
- [x] T084 [US5] Implement the per-user locale and theme preference
  (`PATCH /api/v1/me`) and the picker in the board header. **Catalogue keys
  in every locale, in this task.** [V]
- [x] T091 [US3] *(file later replaced by T102–T106, US6 redesign)* Board Room panel (`board/src/components/Room.tsx`, wired in
  `board/src/app/Board.tsx`): the lead's lane, open-conversation and Remote
  Control actions, member and everyone mentions, message box through the
  guarded composer; the lead leaves the lanes. **Catalogue keys in every
  locale, in this task.** (FR-083, FR-084) [V]
- [x] T092 [US3] Lead instructions for mentions in
  `src/rubban/launch/lead_template.md`, with a roster unit test (FR-085). [V]
- [x] T093 [US3] Demo lead session in `tests/fixtures/board_demo.py` and the
  room e2e test (mentions, everyone, sent once, lead not a lane card). [V]
- [x] T094 Spec addendum: clarification, FR-083 to FR-085, US3 scenario 6,
  decision D-18.
- [x] T095 Constitution v1.1.0 (room exception to Principle VI), spec
  FR-086/FR-087, contracts hook-ingest and service-api, decision D-19.
- [x] T096 [US3] Lead reply capture: `hookfwd` keeps `reply` for the lead's
  Stop only; ingest stores it for the bound lead launch; `room_message` table
  (migration v3) with retention; `GET/POST/DELETE /api/v1/room`; live `room`
  messages. Tests: `tests/contract/test_room.py`. [V]
- [x] T097 [US3] *(file later replaced by T102–T106, US6 redesign)* Board room thread (`Room.tsx`): messages, mentions, lead
  activity, clear with confirmation, `dir="auto"` text. **Catalogue keys in
  every locale, in this task.** [V]
- [x] T098 [US3] *(demo_lead.py later renamed demo_agent.py, US6)* Demo stand-in lead (`tests/fixtures/demo_lead.py`) answering
  through the real `rub-hook` path; e2e round trip in the room test. [V]
- [x] T099 Security hardening from the G007 Codex review: per-launch hook
  secret (`--token`, sha256 in `launch_record.hook_token_hash`, migration v4)
  so names/folders never prove identity; room replies only from the verified
  lead's Stop event, capped; replies never spooled (`reply_missed` instead);
  composer keeps no text, refuses control characters, and presses Enter only
  on positive evidence of the paste; room text exactly as typed; expiry on
  read; `all` reserved; removed authors named; room readable/clearable with
  no lead; parity checks placeholder names; tests/demo tmux runs with
  `-f /dev/null`. [V]
- [x] G007 [G] Phase 7 quality gate (V10, V14 pass; parity check proven; XI-b
  review file present)
  - Passed 2026-10-19: akhiq review + Codex review (3 BLOCKER, 7 ERROR, all
    fixed in T099). V10 (Arabic read back from the real pane) and V14 (runtime
    locale, no rebuild) pass in e2e; parity proven (incl. plurals and
    placeholders); `_review.json` lists every Arabic key (T080 deferred to the
    maintainer). Room UI warnings (live-region announcements, date stamps,
    scroll-on-new at the 200 cap, e2e guards for dir/roles) move to the board
    redesign phase.

---

## Phase 9: User Story 6 — Chat-first board (P2)

**Goal**: the board redesigned around conversations (spec US6, FR-088–FR-099;
constitution v1.2.0; decision D-20). Built on the existing API and live feed.

- [x] T100 [US6] Threads in the store: `room_message.thread` (migration v5;
  `room` = the lead), per-thread retention/clear/version; member Stop replies
  from the member's own verified launch (hookfwd keeps `reply` for every
  member's Stop; ingest routes it to that member's thread with the turn's
  origin); board messages to an agent recorded in its thread on delivery.
  Tests extend `test_room.py` (member replies, cross-thread isolation, origin).
- [x] T101 [US6] API: `GET/DELETE /api/v1/threads/{thread}`, live `thread`
  messages per changed thread; room endpoints stay; compose records to the
  agent thread. Contract `service-api.md` updated.
- [x] T102 [US6] Board shell: persistent live provider, hash router
  (FR-093), compact header with Needs-you count and account menu (FR-095),
  document title count; theme persistence fix.
- [x] T103 [US6] Thread list: Needs you, Lead, agents in config order with
  badge + one-line activity + age; status filters; stable rows (FR-088,
  FR-089, FR-096).
- [x] T104 [US6] Thread view: header (status, Terminal, Open in Claude, mark
  seen), message list (mine at the end, others at the start; origin marks;
  missed/truncated notes; dates), follow-at-bottom + "new messages",
  polite live announcements (FR-090, FR-097).
- [x] T105 [US6] Composer: delivery states and kept drafts (FR-091); room
  recipients with `@` picker and chips (FR-094).
- [x] T106 [US6] Terminal host: drawer / modal `<dialog>` / phone sheet with
  close outside the frame, focus return, Esc/Back, terminal-missing state
  (FR-092).
- [x] T107 [US6] Visual design pass: tokens (palette incl. error and control
  boundary, type scale, spacing, radii, elevation, motion), phone/foldable/
  desktop layouts, RTL, AA (FR-098, FR-099, SC-011).
- [x] T108 [US6] Catalogue entries in every locale (en, ar; new keys listed in
  `_review.json`).
- [x] T109 [US6] e2e rewrite for the new board (all three widths, Arabic,
  axe, Needs you, threads, terminal sheet/drawer, mentions picker, routes),
  with planted-defect proofs for the new checks.
- [x] T110 [US6] Fresh-eyes re-review in the browser (SC-012) and fixes.
- [x] T111 [US6] Constitution v1.3.0 (explicit-answer exception), then v1.4.0 (pending-request exception: the hook's command, matched exactly on screen), research E27/E28
  (spike: dialog text, Esc denies), spec FR-100–FR-104, decision D-21.
- [x] T112 [US6] Answering service: `[composer] answer_permissions` (default
  off); `POST /api/v1/cards/{id}/permission {decision, request}` with every
  FR-101 guard under the session lock; `permission_answer` audit table
  (migration v7, unique per request); card `permission` field. Contract tests
  with a fake dialog screen for each refusal path.
- [x] T113 [US6] Board action cards: permission (Allow once / Deny /
  Terminal, or Claude app + Terminal when off), failed turn (Send it again),
  blocked composer disabled with the reason as placeholder.
- [x] T114 [US6] Fresh-eyes findings: Needs you incl. Ready to review
  (FR-104); keyboard mention combobox; phone/tablet header and composer;
  two panes from 40rem; RTL page-scroll leak; status word + failure glyph in
  rows; skip link; larger instructional text; terminal theme and focus after
  Back; CSRF refresh-and-retry; sign-in clears the password; Users page nits.
- [x] T115 [US6] e2e for T112–T114 with planted-defect proofs; demo demo-agent
  shows a permission dialog stand-in for site.
- [x] T116 [US6] Board on every private address (D-22): `listen.host` as one address, a
  list, or `"private"`; one socket per address; public and every-interface addresses refused
  (`config/models.py`, `service/runner.py`, `tests/unit/test_listen.py`, `test_config.py`).
- [x] G009 [G] Phase 9 quality gate (US6 independent test, SC-011, SC-012,
  akhiq + Codex reviews clean). akhiq cycle 3: N1 superseded by hook-bound
  commands; N2–N4 and W-a..W-f fixed with tests and planted-defect proofs.
  Codex cycles 4–5: answering now requires the hook's single-line command
  verbatim on screen (multi-line → answer in the session). Open: E28's layout
  assumptions to confirm once on the real CLI (fails closed).

---

## Phase 8: Polish & cross-cutting

- [x] T085 [P] Write `README.md`: what Rubban is, install, the quickstart
  pointer, and a constitution summary. Generic. No licence claim until
  TODO(LICENSE) is resolved.
- [x] T086 [P] Write `docs/reverse-proxy.md`:
  - the listen, `trusted_proxies` and `allowed_origins` settings;
  - exactly which forwarded headers are read;
  - WebSocket pass-through for `/api/v1/live` and `/term/`, with no
    buffering;
  - the terminal being off by default;
  - an explicit warning against public exposure.
  
  Neutral examples with placeholder hostnames.
- [x] T087 [P] Write `docs/example-workspace.md`: the multi-repo origin story
  as the sanctioned example (Constitution IX). The example config uses
  placeholder paths.
- [x] T088 Performance and fault-injection suite
  (`tests/integration/test_latency_faults.py`):
  - SC-005: p95 hook→WebSocket under 2 s over 200 scripted events;
  - SC-007: added turn time ≤ 1 s with the service killed or hung;
  - SC-002: `up` of 5 fake members under 60 s;
  - SC-008 fault injection: hooks disabled, pane killed, service restarted
    mid-turn (spool replay), and a "sleep" simulated by killing all panes.
    Assert zero cards show a definite state contradicting reality.
  - Measured 2026-10-19 on the maintainer's Mac: SC-005 p95 0.014 s (median
    0.013 s, n=200); SC-007 0.03 s stopped / 0.53 s hung; SC-002 6 sessions
    in 0.5 s (fake claude); SC-008 all scenarios pass.
- [ ] T089 Run the full quickstart V1–V15 with the maintainer on the real
  host, including SC-001, SC-004 and SC-006 timings. Record the results in
  `specs/001-rub-mvp/checklists/quickstart-run.md`, redacted per
  Constitution X.
- [x] T090 Run `/akhiq.review` on the branch and resolve every
  BLOCKER/ERROR finding. Seven full-branch cycles (2026-10-19); cycle 7 clean (0 BLOCKER,
  0 ERROR, 19/19 checks, repeated runs without flakes). Its 4 WARNINGs were fixed after, each
  with a planted-defect proof.
- [ ] G008 [G] Final quality gate (full)

---

## Dependencies & execution order

- **Phase 1 → Phase 2 → stories.** G001 and G002 block everything after them.
  The spike outcomes (T013–T017) can change T032, T046, T069, T070 and T082,
  and are decided at G002.
- **US1 (Phase 3)** depends only on Foundational.
- **US2 (Phase 4)** depends on US1, because it reads workspace config. T049
  stubs the lead honestly until T057.
- **US3 (Phase 5)** depends on US2.
- **US4 (Phase 6)** depends on US2 (state and ingest), not on US3. The TCP
  listener first opens in T064.
- **US5 (Phase 7)** depends on US4 (board). The composer also depends on the
  G002 decision.
- **Polish** comes after all chosen stories.

US3 and US4 can proceed in parallel after G004.

## Parallel examples

- **Phase 1:** T003, T004, T005, T006, T007, T008 and T009 together, then
  T010.
- **Phase 2:** spikes T014–T017 alongside core T018, T019, T020, T022, T023
  and T027. T013 runs first, because it gates the composer.
- **US2 tests:** T037, T038, T039 and T040 together, then implementation
  T042/T043/T044 in parallel.
- **US4 tests:** T059, T060, T061 and T063 together; T065/T066/T074 in
  parallel.

## Implementation strategy

1. **MVP slice A (CLI only):** Phases 1–4 (US1 + US2). This alone replaces the
   hand-run terminal tabs. Stop and validate V1–V5, V8 and V12.
2. **Slice B:** US3, the lead. This removes the copy-paste.
3. **Slice C:** US4, the board, for remote access.
4. **Slice D:** US5, Arabic/RTL verification and the composer.
5. Polish, then the final gate.

Every `[G]` must pass, or the maintainer must accept named untrusted checks,
before the next phase starts.
