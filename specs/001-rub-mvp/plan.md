# Implementation Plan: Rubban MVP — one workspace, many sessions, one board

**Branch**: `001-rub-mvp` | **Date**: 2026-10-19 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `specs/001-rub-mvp/spec.md`

## Summary

`rub` is a Python CLI plus a local FastAPI service.

- **Starting the workspace:**
  - `rub init` scans a root folder and writes a workspace TOML into Rubban's
    config folder.
  - `rub up` creates one tmux session per member (`rub_<ws>_<member>`).
    Window `claude` holds the member's agent and the other windows hold its
    start commands. The lead runs in a Rubban-owned folder.
- **How each agent is launched:** each is the unmodified `claude` started with
  `--name`, `--remote-control` and a Rubban-generated `--settings` file. That
  file carries `claudeMdExcludes` (inheritance choices) and **async command
  hooks** that forward events to the service over a Unix socket, so the board
  can never slow a turn down.
- **The service:**
  - turns hook events plus tmux liveness checks into observed card state, then
    into lanes;
  - pushes updates to a React board over WebSocket;
  - authenticates users (Argon2id passwords, pluggable sign-in, one
    authorisation point);
  - reverse-proxies on-demand ttyd terminals;
  - delivers composer text as one bracketed paste plus a single Enter, under
    a per-session lock and a permission guard (or ships disabled per spike
    T013).
- **Network:** it listens on loopback by default. TLS and remote routing are
  the operator's reverse proxy. The lead talks to members only through Claude
  Code's native messaging.

Phase 0 measured the key platform behaviours ([research.md](./research.md)).

## Technical Context

**Language/Version**: Python ≥ 3.14 (CLI + service); TypeScript 6.0 (board; 7.0 once typescript-eslint supports it, research R15).
Node is needed only to build the board, not to run Rubban.

**Primary Dependencies**:
- Python: typer 0.27, fastapi 0.148, uvicorn 0.54, pydantic 2.14,
  argon2-cffi 25.1, tomli-w 1.2, platformdirs 4.13, httpx 0.28.
- Board: react 19.3, vite 8.3, i18next 26.5, react-i18next 17.1.
- System tools: tmux ≥ 3.7, ttyd ≥ 1.7.7 (optional; the terminal is off by
  default), Claude Code ≥ 2.1.303, all tested versions (research R11), and
  gitleaks 8.30 (dev).

**Storage**:
- SQLite (stdlib `sqlite3`, WAL) in the state folder: users, auth sessions,
  observations, per-user card views, composer entries, launch records.
- TOML for config.
- UUIDv7 (`uuid.uuid7()`) for primary keys (D-06).

**Testing**:
- Python: pytest + pytest-asyncio, httpx for the service API.
- Board: Vitest, and Playwright for the board including the RTL locale,
  phone width and axe accessibility checks.
- Integration tests drive a real tmux server (`tmux -L rubban-test`) with a
  fake `claude` executable that emits recorded hook payloads. There are no
  live Claude calls in CI.
- Safety tests for Constitution I, II, IV, VIII, X and XI.

**Target Platform**: macOS on Apple silicon, running natively. The board runs
in any modern browser, phones included.

**Project Type**: CLI + local web service + single-page web app, shipped as
one Python package with the prebuilt board inside.

**Performance Goals**:
- Hook event to board update: p95 < 2 s (SC-005).
- Added turn latency: ≤ 1 s even when the service hangs (SC-007; it's 0 by
  design with async hooks).
- `rub up` for 5 members: < 60 s (SC-002).

**Constraints**:
- Never block or modify `claude`.
- Nothing written inside members.
- Loopback by default.
- Every endpoint authenticated.
- No private data in the repo.
- Every board string from the catalogue.

**Scale/Scope**: one workspace and about 4–8 member sessions plus the lead;
fewer than 10 board users; about 10 board screens and states.

## Constitution Check

*GATE: before Phase 0 — PASS. Re-checked after Phase 1 design — PASS.*

