# Implementation Plan: Desktop app — local server, start at login, proxied connections

**Branch**: `015-desktop-local-server` | **Date**: 2026-11-03 | **Spec**: [spec.md](spec.md)
**Input**: Feature specification from `specs/015-desktop-local-server/spec.md`

## Summary

A tray / menu-bar app (`rubban.desktop`, pystray) that starts, stops and restarts the existing
service for the board alone, registers it to start at sign-in (LaunchAgent / systemd user unit),
and opens the board. The service gains an access gate in front of every route (blocked peers,
proxied-only mode, required HTTPS and an expected public host for trusted proxies), an in-memory
ledger of recent peers, live reload of those settings, restart in place, and an owner-only
Server settings page on the board with matching `rub server` / `rub autostart` commands. Apps are
self-contained bundles of a relocatable CPython with Rubban installed: a zipped `.app` for macOS
arm64 and a `.deb` for Ubuntu 26.04 x86-64. release-please keeps a release PR and changelog on
`main`; merging it tags, builds both apps and attaches them. Linux becomes a supported host.

## Technical Context

**Language/Version**: Python 3.14 (uv), TypeScript/React (board, Vite)
**Primary Dependencies**: existing (FastAPI, uvicorn, Typer, platformdirs, …); new: `tomlkit`
0.15.2 (MIT); `desktop` extra: `pystray` 0.19.5 (LGPL-3.0), `pillow` 13.0.0 (MIT-CMU), on macOS
`pyobjc-framework-Quartz` 13.0 (MIT), on Linux `python-xlib` 0.33 (LGPL-2.1+), `six` 1.17.0 (MIT).
Versions checked on PyPI 2026-11-03.
**Storage**: `rubban.toml` (new `[access]` section); in-memory peer ledger; login files in the
user's own start-up folders.
**Testing**: pytest (few: gate rules, settings round-trip, registration file content);
board tsc/eslint/build; manual run of built apps on macOS and in an Ubuntu container.
**Target Platform**: macOS 14+ Apple silicon; Ubuntu 26.04 x86-64.
**Project Type**: CLI + local web service + board + desktop tray app.
**Performance Goals**: the gate adds one dict lookup and a few comparisons per request; ledger
bounded at 100 peers.
**Constraints**: Constitution VIII (private listeners, auth on every endpoint), X (no private
data), XI (catalogue strings, every locale); GitHub Free private-repo minutes.
**Scale/Scope**: one host, a few users.

## Constitution Check

| Principle | Status |
|---|---|
| I Official CLI, credentials untouched | Pass. Login start runs after sign-in so the user's own Claude sign-in is used; nothing copies credentials; no pre-login daemon. |
| II Members not Rubban's | Pass. Only Rubban-owned files: settings file, login files in the user's start-up folders (marked, removed only with the marker). |
| III One member, one context | Pass. Unchanged. |
| IV Permissions stand | Pass. Unchanged. |
| V Truthful state | Pass. Tray and Server settings show observed state (pidfile + bound addresses, ledger), "unknown" when unreadable; claims from forwarded headers labelled as claims. |
| VI Real sessions | Pass. Stopping the server or the login job never stops tmux (`KillMode=process`, `AbandonProcessGroup`); restart in place keeps agents. |
| VII Documented interfaces | Pass. launchd/systemd/XDG documented interfaces; platform facts labelled in research.md. |
| VIII Private by default | Pass. Listening still private-only (picker offers only private addresses, model refuses others); gate refusals happen before, and never instead of, sign-in; Server settings owner-only with password. |
| IX Generic tool | Pass. No hostnames or addresses in code; placeholders in docs. |
| X Public-safe repo | Pass. Examples use `example.net` and RFC 1918 placeholders; CI runs gitleaks and the private-data check. |
| XI Multilingual | Pass. Board page and tray strings in every locale (Arabic composed by the i18n specialist). |
| XII Every screen | Pass. Server settings page mobile-first, tokens, labelled controls. |
| Platform Constraints | **Amendment (v1.9.0)**: add Ubuntu 26.04 x86-64 as a tested host; the desktop app is bound by XI/XII where it shows text. Requested by the maintainer in this feature. |
| Development Workflow (no commit/push) | **Amendment (v1.9.0)**: release automation may commit the version bump and changelog, and tag, only when the maintainer merges a release PR it opened. |

