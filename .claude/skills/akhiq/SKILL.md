---
name: akhiq
description: Claude Code-native spec-driven development with automatic quality enforcement, constitution compliance, and phase-gated implementation
---

# Akhiq Development Suite

Spec-driven development workflow combining upstream SpecKit commands (shared workflow) with Akhiq-unique
commands (quality enforcement, context establishment, parallel execution). Built specifically for Claude
Code's capabilities.

Everything repo-specific — domains, paths, checks, the constitution map — lives in **one place**: the
[Project profile](#project-profile) below. The `akhiq.*` commands read it and never hard-code a path,
a tool or a check. To reuse this suite in another repo, copy the commands and agents unchanged and
rewrite only the profile rows.

## When to Use This Skill

- Starting new features (specify -> clarify -> plan -> tasks -> implement)
- Running quality gates between implementation phases
- Reviewing code for constitution compliance before PRs
- Detecting spec drift after implementation
- Establishing context at session start

## Commands

### Workflow Commands (SpecKit — in order)
- `/speckit-specify` — Create feature specification from natural language description
- `/speckit-clarify` — Ask targeted clarification questions about the spec
- `/speckit-plan` — Generate implementation plan with research, data model, contracts
- `/speckit-tasks` — Generate the task list (stock: `[P]` markers only; `[V]`/`[G]` are added by the akhiq wrapper)
- `/speckit-implement` — Execute tasks in order (stock SpecKit; gates and reviews come from the akhiq wrappers)
- `/speckit-analyze` — Cross-artifact consistency check (spec ↔ plan ↔ tasks), read-only

### Akhiq Orchestrators (global, optional — installed per user in `~/.claude/commands/`)
- `/akhiq.speckit-prepare` — plan → tasks → analyze in one pass, fixes the findings, ensures the task
  markers below are present, then an external second opinion on the docs
- `/akhiq.speckit-branch-delivered` — the whole branch autonomously: `/speckit-implement` up to each
  boundary, then `/akhiq.gate` + `/akhiq.review` + external review, all findings fixed before crossing

If they are not installed, run the same steps by hand: the project commands below are self-contained.

### Akhiq-Unique Commands (project — `.claude/commands/`)
- `/akhiq.bearings` — Context establishment ritual (progress, next task, profile readiness, suggested action)
- `/akhiq.gate` — Programmatic quality gate: every profile check for the changed domains plus every
  repo-wide check; `full` adds the full-tier checks (tests, build, end-to-end)
- `/akhiq.ralph` — **Single refinement sweep** — run after `/speckit-implement` to catch completeness gaps
  (TODOs, placeholders) and integration wiring (commands, routers, auth dependencies, entry points, keys).
  Solo by default; `swarm` fans out one agent per changed domain
- `/akhiq.review` — Constitution-aware code review with severity levels (BLOCKER/ERROR/WARNING/INFO)
- `/akhiq.swarm` — **Team-based parallel implementation** across domain agents (alternative to implement)

### Management Commands (SpecKit)
- `/speckit-checklist` — Generate requirements quality checklists
- `/speckit-constitution` — Manage project constitution principles
- `/speckit-taskstoissues` — Convert tasks to issues

## Typical Workflow

```
1. /speckit-specify "Add a stale-state badge to board cards"
   -> Creates spec.md with user stories, requirements, success criteria

2. /speckit-clarify
   -> Asks targeted questions, updates spec

3-4. /akhiq.speckit-prepare  (or /speckit-plan, /speckit-tasks, /speckit-analyze by hand)
   -> plan.md, research.md, data-model.md, contracts/, tasks.md, analyze + fixes
   -> Ensures tasks.md carries the [P]/[V]/[G] markers (stock /speckit-tasks does not add [V]/[G])
   -> The lead then fills in the Project profile below from plan.md (see "Filling the profile")

5. /akhiq.speckit-branch-delivered  OR  /speckit-implement  OR  /akhiq.swarm
   -> /akhiq.speckit-branch-delivered (default for multi-phase work): /speckit-implement up to each
      boundary, then /akhiq.gate + /akhiq.review + external review, fixed before crossing
   -> /speckit-implement alone: stock SpecKit — executes tasks in order. It does NOT run micro-reviews,
      [V] checks or [G] gates itself; YOU run the [V] checks and /akhiq.gate at those markers
   -> /akhiq.swarm: Parallel team-based execution with:
     - Specialized domain agents (one per profile domain)
     - One agent per domain — never two on the same domain
     - Quality-advocate reviews once per [G] phase gate, over the whole phase diff
     - Same gates and validation, run by team lead
     - Best for multi-domain features (service + board + catalogue)

6. /akhiq.ralph  (one sweep)
   -> Two checks only, over the branch diff:
     - Completeness: TODOs, placeholder returns, empty bodies, user-visible literals
     - Integration: CLI command registration, routers and their auth dependency, entry points,
       board routes, catalogue keys that resolve
   -> Swarm mode (`/akhiq.ralph swarm`): one agent per changed domain, hard file fences.
      Only worth it at roughly 40+ files across 3+ domains — below that, solo is cheaper.
   -> Then validation: quick-tier profile checks for changed domains + ALL repo-wide checks

7. /akhiq.review
   -> Final review before PR: constitution compliance, spec traceability, severity-ranked issues
```

### When to Use Which

| Scenario | Use |
|----------|-----|
| Small feature, single domain | `/speckit-implement` |
| Feature spanning service + board + catalogue | `/akhiq.swarm` |
| Pure Python or pure board feature | `/speckit-implement` |
| Large feature with 10+ tasks across domains | `/akhiq.swarm` |
| After implement/swarm, catch gaps & wiring | `/akhiq.ralph` (one sweep, then review) |
| AFK quality improvement on implemented code | `/akhiq.ralph` (run multiple passes) |

---

## Project profile

The single source of repo-specific facts. **Every `akhiq.*` command reads its domains, paths and
checks from here.** Nothing below this heading is duplicated in a command file.

Paths and commands marked **TBD** are fixed by `/speckit-plan`. Until a row is filled in and its check
is wired, every command reports that check as `NOT RUN — <reason>`, never as PASS.

### Domains

| Domain | Paths (globs) | Owner agent | Checks |
|--------|---------------|-------------|--------|
| python | `src/rubban/**`, `tests/**`, `scripts/**`, `pyproject.toml`, `uv.lock` | `python-engineer` | P1–P4 |
| board | `board/**` (except `board/node_modules/`) | `board-engineer` | B1–B5 |
| i18n | `i18n/**` — one folder per locale; `_`-prefixed files are metadata | `i18n-specialist` | R2 |
| rust | `rust/**` (except `rust/target/`): the Rust port, D-44 | lead only | X1 |
| docs | `docs/**`, `README*`, `CHANGELOG*` (if adopted), `examples/**` | `docs-engineer` | R4 |
| specs | `specs/**`, `.specify/**` | lead only | — |
| tooling | `.claude/**`, `.gitleaks.toml`, `.pre-commit-config.yaml`, `.gitignore` | lead only | R1 |

Unmatched files fall to the lead. A domain with no row in `git diff` is skipped, and the report says so.

Files added by 002 (spaces and history), all inside the globs above. Listed so reviews find them:

| Domain | 002 paths |
|--------|-----------|
| python | `src/rubban/config/{brief,spaces}.py`, `src/rubban/service/{plans,live,summary}.py`, `src/rubban/cli/{brief,space,member,conversation,project}.py`, `src/rubban/launch/{conversation,project,resumable,agents_probe}.py`, `src/rubban/launch/lead_{plan,brief}_template.md`, `src/rubban/store/search.py`, `tests/unit/test_{plans,brief,spaces}.py`, `tests/integration/test_scale.py` (`perf`) |
| board | `board/src/app/{Home,Search,Spaces,spaceList,BriefEditor,PlanPanel,NewConversation,CommandPalette,Conversation,ConversationActions,ConversationList,DateGroups,Organise,ProjectSettings,ProjectSwitcher,Timeline}.tsx`/`.ts`, `board/src/app/refresh.ts`, `board/src/components/ConversationState.tsx`, `board/tests/e2e/{history,home,organise,plan}.spec.ts` (and the later phase specs), `board/tests/unit/*.test.ts(x)` |
| docs | `examples/spaces.example.toml` |

Files added by 009 (the rub console):

| Domain | 009 paths |
|--------|-----------|
| python | `src/rubban/cli/{console,consoleline,__main__}.py`, `src/rubban/service/console.py`, `src/rubban/launch/console.tmux.conf`, `tests/unit/test_console.py`, `tests/contract/test_console_api.py` |
| board | `board/src/app/{ConsoleHost,TerminalSheet}.tsx`, `board/src/app/consoleStore.ts`, `board/tests/e2e/console.spec.ts` |

Files added by 016 (quiet board, solid terminals):

| Domain | 016 paths |
|--------|-----------|
| python | `src/rubban/service/termbridge.py` |
| board | `board/src/app/terminal/**`, `board/src/app/{Sidebar,AgentRow,SessionHead,SessionDetails,Banners,Account,BoardFacts,TerminalControls}.tsx`, `board/src/app/{terminalPlace,sessionCommands}.ts`, `board/src/components/StatePress.tsx`, `board/src/theme/quiet.css` |

### Language writer

| Setting | Value | Notes |
|---------|-------|-------|
| `language_writer` | `claude` | Who composes non-English catalogue entries. `claude` is the `i18n-specialist` agent (opus). Set it to an external CLI such as `gemini` to delegate composition (decision D-16). |

### Checks

`Tier`: **quick** runs at every `[V]`, every gate and `/akhiq.review quick`; **full** runs at `/akhiq.gate full`,
the final phase gate and the default review. `Scope`: a domain name (runs when that domain changed) or
**always** (runs on every gate and review, whatever changed). All commands run from the repo root unless a
`cd` is shown. Known-bad proofs live in `tests/safety/test_gates_fail_on_bad_input.py`, unless noted.

| ID | Check | Scope | Tier | Command | Principle | Known-bad input | Status |
|----|-------|-------|------|---------|-----------|-----------------|--------|
| P1 | Python lint | python | quick | `uv run ruff check .` | Workflow | unused import (`test_ruff_fails_on_bad_python`) | PROVEN |
| P2 | Python format | python | quick | `uv run ruff format --check .` | Workflow | unformatted file (`test_ruff_format_fails_on_unformatted`) | PROVEN |
| P3 | Python types | python | quick | `uv run pyright` (strict) | Workflow | `x: int = 'str'` (`test_pyright_fails_on_type_error`) | PROVEN |
| P4 | Python tests | python | full | `uv run pytest` (host tests: `uv run pytest -m host`, maintainer machine only) | Workflow | failing probe test (`test_pytest_fails_on_failing_test`) | PROVEN |
| P5 | Scale and timing (SC-004): list, Home and search under 1 s at 20 projects / 5,000 conversations / 50,000 messages | python | full | `uv run pytest -m perf tests/integration/test_scale.py` (deselected from P4 by default) | V, Workflow | a perf-marked probe over its time budget fails, and is deselected without `-m perf` (`test_perf_check_fails_on_a_slow_probe`); the command collects the scale tests (`test_perf_check_selects_the_scale_tests`) | PROVEN |
| B1 | Board types | board | quick | `cd board && npx tsc -b` | Workflow | type error probe (`test_tsc_b_fails_on_type_error`) | PROVEN |
| B2 | Board lint | board | quick | `cd board && npx eslint .` | Workflow | see R3 | PROVEN |
| B3 | Board unit tests | board | full | `cd board && npx vitest run` | Workflow | failing probe test (`test_vitest_fails_on_failing_test`) | PROVEN |
| B4 | Board build | board | full | `cd board && npm run build` (outputs to `src/rubban/service/static/`) | Workflow | a type error (build runs `tsc -b` first) | PROVEN |
| B5 | Board end-to-end (phone / foldable / desktop, axe AA, RTL) | board | full | `cd board && RUBBAN_PYTHON=<python> npm run e2e` (`board/scripts/e2e.mjs`: one Playwright run per screen size at once, each seeding its own `tests/fixtures/board_demo.py` on its own port; about 3 minutes, was 11 one at a time) | V, XI, XII | planted low-contrast `--ink-soft` fails the axe AA tests (2026-10-19; re-proved through the runner 2026-10-22: the runner exits non-zero and names the failing sizes) | PROVEN |
| R1 | Secret scan | always | quick | `gitleaks dir . --no-banner --redact --config .gitleaks.toml` and, for commits, `gitleaks git --redact --config .gitleaks.toml` | X | runtime fake AWS key (`test_gitleaks_fails_on_fake_key`) | PROVEN |
| R2 | Locale key parity across **every** locale folder | always | quick | `uv run python scripts/check_i18n_parity.py` | XI | missing key; empty third locale | PROVEN |
| R3 | No user-visible string literals on the board; no hard-coded locale codes | board | quick | `cd board && npx eslint .` (rule `rubban/no-ui-literals`) + `uv run pytest tests/safety/test_no_language_code_checks.py` | XI | `board/tests/lint-fixtures/literal.tsx`; a planted `i18n.language === "ar"` branch fails the locale-code test | PROVEN |
| R4 | No private info, in files and in commit messages | always | quick | `uv run python scripts/check_private_data.py` (denylist: untracked `<config>/private-denylist.txt`) and, for commits, `uv run python scripts/check_private_data.py --commits main..HEAD` (the `commit-msg` pre-commit hook scans each new message) | X | home path, email, IP, Claude Code session link; denylisted name; a `Claude-Session:` trailer in a commit (`test_private_data_scans_commit_messages`) | PROVEN |
| R5 | Launch arguments never contain skip-permission / bypass flags; the only mode is the exact `--permission-mode=plan` | python | quick | `uv run pytest tests/safety/test_no_forbidden_calls.py tests/unit/test_argv_builder.py tests/safety/test_launch_modes.py` | IV | known-bad source in `test_no_forbidden_calls.py` (incl. other mode spellings); every argv combination in `test_argv_builder.py` and `test_launch_modes.py`; a planted `--permission-mode=auto` fails 72 cases of `test_launch_modes.py` (re-measured 2026-10-20, with the Remote Control choices). Covers 002: no key ever answers ExitPlanMode or switches mode (`key_sends`, a planted `BTab` fails), settings carry no permission key, and nothing removes or moves a separate copy (`copy_removals`, a planted `rmtree` of a copy fails). Exemptions in `key_sends`, each exactly one form in `launch/tmux.py` only: `press_up`'s `send-keys -t Up`, and (016 FR-018) `input_lines`' `send-keys -t <pane> -H <hex>`, whose only caller is `type_bytes`, whose only caller is the terminal bridge, carrying what a signed-in person pressed. The scanner also reads `send-keys` and `send` as a command inside strings, bytes and f-strings (`test_input_exemption_is_exactly_one_form_in_one_file`, 2026-11-04). The 010 copy-cancel exemption is gone | PROVEN |
| R6 | No writes under member paths; no git write commands in Rubban's code | python | quick | `uv run pytest tests/safety/test_no_forbidden_calls.py tests/safety/test_no_member_writes.py` | II | known-bad git argv forms in `test_no_forbidden_calls.py`; member-tree snapshot in `test_no_member_writes.py` | PROVEN (git scan + member snapshot, `test_snapshot_detects_a_write_probe`). Covers 002: brief edit, snapshots and launches write nothing under a member or root (a planted write fails); with the copy opt-in the only change allowed is Claude Code's `.claude/worktrees/<slug>`, which stays after stop and archive; without it nothing starts (Constitution II v1.5.0) |
| R7 | No Anthropic API / Agent SDK; no credential-file or keychain access | always | quick | `uv run pytest tests/safety/test_no_forbidden_calls.py` | I | known-bad source in `test_no_forbidden_calls.py` | PROVEN |
| R8 | Every HTTP/WebSocket endpoint requires auth; forwarded headers only from trusted proxies; loopback default; origin checks | python | quick | `uv run pytest tests/contract/test_api_auth.py tests/contract/test_ws_security.py tests/contract/test_console_api.py tests/unit/test_proxyheaders.py tests/unit/test_authz.py` | VIII | planted: a route skipping `authorize`, forwarded headers trusted from any peer, no Origin check on the live feed — each fails the suite; (009) the rub console's WebSocket with its Origin check removed fails `test_routes_refuse_signed_out_non_owner_csrf_and_foreign_origin` (2026-10-22) | PROVEN |
| R9 | Board state always carries source and age; unknown/stale shown as such | python, board | full | `uv run pytest tests/unit/test_state_lanes.py` + B5 | V | lane table in `test_state_lanes.py` (each rule starts red); board half: a card showing age without source, or hiding the line (`hidden`), fails "six lanes…" (re-proved after review cycle 2); a board ignoring live updates fails "live: …"; 016: a sidebar row shows shape, word and age at rest, its state opens source and age by touch, keyboard and hover (real interaction, not hidden text), age advances with no new event, stale, unknown, missing and disconnected show with no action (`board.spec.ts`) | PROVEN |
| X1 | Rust port: tests and a locked build | rust | full | `cd rust && scripts/build-board.sh && cargo test --workspace --locked` | Workflow | none yet: R5–R9 scan `src/rubban/**/*.py` only, so no gate checks the port's routes, launch arguments or prose | UNPROVEN |

> **`tsc -b`, not `tsc --noEmit`.** Vite's TypeScript templates use a solution-style root `tsconfig.json`
> (`"files": []` plus references). A bare `npx tsc --noEmit` there checks nothing and exits 0 on any
> code. Keep `-b` unless `/speckit-plan` chooses a different tsconfig layout — and then prove B1 fails
> on a type error before trusting it.

> **Python ≥ 3.14 formatting.** `except A, B:` (no parentheses) is valid on 3.14 and ruff formats *to*
> it. If that spelling reappears after you change it, the cause is ruff — leave it alone.

#### Check status and the trust rule

Profile status (column above) — changes only when the lead edits this table:

| Status | Meaning |
|--------|---------|
| `NOT WIRED` | No command or code yet. Always reported as `NOT RUN — not wired yet`. |
| `WIRED` | Command exists, but has **not** been shown to fail on its known-bad input. |
| `PROVEN` | Command exists **and** was run against its known-bad input and failed. Only now is a pass trusted. |

Result of one run — what gate, review, ralph and swarm report:

| Result | When |
|--------|------|
| `PASS` | The check ran, exited clean, **and** its status is `PROVEN`. |
| `FAIL` | The check ran and reported a problem. |
| `UNPROVEN` | The check ran and exited clean, but its status is only `WIRED`. Not a pass. |
| `NOT RUN — <reason>` | Tool missing, command TBD, code not written yet, errored before checking anything. |
| `SKIPPED — no diff in <domain>` | Domain-scoped check whose domain did not change. |

The constitution is explicit: *a verification step that cannot fail is worse than none, because it is
trusted.* So: never report `PASS` for a check that is not `PROVEN`; never turn a crash, a missing tool
or an empty file set into a pass; and if a check scans zero files, say `NOT RUN — scanned nothing`.

### Constitution map

Which principles to check for which changed files. `/akhiq.review` Phase 2 and `/akhiq.gate` use it.

| Changed files | Principles | What to look for |
|---------------|-----------|------------------|
| Launch / session-start code | I, II, III, IV, VII | only the unmodified `claude` CLI; no bypass flags by default; cwd = member path; inherited context is an explicit per-member choice; everything supplied via documented flags or Rubban-owned files; minimum Claude Code version recorded and checked |
| Anything that touches the filesystem or runs subprocesses | II, I | no writes under member paths or the user's global Claude config without a recorded opt-in; no git write subcommands; no credential paths or keychain |
| Service routes, WebSocket handlers, terminal proxy | VIII, IV | auth on every route incl. read-only and upgrade; trusted-proxy handling; loopback default; composer cannot answer a permission prompt |
| State model, status output, board cards | V, VI | source + age on every state; unknown/stale/missing shown honestly; cards reach the real session |
| Board components and styles | XI, XII | catalogue keys only; logical properties; direction from locale data; LTR islands isolated; terminal always LTR; design tokens; WCAG 2.1 AA; state not by colour alone |
| Catalogue files | XI, XI-b | parity across all locale folders; reuse first; one concept one term; named interpolation; no copied English |
| CLI output strings | XI | kept in one place; machine-readable output language-neutral |
| Defaults, tests, fixtures | IX, X | no workspace-specific names or paths; placeholders only |
| Brief, spaces and plans (`config/brief.py`, `config/spaces.py`, `service/plans.py`) | II, VI, X | everything in Rubban's config/state, reached through `paths.dir_at` (no link followed below Rubban's folders); snapshots and launch copies under `<state>/briefs`, plan versions under `<state>/plans` with retention and clear (VI plan exception, lead folder only); nothing written in a member; sizes capped before reading or saving |
| Separate copies (`--worktree`, `copy_folder`, `wt-` windows) | II (v1.5.0), III, IV | only with the member's recorded opt-in, shown before first start; Rubban never runs git, never creates, cleans, merges or deletes a copy; claim on the copy path; resume and branch re-check the opt-in |
| CLI command modules (`cli/{brief,space,member,conversation,project}.py`) | XI, II | every string from the `cli` catalogue in every locale; `--json` language-neutral; config changes under `lock.config` with a fresh read |
| Docs, examples, specs (incl. `examples/spaces.example.toml`) | VII, X | MEASURED / INFERRED / GUESSED labels on platform claims; placeholders; no public-exposure setups |
| Any file, any commit message | X | no secrets, home paths, emails, hostnames, IPs, private project names |
| Dependency manifests and lockfiles | I, X, Platform | no Claude API/SDK packages; licence-compatible; versions verified, not from memory |