| # | Principle | How the design complies | Status |
|---|-----------|------------------------|--------|
| I | Official CLI only, credentials untouched | Rubban only executes `claude` with documented flags (R1–R3, R9). No Anthropic SDK, API client or credential path in code. A safety test denylists imports and paths. | PASS |
| II | Members not Rubban's to change | Launch settings, the lead's CLAUDE.md, spool, sockets and DB all live in Rubban's state folder. A test snapshots member trees before and after `init`/`up`/`down` (SC-003). No git invocations in code, enforced by a test. Exporting config to the root is opt-in and per write. | PASS |
| III | One member, one context | cwd = member path. `claudeMdExcludes` per member from the init checklist (R1). The lead runs in a Rubban-owned folder (R10). `rub status --show-config` lists what each session was configured to load. | PASS |
| IV | User's permissions stand | The launch builder never emits skip-permission or bypass flags (a unit test covers every code path). The trust dialog is never answered (R6). The composer refuses while waiting on permission (R7), with the spike gating it. No hook ever returns allow or deny. | PASS (R7 spike gates composer) |
| V | Truthful state | State is derived only from observations with source and age. Pane death means Offline. Conflicts and missing signals mean Unknown. Spool replay keeps the original timestamps (R2, R4). | PASS |
| VI | Real sessions only | ttyd attaches to the real tmux session (R8). The composer types into the real pane. Plain `tmux attach` always works (R5). Stopping the service leaves sessions running. | PASS |
| VII | Documented interfaces first | Uses CLI flags, settings, hooks and native messaging. `claude agents --json` and pane-text matching are optional, isolated, version-checked extras that degrade to Unknown. Minimum version is 2.1.303, checked at `up`. | PASS |
| VIII | Private by default | Loopback default. Auth on HTTP, WebSocket and terminal. WebSocket origin checks, and connections closed on sign-out or revoke (FR-067). **Web terminal off unless `terminal.enabled`** (FR-068). ttyd only on owner-only Unix sockets. Forwarded headers only from trusted proxies. Config and state refused inside members or root (FR-062). In Phase 4 the service opens only the ingest socket; the TCP board listener starts only once auth exists. No third-party calls. | PASS |
| IX | Generic tool | No workspace names in code or tests. Fixtures use invented names. The Tawaasal example lives in docs only. | PASS |
| X | Public-safe repo | Runtime data outside the repo (R12). gitleaks pre-commit hook plus a private-data scan. `examples/` uses placeholders only. Licence still to choose (TODO before publishing). | PASS (licence TODO tracked) |
| XI | Multilingual and RTL | Shared `i18n/` catalogue. Locales discovered, not listed. Parity check. Lint against JSX literals. Logical CSS. LTR isolation. The composer is native RTL-capable input. CLI messages in the `cli` catalogue namespace, shown in English in the MVP (D-17). | PASS |
| XII | Board for every screen | Mobile-first layout. System theme plus override via tokens. axe checks in Playwright. State shown as text and icon. Installable manifest, no offline queue. | PASS |

No violations, so Complexity Tracking is empty.

## Project Structure

### Documentation (this feature)

```text
specs/001-rub-mvp/
├── plan.md              # this file
├── research.md          # Phase 0 (measured experiments + decisions)
├── data-model.md        # Phase 1
├── quickstart.md        # Phase 1 validation guide
├── contracts/
│   ├── cli.md               # rub commands, options, exit codes, --json shapes
│   ├── workspace-config.md  # TOML schemas (workspace + service)
│   ├── hook-ingest.md       # rub-hook → service envelope + launch settings shape
│   └── service-api.md       # HTTP/WebSocket API, auth, proxy headers, terminal, composer
├── checklists/requirements.md
└── tasks.md             # Phase 2 (/speckit-tasks)
```

### Source Code (repository root)

