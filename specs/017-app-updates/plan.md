# Implementation Plan: App updates from public releases

**Branch**: `017-app-updates` | **Date**: 2026-12-02 | **Spec**: [spec.md](spec.md)
**Input**: Feature specification from `specs/017-app-updates/spec.md`

## Summary

The desktop app checks the public release page of `github.com/IbdaaSolutions/rubban` with one anonymous request.
Checks are off until the user agrees at first start. It runs at start and then daily. The Rust Mac app
can download its own file, check it against `SHA256SUMS` (and the developer team signature once D-45
lands), swap itself in place with a rollback, and restart its server without touching agents. The
Python app only tells the user, with the next step that fits how it was installed. Settings live in
their own `updates.toml`. The board shows and changes them through three routes that both
services serve. The desktop app is the only process that reaches the internet; the constitution is
amended to allow exactly that.

## Technical Context

**Language/Version**: Rust (workspace toolchain in `rust/`), Python ≥ 3.14, TypeScript (board).
**Primary Dependencies**: none new. Rust uses `reqwest` (blocking, rustls; already in
`rubban-core`) and `sha2` (already in `rubban-core`); macOS `ditto` and `codesign` run with fixed
argv. Python uses `httpx` (already a dependency). The board uses React and i18next as today.
**Storage**: `<config>/updates.toml`; `<state>/updates.json`,
`<state>/updates-request`, `<state>/updates/` ([data-model.md](data-model.md)).
**Testing**: `cargo test --workspace --locked`, `uv run pytest`, board `tsc`/`eslint`. A few tests
only: version selection and file matching (one table test per port), checksum refusal, settings
validation and route rights, the swap and rollback against a temporary folder holding a fake
`.app`. The rest is measured by hand through [quickstart.md](quickstart.md).
**Target Platform**: macOS on Apple silicon for installing (Rust). macOS and Ubuntu 26.04 for
notify-only (Python).
**Project Type**: desktop app + local service + web board.
**Performance Goals**: offer within 1 min of start (SC-001); install to board back under 2 min
(SC-002); an unreachable host adds no more than 2 s to start (SC-004). The check runs on a worker
thread with a 10 s timeout.
**Constraints**: zero requests while checks are off; no token; no data about the user;
nothing ever killed by name or pattern (only the pid the app started).
**Scale/Scope**: one request a day per install, plus Check now. Three app files per release.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Status | How |
|---|---|---|
| I. Official CLI only, credentials untouched | Pass | Updating Rubban doesn't touch Claude Code, its settings or its sign-in. No credentials exist in this feature. |
| II. Members not Rubban's to change | Pass | Nothing in member folders. |
| III, VI. One member one context; real sessions | Pass | Agents keep running in tmux through the swap (U7, measured in quickstart 3). |
| IV. User's permissions stand | Pass | No Claude Code permission is involved. |
| V. Truthful state | Pass | Settings show the real last check time and result, "checked, not signed" until D-45, and "could not check" rather than "up to date" on failure. |
| VII. Documented interfaces first | Pass | GitHub's documented releases API (measured, U1). `codesign` and `ditto` are documented macOS tools. |
| VIII. Private by default | Pass | No new listener. New routes need a signed-in session and Origin checks; changes need Server settings rights. No workspace data is sent anywhere (U1). |
| IX. Generic tool | Pass | The repository is a constant of the product, not user config. |
| X. Public-safe repository | Pass | No identity, team ID or token in the repo. The team ID is read from the running app at run time. |
| XI, XII. Multilingual; every screen | Pass with work | `updates.*` keys in `en` and `ar` in the same change. The Updates section and notice follow the board's existing layout on phone and desk. |
| Platform constraints: "Network reach beyond the host is limited to the user's private network" | **Fails until amended** | Amendment below, approved by the maintainer before any code is written (FR-022). |
| Development workflow: few tests, versions checked | Pass | No new dependency. Versions of `reqwest`, `sha2` and `httpx` are already pinned in the lock files. |