### Not review targets

Lockfiles (`uv.lock`, `package-lock.json`), `node_modules/`, virtualenvs, built board assets (path TBD),
coverage and test-report output. Flag one only if it changed *without* its source — that means
someone hand-edited generated output.

### Filling the profile

`/speckit-plan` and `/speckit-tasks` are stock and never edit this file. After planning, the lead:

1. Replaces every TBD path and command with what `plan.md` decided.
2. Makes sure Phase 1 of `tasks.md` has, for each check, a task to **wire** it and a task to **prove**
   it (run it against its known-bad input, watch it fail, record the input in the table).
3. Moves each check's status to `WIRED`, then `PROVEN`, as those tasks land.

Known-bad inputs that contain fake secrets or fake private data must be allow-listed for R1/R4 by
path, never by disabling the rule — and must themselves be placeholders (Principle X).

**Reusing this profile in another repo:** keep the four tables and their columns; replace the rows.
Keep the trust rule as is.

---

## Key Concepts

### The SpecKit skills are stock — akhiq never edits them
`speckit-*` skills are overwritten on every SpecKit upgrade, so no akhiq behaviour lives in them.
Everything akhiq adds sits in the `akhiq.*` commands, which call the SpecKit skills and wrap them.
If a doc anywhere claims `/speckit-implement` or `/speckit-tasks` does something akhiq-specific
(micro-reviews, gates, context manifests), the doc is stale.

