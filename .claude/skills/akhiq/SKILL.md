---
name: akhiq
description: Rubban's thin layer over stock spec-kit — the Project profile (domains, paths, check commands and their trust status, the constitution map), plus /akhiq.gate for deterministic checks and /akhiq.review for one review of a finished branch. Read the profile before running checks, gating a phase or reviewing.
---

# akhiq

Stock spec-kit drives the work: `/speckit-specify` → `/speckit-clarify` → `/speckit-plan` →
`/speckit-tasks` → `/speckit-analyze` → `/speckit-implement`. The `speckit-*` skills are overwritten on every
spec-kit upgrade, so nothing akhiq-specific lives in them. akhiq adds three things:

- **This profile**, the one place for repo-specific facts: domains, paths, check commands, which
  checks are proven, and which principles apply to which files.
- **`/akhiq.gate [phase N | full]`**: the profile's deterministic checks, at each `[G]` marker.
- **`/akhiq.review [quick]`**: one review of the finished branch: constitution, spec traceability,
  wiring and completeness, every finding with a concrete failure.

The user-level orchestrators `/akhiq.speckit-prepare` (plan → tasks → analyze, plus an outside
read of the docs) and `/akhiq.speckit-branch-delivered` (implement to the end, gating each phase) call
these when installed. Without them, run the same steps by hand.

**Review cadence.** Deterministic checks at every `[G]` gate; one review over the finished branch;
after fixes, review only the delta of the fixes. A review at every boundary is an opt-in for unusually
risky branches, not the default.

**Delegation.** Your call. A subagent pays off for broad searches, independent work in separate files,
or a read with fresh context (`quality-advocate` for the end-of-branch review). Work that must stay
consistent across a few files is faster done in one context.

---

## Project profile

The single source of repo-specific facts. The `akhiq.*` commands read domains, paths and checks from
here and never hard-code them. A check without a wired command is reported as `NOT RUN — <reason>`,
never as PASS.

### Domains

| Domain | Paths (globs) | Checks |
|--------|---------------|--------|
| python | `src/rubban/**`, `tests/**`, `scripts/**`, `pyproject.toml`, `uv.lock` | P1–P5 |
| board | `board/**` (except `board/node_modules/`) | B1–B5 |
| i18n | `i18n/**` — one folder per locale; `_`-prefixed files are metadata | R2 |
| rust | `rust/**` (except `rust/target/`): the Rust port, D-44. New features land here | X1 |
| docs | `docs/**`, `README*`, `CHANGELOG*`, `examples/**` | R4 |
| specs | `specs/**`, `.specify/**` | — |
| tooling | `.claude/**`, `.gitleaks.toml`, `.pre-commit-config.yaml`, `.gitignore` | R1 |

A domain with no file in the diff is skipped, and the report says so.

### Language writer

| Setting | Value | Notes |
|---------|-------|-------|
| `language_writer` | `claude` | Who composes non-English catalogue entries. `claude` is the session itself, following the `rubban-catalogue` skill. Set it to an external CLI such as `gemini` to delegate composition (decision D-16, amended by D-49). |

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

Profile status (column above) — changes only by a deliberate edit of this table, with the known-bad run recorded:

| Status | Meaning |
|--------|---------|
| `NOT WIRED` | No command or code yet. Always reported as `NOT RUN — not wired yet`. |
| `WIRED` | Command exists, but has **not** been shown to fail on its known-bad input. |
| `PROVEN` | Command exists **and** was run against its known-bad input and failed. Only now is a pass trusted. |

Result of one run — what the gate and the review report:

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

Which principles to check for which changed files. `/akhiq.review` uses it for every changed file; `/akhiq.gate` uses it where no proven check covers a domain.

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

Lockfiles (`uv.lock`, `package-lock.json`), `node_modules/`, virtualenvs, built board assets (`src/rubban/service/static/`),
coverage and test-report output. Flag one only if it changed *without* its source — that means
someone hand-edited generated output. Exception: lockfiles are still read for the map's dependency
row (a transitively pulled Claude API or SDK package breaks Principle I).

### Adding a check

A new check gets a row here, a known-bad input, and a run against that input that fails. Only then
does its status move from `WIRED` to `PROVEN`. A feature that adds a check carries a task to wire it
and a task to prove it in `tasks.md`. Known-bad inputs that contain fake secrets or fake
private data are allow-listed for R1/R4 by path, never by disabling the rule, and are themselves
placeholders (Principle X).

### Task markers

| Marker | Meaning |
|--------|---------|
| `[P]` | Can run in parallel: different files, nothing unfinished it depends on |
| `[V]` | Run the quick-tier checks for the task's domain after it |
| `[G]` | Phase gate: run `/akhiq.gate` |
| `[US1]`… | The user story the task belongs to |

Stock `/speckit-tasks` adds only `[P]` and `[USn]`. `/akhiq.speckit-prepare` adds `[G]` at each phase
end and `[V]` where useful; without it, add them to `tasks.md` by hand.