## Project Structure

### Documentation (this feature)

```text
specs/015-desktop-local-server/
├── spec.md  plan.md  research.md  data-model.md  quickstart.md
├── contracts/api.md  contracts/cli.md
└── checklists/requirements.md
```

### Source Code

```text
src/rubban/
├── netif.py                  # new: (interface, address) on macOS/Linux (research D9)
├── autostart.py              # new: login registration per OS (research D5)
├── config/models.py          # [access] section; Service.accepted_origins
├── config/service_file.py    # new: tomlkit edits of rubban.toml, validated, atomic
├── service/access.py         # new: AccessGate ASGI middleware + PeerLedger (research D7)
├── service/server_routes.py  # new: /api/v1/server routes (contracts/api.md)
├── service/app.py            # mount gate and routes; public_url in origin checks
├── service/runner.py         # netif for "private"; settings reload; restart in place; supervised-start limit
├── service/files.py          # xdg-open on Linux
├── cli/server.py             # new: `rub server …`
├── cli/autostart.py          # new: `rub autostart …`
├── cli/__init__.py           # register groups; --version
└── desktop/                  # new: __init__.py, __main__.py, tray.py, locale.py, icon.py
board/src/app/ServerSettings.tsx  # new page (route "server"), owner only; menu entry
i18n/{en,ar}/{board,cli}.json     # server.* and desktop.* keys
scripts/desktop/build.py          # new: .app zip (macOS) / .deb (Linux)
.github/workflows/ci.yml, release.yml; release-please-config.json; .release-please-manifest.json; CHANGELOG.md
docs/: decisions.md (D-37…D-40), dependencies.md, desktop.md (new); deploy/README.md (remote proxy); README.md
.specify/memory/constitution.md   # v1.9.0
tests/                            # additions in existing per-area files + test_access.py
```

**Structure Decision**: extend the single Python package and the board; the desktop app is a
module of the same package so the bundle needs one install.

## Design notes

- **Gate placement**: `AccessGate` wraps the FastAPI app as outermost ASGI middleware, so HTTP and
  WebSocket scopes both pass through it before routing, cookies or sign-in. It reads
  `board.service` each call, so a reload takes effect at once.
- **Origin of a request through the gate**: unchanged `proxyheaders.resolve`; the gate uses the
  same resolution for its host/proto checks.
- **Settings writes**: `service_file.update(path, fn)` loads with tomlkit, applies `fn` to the
  document, validates with `Service.model_validate(doc.unwrap())`, writes atomically 0600, and
  returns the new `Service`. The board routes then set `board.service` to it.
- **Lock-out check** (`PUT /server/listen`): the requester is "kept" when it comes through a
  trusted proxy whose own connection reaches a kept address, or when its local socket address
  (`scope["server"]`) is among the new addresses (or "private" covers it).
- **Tray**: status thread every 2 s (`runner.running_pid`, `addresses_file`), actions in worker
  threads calling the same functions as the CLI (`board_only(detach=True)` equivalent without
  printing, `runner.stop`, `autostart.*`, `service_file` for reset). Menu labels are callables so
  they refresh.
- **Restart from tray/CLI when supervised**: `launchctl kickstart -k gui/<uid>/rubban.server`,
  `systemctl --user restart rubban.service`; otherwise stop + detached start.
- **Release PR checks**: none run (GITHUB_TOKEN-opened PR); accepted, as it touches only versions
  and the changelog.

## Complexity Tracking

| Item | Why needed | Simpler alternative rejected because |
|---|---|---|
| Bundled CPython instead of a frozen binary | Rubban relaunches its own interpreter with `-m` in five places | A `-m` dispatcher in a frozen binary changes every one of them |
| Supervised-start limit file on macOS | launchd has no restart burst limit; FR-012 needs one | Unlimited 15 s restarts of a broken config fill the log forever |