### Quality Gates [G]
Written into `tasks.md` at phase boundaries by `/akhiq.speckit-prepare` (stock `/speckit-tasks`
does not add them). At each one, `/akhiq.gate` runs the profile checks for the changed domains, every
`always` check and the constitution map; `full` adds the full tier. Blocks the next phase.

### Boundary Reviews (instead of per-task micro-reviews)
Review happens per boundary, not per task: `/akhiq.speckit-branch-delivered` runs `/akhiq.gate`,
`/akhiq.review` and an external review at each `[G]` / user-story boundary and fixes everything
before crossing. For in-flight checks between boundaries use `/akhiq.review quick`.

### Constitution Compliance
The project constitution (`.specify/memory/constitution.md`) contains non-negotiable principles.
`/akhiq.review` and `/akhiq.gate` check every changed file against the principles the constitution
map assigns to it.

### Drift Detection
`/speckit-analyze` checks the docs against each other, not against code. After implementation,
spec-vs-code drift is covered by `/akhiq.review` (spec traceability section).

## Swarm Agents

`/akhiq.swarm` uses specialized agents defined in `.claude/agents/`. Their domains and paths come from
the profile's Domains table.

| Agent | Model | Domain | Role |
|-------|-------|--------|------|
| `python-engineer` | `opus` | python | Typer CLI, FastAPI service, sqlite3 store, launch and session logic |
| `board-engineer` | `opus` | board | React board: pages, components, state views, terminal embedding |
| `i18n-specialist` | `opus` | i18n | Parity across every active locale, composed per language (XI, XI-b) |
| `docs-engineer` | `sonnet` | docs | Documentation updates (spawned only when needed) |
| `quality-advocate` | `fable` | all (READ-ONLY) | Devil's advocate reviewer, constitution enforcer |

