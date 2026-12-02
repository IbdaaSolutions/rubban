# Research: 015 desktop app, local server, start at login, proxied connections

Labels: MEASURED (source, date), INFERRED, GUESSED (Constitution VII).

## D1. Desktop shell: a tray / menu-bar app, the board stays in the browser

- **Decision**: a Python tray app (`pystray`) inside the Rubban package (`rubban.desktop`). Its menu
  controls the server; every setting with text input lives on the board's new Server settings
  page.
- **Rationale**: the board already is the multilingual, RTL, accessible, phone-ready interface
  (XI, XII). A native settings window would duplicate it, and Tk cannot lay out Arabic properly.
  Native menus (AppKit on macOS) do shape Arabic. Codex recommended this (2026-11-03).
- **Alternatives**: pywebview (adds a webview stack, GTK/Qt on Linux), Tauri (Rust plus a Python
  sidecar), Electron (large runtime). All rejected for size and a second UI stack.
- MEASURED 2026-11-03, macOS 27.2 arm64, Python 3.14.4: `pystray` 0.19.5 runs its darwin backend
  (pyobjc 13.0) and shows an Arabic menu item; `Icon.stop()` from a timer thread ends `run()`.

## D2. Self-contained apps: a relocatable Python inside the bundle, no freezing

- **Decision**: each app carries a copy of the standalone CPython 3.14 that `uv python install`
  provides, with the Rubban wheel (board built in) and the `desktop` extra installed into it.
  The app's launcher and a bundled `rub` run that interpreter with `-P -m …`.
- **Rationale**: Rubban launches its own interpreter for the service (`sys.executable -m
  rubban.service`), the hook forwarder, the status-line wrapper and the console. A frozen
  binary (PyInstaller) has no `-m`; a real interpreter keeps every one of those paths unchanged.
  The standalone builds are relocatable by design (INFERRED from python-build-standalone's
  documented `install_only` layout; verified by running the built app from another folder).
- **Alternatives**: PyInstaller / py2app / Briefcase (each needs a `-m` dispatcher and a second
  code path for every self-launch), requiring a separate `uv tool install` (not self-contained).

## D3. Packaging per OS

- **macOS**: `Rubban.app` (Info.plist; with `LSUIElement` and no Dock icon until FR-001a made it a regular app with a
  window), zipped; ad-hoc signed
  (`codesign -s -`), not notarised. First open needs the user's approval (right-click → Open, or
  System Settings → Privacy & Security). Never advise turning Gatekeeper off.
- **Linux**: a `.deb` for Ubuntu 26.04 x86-64: `/opt/rubban/` (python + launcher),
  `/usr/bin/rub` and `/usr/bin/rubban-desktop` links, `rubban.desktop` and an icon. `Depends: tmux`.
- **Icon**: drawn at build/run time with Pillow from simple shapes (no third-party artwork).
- **Script**: one `scripts/desktop/build.py` for both, run on the target OS (cross-building a
  bundled interpreter is not possible).

## D4. Linux tray availability

**Found in review (2026-11-03), MEASURED from pystray 0.19.5's source:** the `xorg` backend sets
`HAS_MENU = False`; it shows the icon and runs the default item on a click, but no menu. The
Linux app is therefore icon + click-to-open-board until a menu-capable backend is bundled.

- **Decision**: pystray's `xorg` backend (`python-xlib`, pure Python). If no display or tray can be
  used, the app opens the board instead and says the tray is unavailable (FR-008).
- **Rationale**: the AppIndicator backend needs PyGObject built against the system's libraries,
  which a bundled interpreter cannot use. INFERRED: GNOME without an extension shows no XEmbed
  tray; KDE Plasma, XFCE, Cinnamon and MATE do.

## D5. Start at login

- **Decision**: per-user registration only.
  - macOS: `~/Library/LaunchAgents/rubban.server.plist`, loaded with `launchctl bootstrap
    gui/<uid>`, removed with `launchctl bootout`. `RunAtLoad`, `KeepAlive {SuccessfulExit:
    false}` (a crash restarts; a deliberate stop, which exits 0, does not), `ThrottleInterval 15`,
    `AbandonProcessGroup true` (stopping the job never signals tmux), `ProcessType Interactive`.
  - Linux: `~/.config/systemd/user/rubban.service`, `systemctl --user enable --now`.
    `Restart=on-failure`, `RestartSec=5`, `StartLimitIntervalSec=300`, `StartLimitBurst=5`,
    `KillMode=process` (stopping the unit kills only the service, never the tmux server it
    spawned into its cgroup).
  - Open app at login: macOS `rubban.app.plist` running the app launcher; Linux
    `~/.config/autostart/rubban.desktop`.
