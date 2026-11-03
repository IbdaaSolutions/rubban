# Tasks: Desktop app — local server, start at login, proxied connections

**Input**: `specs/015-desktop-local-server/` (spec, plan, research, data-model, contracts, quickstart)

**Tests**: Few (CLAUDE.md). Add to existing per-area files; one new file `tests/contract/test_access.py`
for the gate (a new area). No break-the-code proofs.

Format: `[ID] [P?] [Story] Description`. `[P]`: parallel with the tasks around it.

---

## Phase 1: Setup and Linux fixes (blocks everything)

- [x] T001 Constitution v1.9.0 (Sync Impact Report): Platform Constraints add Ubuntu 26.04 x86-64
  as a tested host and bind the desktop app to XI/XII where it shows text; Development Workflow
  allows release automation to commit the version and changelog and tag when the maintainer merges
  its release PR. `docs/decisions.md` D-37 (desktop app shape, research D1–D3), D-38 (login start,
  D5), D-39 (access gate and Server settings, D7), D-40 (releases, D11), D-41 (Linux host, tmux 3.6,
  D13); amend D-07.
- [x] T002 Linux fixes from research D13:
  - `src/rubban/versioncheck.py`: tmux minimum 3.6 (comment: re-measured on Ubuntu 26.04); update
    `tests/unit/test_versioncheck.py` if it pins 3.7.
  - `src/rubban/service/runner.py` `board_sockets`: `sock.listen()` right after `bind`.
  - `src/rubban/hostos.py` (new): `interface_addresses() -> list[tuple[str, str]]` (interface,
    address) from `/sbin/ifconfig` on macOS and `ip -o addr show` on Linux, and `open_argv`;
    `runner.listen_addresses` uses it.
  - `src/rubban/service/files.py` / app `file_open`: `xdg-open` on Linux, `open` on macOS.
  - Tests: composer Remote Control tests pin the Claude version they assume (no dependency on the
    installed `claude`); prs env test also ignores `LC_CTYPE`.
  - Investigate `test_sc007_hook_cost_with_service_stopped_or_hung` on Linux and fix the cause.
- [x] T003 Version: `pyproject.toml` `0.1.0`, `board/package.json` and lock `0.1.0`; `rub --version`
  from `importlib.metadata`; `tomlkit` dependency; `desktop` optional extra (pystray, pillow,
  pyobjc-framework-Quartz on darwin, python-xlib on linux); `uv lock`. `docs/dependencies.md`.

## Phase 2: Foundational — settings model and file writes

- [x] T004 `src/rubban/config/models.py`: `AccessCfg` (`mode`, `public_url`, `require_https`,
  `blocked`) per data-model.md with its error codes; `Service.access`; `Service.accepted_origins()`
  (allowed_origins + public_url). `examples/rubban.example.toml` gains the commented `[access]`
  section.
- [x] T005 `src/rubban/config/service_file.py` (new): `update(path, change) -> Service` with tomlkit,
  validate, atomic owner-only write; `reset_network(path)`. One unit test in
  `tests/unit/test_config.py`: comments survive an edit, an invalid edit writes nothing.

## Phase 3: US3 + US4 — access gate, ledger, Server settings (service)

- [x] T006 [US3] `src/rubban/service/access.py` (new): `PeerLedger` (100 peers) and `AccessGate` ASGI
  middleware per research D7 for `http` and `websocket`; `local` = loopback or an own address
  (`hostos`). Mounted outermost in `create_app`; origin checks use `accepted_origins()`.
- [x] T007 [US3] Settings reload: the serve loop reloads `rubban.toml` when its mtime changes
  (keeping the bound listen) and replaces `board.service`; a reload error is logged and the old
  settings kept.
- [x] T008 [US4] Restart in place (research D6): `Board.request_restart()` sets a flag and the stop
  event; `run_foreground` `os.execv(sys.executable, sys.orig_argv)` after cleanup.
- [x] T009 [US3][US4] `src/rubban/service/server_routes.py` (new) per contracts/api.md: GET, PUT access,
  POST peers, PUT listen (lock-out check), POST restart; owner + password + audit. Registered from
  `create_app`.
- [x] T010 [US3] `tests/contract/test_access.py`: (1) untrusted peer's forwarded headers ignored and
  flagged; trust applies on next request; (2) proxy_only refuses a direct LAN peer but serves
  loopback; require_https and wrong_host refuse a trusted proxy's request; a blocked peer's
  WebSocket upgrade is refused; refusals happen before sign-in and still need sign-in when
  allowed; (3) the server routes refuse a non-owner and a wrong password, and listen refuses a
  public address.

## Phase 4: US3 + US4 — board page