```text
pyproject.toml                 # uv-managed; console scripts: rub, rub-hook
src/rubban/
├── __init__.py
├── messages.py                # catalogue loader: msg("cli:key") from i18n/ (FR-074, D-17)
├── paths.py                   # config/state dirs (R12), permissions
├── versioncheck.py            # claude/tmux/ttyd version gates (R11)
├── cli/                       # Typer app: init, workspace, member, config, up, down, status, attach, lead, user, serve
├── config/                    # TOML models + load/save/export (workspace, service)
├── discovery/                 # candidate scan + inherited-source scan (FR-002, FR-007)
├── launch/                    # tmux driver, claude argv builder, launch settings writer, lead folder writer
├── hookfwd.py                 # rub-hook: stdin → Unix socket, spool on failure (stdlib only)
├── store/                     # sqlite schema, migrations, repositories
└── service/
    ├── app.py                 # FastAPI app factory, two listeners (TCP board, UDS ingest)
    ├── ingest.py              # envelope validation, spool replay
    ├── state.py               # observations → card state → lanes (pure functions)
    ├── reconcile.py           # tmux liveness, optional agents --json, trust-dialog detection
    ├── auth/                  # Authenticator interface, password method, sessions, throttling
    ├── authz.py               # authorize(user, action, target) — single point (FR-064)
    ├── proxyheaders.py        # trusted-proxy forwarded-header handling (FR-061)
    ├── live.py                # WebSocket fan-out
    ├── terminal.py            # ttyd lifecycle + HTTP/WS reverse proxy
    ├── composer.py            # locked, guarded bracketed-paste delivery + attribution
    └── static/                # built board (generated at package build, gitignored)
board/
├── package.json, vite.config.ts, tsconfig.json, eslint.config.js
├── src/{main.tsx, app/ (incl. users/), components/, lanes/, auth/, terminal/, composer/, i18n.ts, theme/tokens.css}
└── tests/                     # vitest unit + playwright e2e (incl. ar/RTL, 360px, axe)
i18n/
├── en/{common,board}.json
└── ar/{common,board}.json
examples/
├── rubban.example.toml        # service settings: listen, trusted proxies, session lifetime
└── workspace.example.toml     # placeholder workspace (no real paths/names)
scripts/
├── check_i18n_parity.py
└── check_private_data.py      # denylist patterns (home paths, emails, IPs, hostnames, local untracked name list)
tests/
├── unit/  integration/  contract/  safety/  host/   # host = real claude/tmux, maintainer machine only
└── fixtures/fake_claude.py    # emits recorded hook payloads; no network
.gitleaks.toml  .pre-commit-config.yaml  .gitignore
```

**Structure Decision**: one Python package (`src/rubban`) plus a `board/` SPA
built into `src/rubban/service/static` at package build. The `i18n/` catalogue
is at the repo root so both sides read it (Constitution XI). Tests are split
by kind, and `safety/` holds the constitution-enforcing tests. The akhiq
project profile (`.claude/skills/akhiq/SKILL.md`) is filled from this layout
(a task in Phase 1 of tasks.md).

## Phase 1 design artifacts

- [data-model.md](./data-model.md): entities, fields, the card-state machine
  and the lane derivation.
- [contracts/](./contracts/): CLI, config, hook ingest and service API.
- [quickstart.md](./quickstart.md): end-to-end validation scenarios mapped to
  the spec's success criteria.

## Risks and spikes (carry into tasks.md as early tasks)

| Risk | Mitigation |
|------|-----------|
| Composer races a permission prompt (R7) | Spike T013 first. Bracketed paste, a per-session lock, and a guard re-check before the single Enter. If the spike shows the race can still approve a prompt, the composer ships **disabled** (decided at G002, maintainer told) and Remote Control stays the RTL input path (FR-052). |
| Remote Control URL not capturable (R9) | Card falls back to a clearly labelled generic link. |
| ttyd behind the proxy (R8) | Early spike with tests for unauthenticated, logout and WebSocket. Fallback: Python PTY bridge. |
| Async hook events arrive out of order | Order per session by receive time and `prompt_id`. Any conflict means Unknown. |
| Claude Code changes hook payloads | Contract tests on recorded payloads. `versioncheck` minimum. Unknown on parse failure. |
| A member disables all hooks | Detected (no activity within a grace period while the pane is alive). Card shows Unknown with the reason. |
| Exclusion of AGENTS.md or imports unproven (E12/E13) | Offered as non-excludable until spike T017 proves otherwise (FR-007). |
| Two workspaces or name ambiguity | Host-wide active lock. `rub_<ws>_<member>` naming, unambiguous because slugs have no `_`. Ownership tags are authoritative. |

## Complexity Tracking

None. No constitution violations to justify.