- **Crash limit on macOS**: launchd has no burst limit, so the service itself keeps a small record
  of recent starts under supervision (`state/supervised-starts.json`); a sixth start within five
  minutes exits 0 (stops launchd restarting it) and records "failed: restarting too often" for the
  app and `rub autostart status`.
- **Environment**: the job runs with the `PATH` (and any `RUBBAN_*` folder overrides) the user had
  when turning it on, shown before writing. Shell profiles are never sourced.
- **Why not before sign-in**: the user's Claude sign-in (macOS login Keychain) and session are not
  there yet; copying credentials is forbidden (I). Linux `loginctl enable-linger` is documented as
  the user's own advanced step.
- **Starting/stopping when registered**: Start uses `launchctl kickstart` / `systemctl --user
  start`, so the server runs supervised; Stop sends the service SIGTERM (exit 0), as `rub down
  --board` does; Restart is a stop then a start.

## D6. Restart in place

- **Decision**: a board "Restart server now" sets the serve loop's stop event with a restart flag;
  after a clean shutdown (sockets closed, lock fd closed) the process `os.execv`s
  the canonical service command (`autostart.service_command()`, D14 4). The PID stays the same, so launchd/systemd see no exit,
  and the pidfile is rewritten by the new image. Agents in tmux are untouched.
- MEASURED (Python docs): descriptors are non-inheritable by default, so the lock is released on
  exec.

## D7. Access gate (proxied connections)

- **Decision**: a pure ASGI middleware (`service/access.py`) in front of the app, for `http` and
  `websocket` scopes alike, deciding before any route (so before sign-in):
  1. TCP peer in `access.blocked` → refuse `blocked`.
  2. Mode `proxy_only` and the peer is neither a trusted proxy nor this computer → refuse
     `direct_refused`.
  3. Peer is a trusted proxy: `require_https` and forwarded proto ≠ https → refuse `not_https`;
     `public_url` set and forwarded host ≠ its host → refuse `wrong_host`.
  4. Otherwise served. Every decision updates the peer ledger.
  Refusals are a bare `403` with a fixed body (HTTP) or a close before accept (WebSocket); they
  reveal nothing about the board.
- **"This computer"**: a loopback peer, or a peer equal to one of this machine's own addresses
  (read with the interface list of D9). A local reverse proxy is indistinguishable from a local
  browser (already noted for `open_locally`).
- **Peer ledger**: in memory, at most 100 peers, least recently seen evicted; fields in
  data-model.md. Nothing is written to disk or logs; empty after a restart.
- **Live reload**: the service re-reads the settings file when its mtime changes (checked each
  reconcile tick, 2 s) and after its own saves, replacing `board.service`; listening settings
  still apply only on restart (they are what was bound).
- **Alternatives**: reusing `allowed_origins` as a host check (it is not one: Codex); trusting
  addresses from `X-Forwarded-For` (never: spoofable).

## D8. Writing the settings file

- **Decision**: `tomlkit` (MIT, 0.15.2, checked on PyPI 2026-11-03) edits `rubban.toml` in place,
  keeping the user's comments; the result is validated with the `Service` model before an atomic
  owner-only write. A missing file is created with only the changed keys.
- **Alternatives**: `tomli_w` rewrite (loses the commented example the user copied); a second
  "managed" file (two sources of truth).

## D9. Interfaces and private addresses on Linux

- MEASURED 2026-11-03, Docker `ubuntu:26.04`: `/sbin/ifconfig` is absent by default (net-tools not
  installed); `ip` (iproute2) is present. **Decision**: `rubban/hostos.py` lists `(interface,
  address)` from `ifconfig` on macOS and `ip -o addr show` on Linux; `listen = "private"` and the
  Server settings picker both use it.

## D10. Platform-specific actions on Linux

- "Open on this computer" uses `xdg-open` on Linux, `open` on macOS. Log folder opening likewise.
- Paths come from `platformdirs` (Linux: `~/.config/rubban`, `~/.local/state/rubban`) —
  unchanged.