- [x] T011 [P] [US3][US4] `board/src/app/ServerSettings.tsx` (route `server`, owner only, entry in
  the owner's menu beside Readiness): Listening (choice, address checklist with interface names,
  port, now / after restart, Restart server now), Access (mode, public address, require HTTPS),
  Connections (peer table, flags, Trust / Stop trusting / Block / Unblock, a warning before
  blocking a trusted proxy), password asked once per visit, polled every 3 s, mobile-first,
  logical properties, LTR islands for addresses. `board/src/api.ts` types and calls.
- [x] T012 [P] [US3][US4] i18n: `board:server.*` keys, en and ar (Arabic composed by the i18n
  specialist), parity script passes.

## Phase 5: US2 — start at login

- [x] T013 [US2] `src/rubban/autostart.py` (new) per research D5 and data-model.md: macOS LaunchAgent
  (plistlib) and Linux systemd user unit for the server; app login item (LaunchAgent / XDG
  autostart); `status()`, `enable()`, `disable()`, `start()`, `stop()`, `restart()` that go
  through launchctl / systemctl when registered and the runner otherwise; marker check before
  removal; supervised-start limit on macOS (service side, `RUBBAN_SUPERVISED`).
- [x] T014 [US2][US4] `src/rubban/cli/server.py` (both the `rub server` and `rub autostart` groups) per contracts/cli.md;
  `cli:autostart.*`, `cli:server.*` strings in en and ar.
- [x] T015 [US2] Tests in `tests/unit/test_listen.py` (the nearest existing unit file): the
  generated plist / unit content (KeepAlive SuccessfulExit false, AbandonProcessGroup,
  KillMode=process, Restart=on-failure, no shell, PATH captured) and that `disable` removes only a
  file with Rubban's marker. launchctl / systemctl are not run in tests.

## Phase 6: US1 — desktop app

- [x] T016 [US1] `src/rubban/desktop/` (new): `__main__.py` (`--no-tray`; later `--at-login`, T023), `tray.py` (pystray menu per
  FR-002, labels as callables, status thread 2 s, actions in worker threads), `locale.py`
  (research D12), `icon.py` (Pillow-drawn icon, running / stopped variants). Fallback to opening
  the board when no tray can start (FR-008). `cli:desktop.*` strings in en and ar.
- [x] T017 [US1] `scripts/desktop/build.py`: board build, wheel, standalone CPython copy, install with
  the desktop extra, `bin/rub` and launcher; macOS `.app` (Info.plist; `LSUIElement` until T023 made it a
  regular app with a window; icns via `iconutil`, ad-hoc sign) zipped; Linux `.deb` (`/opt/rubban`, `/usr/bin/rub`,
  `/usr/bin/rubban-desktop`, `.desktop` file, icon, `Depends: tmux`). Output in `dist/` (ignored).
- [x] T018 [US1] Build and run the macOS app on this Mac (start, open board, quit keeps server, login
  start on/off); build the `.deb` in an Ubuntu 26.04 container and run `rub` and the desktop app
  (`--no-tray` and Xvfb tray) there.

## Phase 7: US5 — CI and releases

- [x] T019 [P] [US5] `.github/workflows/ci.yml` (PRs and pushes to main, `ubuntu-26.04`: uv, ruff,
  pyright, pytest, board install/tsc/eslint/vitest/build, i18n parity, private-data check,
  gitleaks with the repo config; tmux installed).
- [x] T020 [P] [US5] `release-please-config.json`, `.release-please-manifest.json`, `CHANGELOG.md`,
  `.github/workflows/release.yml` per research D11 (release-please v5; build on `macos-15` and
  `ubuntu-26.04` only when a release is created; artifacts 1 day; attach with `SHA256SUMS` only
  after both pass). Actions pinned to the checked major versions.

## Phase 8: Docs and finish

- [x] T021 [P] Docs: `docs/desktop.md` (install, first open on macOS, login start, Linux tray
  notes, linger as the user's own step), `deploy/README.md` section "A reverse proxy on another
  machine" (placeholders only), README links, `docs/releasing.md` (one-time repo setting,
  costs).
- [x] T022 Run every Project-profile check and the full suite on macOS and in the Ubuntu 26.04
  container; `scripts/check_private_data.py` and gitleaks clean; ready to commit.

## Phase 9: After first use (maintainer, 2026-11-03)

- [x] T023 [US1] macOS app window (FR-001a): `src/rubban/desktop/window.py` (pywebview), the app's
  own Server menu and ⌘, (`appmenu.py`), one copy at a time (`single.py`), menu-bar updates on the
  main thread, the board's icon (`icon.py`), a compiled launcher so macOS names the app Rubban
  (`scripts/desktop/launcher_macos.c`), the login shell's PATH for the server it starts.