Agents are only spawned when they have tasks assigned. The quality-advocate is spawned once per
`[G]` phase gate — it reviews the whole phase's diff and exits, rather than sitting idle to
answer per-task review requests. One agent per domain, at most one per profile domain plus the
advocate, and never a second agent on the same domain.

Models are declared as bare aliases (`fable` / `opus` / `sonnet`), not dated IDs — the harness resolves
them to the current generation, so these definitions do not go stale on each model release.
Override per-invocation only when a specific task genuinely warrants a different tier.

## Supporting Infrastructure

- **Project quality tooling** — the commands in the profile's Checks table, defined by `/speckit-plan`
- `.specify/memory/constitution.md` — Non-negotiable development principles
- `.specify/templates/` — Templates for spec, plan, tasks, checklists
- `specs/{NNN-feature}/` — Feature-specific design artifacts
- `docs/decisions.md` — Decisions the plan must honour
- `.claude/agents/` — Specialized agent definitions for swarm execution

## Task Markers

| Marker | Meaning |
|--------|---------|
| `[P]` | Parallelizable — can run with other [P] tasks |
| `[V]` | Validation checkpoint — run the quick-tier profile checks for the task's domain |
| `[G]` | Quality gate — run `/akhiq.gate` |
| `[US1]`-`[USN]` | User story association |

## Repo Conventions

- **Never `git commit` or `git push`** unless the maintainer explicitly says so. Work finishes with
  "ready to commit" and a paste-ready Conventional Commits message (`type(scope): description`).
- `main` is protected; feature work happens on spec-kit branches (`NNN-short-name`).
- The repo is written to be published: no names, home paths, emails, hostnames, IPs or private project
  names in code, docs, specs, fixtures or commit messages (Principle X).
- Arabic or any other non-Latin text written to files is real Unicode in logical order.

## Best Practices

1. Always start sessions with `/akhiq.bearings` to establish context
2. Prefer `/akhiq.speckit-branch-delivered` over bare `/speckit-implement` — it is where the reviews live
3. For multi-domain features, use `/akhiq.swarm` instead of `/speckit-implement` for parallel execution
4. Run `/akhiq.review` before creating PRs
5. Use `/akhiq.review` spec traceability to catch spec divergence after implementation
6. Prove a check fails before you trust it passing — a green gate made of `UNPROVEN` checks is not green