## D11. Releases within the free Actions allowance

- **Decision**: `release-please` (googleapis/release-please-action **v5.0.0**, checked
  2026-11-03), release type `python`, one version for everything:
  - `pyproject.toml` version (release-please's python updater), `board/package.json` and
    `board/package-lock.json` (`extra-files`, JSON path `$.version`). Version starts at `0.1.0`
    (`.release-please-manifest.json`); `rub --version` reads the installed package metadata.
  - `CHANGELOG.md` written by release-please from Conventional Commits.
  - `ci.yml`: pull requests and pushes to `main`, Ubuntu only: ruff, pyright, pytest, board
    tsc/eslint/build, i18n parity, private-data check, gitleaks.
  - `release.yml`: on push to `main`, the release-please job; only when a release was created,
    `macos-15` (arm64) and `ubuntu-26.04` build jobs upload artifacts (1-day retention), and a
    final job attaches both, plus `SHA256SUMS`, to the release only when both builds passed.
- **Cost** (Codex, from GitHub's billing docs, 2026-11-03): Free includes 2,000 Linux-minute
  equivalents per month for private repositories; macOS minutes cost about ten Linux minutes.
  Apps are built only per release: one macOS build (~10 min ≈ 100 Linux minutes) per release.
  Artifacts/Packages storage on Free is 500 MB shared, hence 1-day retention; release assets do
  not count against it.
- **Settings the maintainer must change once**: Actions → General → "Allow GitHub Actions to create
  and approve pull requests". The default `GITHUB_TOKEN` opens the release PR, and PRs opened by
  it do not trigger `ci.yml` (MEASURED: GitHub docs, "Triggering a workflow from a workflow");
  the release PR only edits version files and the changelog, so that is accepted.
- **Branch protection**: Codex notes private repositories on Free do not enforce protected
  branches; release-please never pushes to `main` directly (it opens a PR and tags on merge), so
  it does not depend on that.
- **Alternatives**: semantic-release / python-semantic-release (release on every merge: a macOS
  build per merge, too costly), a hand-rolled bumper (maintenance).

## D12. Desktop text and locale

- Tray strings are in the `cli` namespace under `desktop.*` (one catalogue, every locale; XI).
- Locale: the first of the computer's preferred languages that has a catalogue folder (macOS
  `AppleLanguages`, else `LC_ALL` / `LC_MESSAGES` / `LANG`), else `en`. No language code is
  checked in code.

## D13. Rubban on Linux today (MEASURED 2026-11-03, Docker `ubuntu:26.04`, arm64 native and x86-64 emulated, Python 3.14.10, tmux 3.6, `main` at fc7c060)

Full suite, no Claude Code installed: 2,180 passed, 45 failed. Causes:

| Cause | Tests | Fix |
|---|---|---|
| Ubuntu 26.04 ships **tmux 3.6**; `MINIMUMS["tmux"]` is 3.7, so `rub up` refuses | ~30 (lead, up/down, reset, latency) | With the minimum at 3.6 in the container, every one of them passes against the real tmux 3.6 — that is the re-measurement VII asks for. **Decision**: lower the tmux minimum to 3.6. |
| Container PID 1 (`sleep`) reaps no orphans, so killed hook owners stay zombies | 3 (hookfwd) | Environment only: run containers with `--init` (CI runners have a real init). |
| Board sockets are bound and the pidfile written **before** `listen()` (uvicorn calls it when it starts serving), so a probe right after start is refused; macOS hides the gap by timing | 3 (up/down) | Real bug on every OS: call `listen()` in `board_sockets` at bind time, so "running" means reachable (as W3 intended). |
| Remote Control state depends on the installed `claude` version (`bridge_env`); with none installed it is "unknown" | 3 (composer) | Tests pin the version they assume instead of reading the machine's `claude`. |
| PEP 538 locale coercion adds `LC_CTYPE` in a C-locale child interpreter | 1 (prs env) | Test ignores `LC_CTYPE` beside macOS's `__CF*`; the allow-list in code is unchanged. |
| A hook's spooled event lost while the service is stopped/hung | 1 (latency SC-007) | Investigate during implementation (Linux timing of the spool write). |
| No `npm` / `gitleaks` in the container | 4 (gate proofs) | Environment only: CI installs both. |
| View-windows test | 1 | Already failing on macOS (known backlog item). |

GitHub-hosted runner images include `ubuntu-26.04` and `macos-15` (arm64) (runner-images repository, checked 2026-11-03).

## D14. Plan review by Codex (2026-11-03): changes adopted

1. **Forwarded host/proto are read as explicit claims**, not through `proxyheaders.resolve`'s
   fallback to the raw `Host`: with a public address set, a trusted proxy's request must carry a
   forwarded host equal to it; with HTTPS required, an explicit forwarded proto `https`. Missing
   counts as refused (`wrong_host` / `not_https`).
2. **One canonical form for addresses**: `ipaddress` parse, IPv4-mapped IPv6 → IPv4, scope id
   dropped — for the ledger key, blocked peers, trusted networks and "this computer".
   `proxyheaders._trusted` uses it too.
3. **Open WebSockets are re-checked**: the gate keeps each accepted WebSocket with its peer; after
   any settings change, one that the new settings refuse is closed (the app sees a disconnect).
4. **Restart in place keeps the lock**: the lock descriptor is made inheritable and its number
   passed in `RUBBAN_SERVICE_LOCK_FD`; the new image adopts it instead of locking again. The
   pidfile and address record are not removed on a restart. The exec is the canonical
   `sys.executable -m rubban.service`, never the CLI's argv. If the exec fails the process exits
   non-zero (a supervisor restarts it).
5. **Turning login start off does not stop the server**: macOS removes the plist without
   `bootout` (the loaded job runs until it stops or the user signs out); Linux `systemctl --user
   disable` and removes the unit file, then `daemon-reload` (a running unit keeps running).
6. **Supervised restart is graceful**: SIGTERM and wait, then `launchctl kickstart
   gui/<uid>/rubban.server` (never `-k`) / `systemctl --user start`. An explicit Start or Restart
   clears the supervised-start record, so recovery after "restarting too often" works.
7. **Lock-out check compares address and port**; a requester through a trusted proxy is warned
   whenever the port or the address the proxy reached changes.
8. **Bundles carry their own launchers**: pip's console scripts (absolute shebangs to the build
   folder) are deleted and replaced by small shell launchers that find the bundled interpreter
   relative to themselves (`rub` beside the interpreter is what `launch/lead.py` looks for).
   Verified by running the app from a different folder with the build folder removed.