- [x] T024 [US1][US4] A server from another Rubban install: the service records its version and
  interpreter (`runner.running_install`, `foreign_version`); the app names it and offers to
  restart it; one test in `tests/unit/test_listen.py`.

## Follow-ups (review cycle 11, 2026-11-03; logged, not done in this branch)

- [ ] F01 Linux tray menu: bundle a menu-capable pystray backend (GTK via PyGObject) or a
  click-to-pick list, so FR-002, FR-010 and FR-034 work from the Linux app (spec Assumptions).
- [ ] F02 Linux without zenity: refuse "Start server at login" and "Reset network settings" from
  the tray (no way to show the file and command first, FR-011) and say so, instead of treating
  the click as consent; show failures somewhere visible (today stderr only).
- [ ] F03 akhiq Project profile: add the 015 files row; add tests/contract/test_access.py to R8
  and the autostart/settings-file tests in tests/unit/test_listen.py to R6.
- [ ] F04 Board end-to-end test for `/-/server` (en and ar, phone width, axe AA).
- [ ] F05 Desktop interstitial page (window.py `_page`): follow the system light/dark theme
  instead of fixed colours.
- [x] F06 release-please's TOML updater changes nothing in `uv.lock` (MEASURED on the first run:
  "No entries modified"), so that entry is gone; the lock's own Rubban version follows `uv lock`.
- [ ] F07 Verify the gitleaks download by checksum. (The versions were checked upstream on
  2026-11-03 and recorded in research D15; setup-uv is pinned to v10.3.3.)
- [ ] F08 Log a canonical or truncated address for untrust/unblock (not the raw request string).
- [ ] F09 Cache the Server settings page's interface listing (~60 s); word "interfaces changed"
  apart from "restart needed" for `listen.host = "private"`.
- [ ] F10 Say on the page that requests from this computer cannot be told apart from a trusted
  proxy running on it (spec edge case).
- [ ] F11 `rub server show`: print every bound and failed address, not one URL; `untrust` and
  `unblock` say when nothing matched.

- [ ] F12 Clear the "crashed too often" record on any successful start or a deliberate stop, not
  only on a supervised start (`rub up` after a crash loop, then `rub down --board`, still says it).
- [ ] F13 `rub autostart app on` from the bundled `rub`: export `RUBBAN_APP_LAUNCHER` in the
  bundle's `rub` launchers (today only the app itself sets it), or drop the CLI claim from docs.
- [ ] F14 Turning "Start server at login" on again while a server runs under the job restarts it;
  skip the unload when the job file is unchanged, or say so in the question.
- [ ] F15 Login-shell PATH: try a non-interactive login shell first, cache it for the run, and say
  so when PATH could not be taken (a slow or blocking shell start delays the window up to 10 s).
- [ ] F16 FR-028 for `rub server …` edits: log which settings changed when the server reloads them.
- [ ] F17 Read the server's PID once per tray poll (three `ps` runs every 2 s today); show the
  listening "after restart" value from the save reply on the board; remove the unreachable
  macOS `osascript` branch of `tray.confirm`; record in research that `appmenu.py` uses
  pywebview 6.2.1 internals (re-check on upgrade) and that package metadata is English only.
- [ ] F18 Before "Start server at login" stops a server running outside the job, say so in the
  question (one key, en and ar): it is stopped and started again under the job; agents keep
  running (spec edge case).
- [ ] F19 Spec US5 Independent Test says a `feat:` merge shows a minor bump; before 1.0 the
  config makes it a patch (docs/releasing.md is right). Align the spec.
- [ ] F20 docs/desktop.md install intro mentions Linux tray menu items the tray cannot show yet
  (no menu); move that sentence under F01/F02.
- [x] F21 A trusted proxy saved in IPv4-mapped form (or a mapped range) never matched, because
  peers are compared as IPv4: saved entries are now compared the same way
  (`models.canonical_network`).
- [x] F22 FR-028 "what": log the new access values (`mode=…`, `require_https=…`), not only key names.
- [x] F23 `autostart._run`: a missing `systemctl` (non-systemd Linux) is a message, not a traceback.
- [x] F24 `Access.refresh_own`: after a failed first listing, retry at most every
  `OWN_ADDRESSES_EVERY`, not on every request.
- [x] F25 research.md drift: D3 (no `LSUIElement` since FR-001a), D6 (execs `-m rubban.service`,
  per D14 4), D9 (`hostos.py`, not `netif.py`). Polish: `rub --version` without importing the
  service; a one-button notice instead of OK/Cancel for messages; mention systemd's wanted-by link
  in docs; `aria-invalid` on the radios, not the fieldset; type `setServerListen` as `ServerView`.