### Amendment (constitution 1.9.0 → 1.10.0, MINOR)

Add to Platform Constraints, after the local-first bullet:

> - One exception to the reach limit: the desktop app MAY ask the project's own public release
>   page whether a newer version exists, and download a release the user chose to install or that
>   the user's update settings say to download. It sends no credentials and nothing about the user,
>   the computer or the workspace. It is off until the user turns it on, and turning it off stops
>   every such request. The core (start, stop, status, attach, board) MUST work the same when the
>   release page cannot be reached.

The amendment comes with a Sync Impact Report entry and a `docs/decisions.md` record (D-46). The
amendment and D-46 are the first task, so the gate is cleared before code depends on it.

## Project Structure

### Documentation (this feature)

```text
specs/017-app-updates/
├── spec.md
├── plan.md              # this file
├── research.md          # U1–U10
├── data-model.md
├── quickstart.md
├── contracts/
│   └── updates-api.md   # board API + menu-bar items
└── checklists/requirements.md
```

### Source Code (repository root)

```text
rust/crates/rubban-core/src/
├── updates.rs                 # NEW: settings/state types, release selection (U1, U2, U8),
│                              #      checksum check (U3), state/request files (U5)

rust/crates/rubban-desktop/src/
├── updater.rs                 # NEW: schedule (start + 24 h + request file), download,
│                              #      codesign team check, swap + rollback (U6), first-start ask
├── main.rs                    # start: finish/rollback an install marker; new UserEvents
├── tray.rs                    # Updates menu part; restart server after an update (U7)
└── server.rs                  # unchanged API, used for the post-update restart

rust/crates/rubban-service/src/
└── updates_routes.rs          # NEW: GET /api/v1/updates, PUT …/settings, POST …/request

src/rubban/
├── updates.py                 # NEW: the same selection, settings and state as rubban-core
├── desktop/tray.py, __main__.py   # notify-only check, menu items, first-start ask
└── service/updates_routes.py  # NEW: the same three routes

board/src/app/
├── ServerSettings.tsx         # Updates section
└── UpdateNotice.tsx           # NEW: small notice for every signed-in user

i18n/en/…, i18n/ar/…           # updates.* and desktop.updates.* keys
.specify/memory/constitution.md, docs/decisions.md (D-46), docs/desktop.md
```

**Structure Decision**: the shared logic sits in `rubban-core` (Rust) and `rubban/updates.py`
(Python) beside `versioncheck`. The network and installing sit only in the desktop apps. The board
routes sit in each service next to `server_routes`.

## Phases (for /speckit-tasks)

1. **Gate**: the constitution amendment and D-46. **T001**, measured on a throwaway install with
   an ad-hoc build: an app downloaded by our client opens with no quarantine prompt, the in-place
   rename works while running, and 3 agents survive the swap and the server restart (U6, U7).
   If T001 fails, stop and come back to the maintainer before building the installer.
2. **Core** (both ports): settings, state, version selection, checksum check, plus the table tests.
3. **Board and routes**: both services' routes, the Updates section and notice, the i18n keys.
4. **Rust desktop**: scheduler, first-start ask, menu, download, verify, swap, rollback,
   post-update server restart.
5. **Python desktop**: notify-only check and menu, next step by install type.
6. **Docs and checks**: `docs/desktop.md` Updates section, the quickstart run, the profile checks.

## Complexity Tracking

| Item | Why needed | Simpler option rejected because |
|---|---|---|
| Constitution amendment | The spec's core needs one request outside the private network | No updates at all, or a token-gated private feed, both rejected by the maintainer |
| Rollback with a watching old process | A failed new version must not leave the user without an app (FR-011) | Swap-and-hope leaves a broken app on a bad release, which is unrecoverable without a terminal |
| Same routes in both services | The board is shared by both ports | Rust-only routes would show broken settings on the Python app |