9. **Signing**: `codesign --force --deep --sign -` then `codesign --verify --deep --strict`.
   A downloaded (quarantined) ZIP needs the documented first-open approval.
10. **Both lock-file versions** (`$.version` and `$.packages[''].version`) are release-please extra
    files.
11. **Constitution wording**: automation may commit to its own release-proposal branch and tag on
    the maintainer's merge.
12. **Draft, then publish**: release-please creates the release as a draft with its tag
    (`draft: true`, `force-tag-creation: true`); builds check out the tag; the publish job uploads
    every asset and only then publishes the draft. A failure leaves a draft, never a partial
    public release.

## D15. Review cycles after implementation (2026-11-03)

- The gate takes a trusted proxy's host from `X-Forwarded-Host` (or `Forwarded: host=`) and,
  when the request carries neither, from its `Host` header (INFERRED: Nginx Proxy Manager's
  default proxy configuration sets `Host $host` and no `X-Forwarded-Host`; not measured against
  a running NPM). D14's "explicit claims only" is relaxed for the host alone: a peer that is not
  a trusted proxy never reaches the check, and the proxy sets `Host` itself.
- Lock-out checks run against the validated result inside the settings file's lock
  (`service_file.update(accept=…)`), so two changes cannot each pass alone.
- Workflow versions, MEASURED against GitHub on 2026-11-03 (`gh api …/releases/latest` and the
  repositories' tags): actions/checkout v7 (v7.0.1), actions/setup-node v7 (v7.1.0),
  actions/upload-artifact v7 (v7.0.2), actions/download-artifact v8 (v8.0.2),
  googleapis/release-please-action v5 (v5.0.0), gitleaks 8.30.1, Node 26 (LTS 26.13.0).
  astral-sh/setup-uv's latest is v10.3.3 but it publishes no moving major tag past v7, so the
  workflows pin `@v10.3.3` (the first CI run failed on `@v10`).

