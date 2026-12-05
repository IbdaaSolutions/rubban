# Research: App updates from public releases

Labels follow the repository convention: **MEASURED** (run here, date given), **INFERRED** (follows from
code or documentation read here), **GUESSED** (to be measured during implementation).

## U1. Where a check asks, and what it costs

**Decision**: Stable channel: `GET https://api.github.com/repos/IbdaaSolutions/rubban/releases/latest`. <!-- private-data: allow -->
Pre-release channel: `GET …/releases?per_page=10`, newest entry that is not a draft. A
`User-Agent: rubban` header and nothing else: no token, no cookies, no version, and no query string
beyond `per_page=10`. The check follows no redirects, reads at most 1 MB, and gives up after 10 s.
Timeout 10 s for the check.

- MEASURED 2026-12-02: the request answers 200 without a token now the repository is public; without
  a `User-Agent` it answers 403, so the header is required. Body about 9 KB.
- MEASURED: anonymous limit 60 requests an hour per address. A conditional request (`If-None-Match`)
  answers 304 but still counts, so ETags save nothing and are not used.
- INFERRED (GitHub docs): `/releases/latest` never returns drafts or pre-releases, which is the stable
  channel's rule exactly.
- One check a day plus Check now is far below the limit. A 403 or 429 is shown as "Could not check"
  and not retried before the next scheduled time (FR-004).

**Alternatives**: the releases web page or the Atom feed (`/releases.atom`): no file list or checksums,
so a second request would be needed anyway. A mirror on our own host: an operated service, which
the constitution rules out.

## U2. Telling the app files apart

**Decision**: match file names exactly, with `<v>` equal to the release version without the `v`:

| App | File |
|---|---|
| Rust, macOS | `Rubban-Rust-<v>-macos-arm64.zip` |
| Python, macOS | `Rubban-<v>-macos-arm64.zip` |
| Python, Linux | `rubban_<v>_amd64.deb` |

A release offered to an app must carry that app's file **and** `SHA256SUMS`; otherwise nothing is
offered (spec, Edge Cases). MEASURED 2026-12-02 on v0.1.5: all four files are present, with the names
above.

## U3. Checking the download

**Decision**: the file's SHA-256 must equal its line in `SHA256SUMS`, and also the `digest` field
the API gives for that file when the field is present and is a `sha256:` digest (another algorithm is ignored). Once released apps are signed (D-45), the
unpacked Rust app must also pass `codesign --verify --deep --strict` and carry the same
`TeamIdentifier` as the running app (read with `codesign -dv`). If the running app is ad-hoc signed
(no team), the team check is skipped and settings say "checked, not signed" (FR-010).

- MEASURED 2026-12-02: the API returns `digest: "sha256:…"` for each file, and those match
  `SHA256SUMS`.
- Both checksums come from the same host, so they catch corruption and truncation, not a
  compromised release. The signing team check is what proves the build is ours.
- MEASURED: the v0.1.5 release has `immutable: false`. **Recommendation, outside this feature's
  code**: turn on GitHub's immutable releases for the repository, so a published release's files
  can no longer be replaced. That's a repository setting for the maintainer, and it doesn't change
  the release workflow, because files are attached while the release is still a draft (D-40).
- Download URLs are used only if they start with
  `https://github.com/IbdaaSolutions/rubban/releases/download/v<v>/`, and a file over 300 MB is
  refused. The unpacked app must be the one expected: bundle id `io.github.rubban.desktop.rust`
  (from `rust/scripts/make-app.sh`) and the offered version.
- MEASURED: downloads redirect (302) from `github.com/…/releases/download/…` to
  `release-assets.githubusercontent.com`. The client follows redirects on HTTPS only and sends no
  credentials (there are none), so nothing is carried over.

**Alternatives**: our own ed25519 signature on each file (minisign style). It's not needed once
Developer ID signing lands, and until then it adds a key to keep safe. Dropped
(proposed 2026-12-02; the maintainer can bring it back).

## U4. Which process does what

**Decision**: the **desktop app** is the only process that talks to the release host and the only one
that installs. The **service** owns the board's view: it reads and writes the settings, reads the
state, and leaves requests for the desktop app. They talk through files, the same way the desktop
app already reads the service's pidfile and address file.

- INFERRED from `rust/crates/rubban-desktop/src/tray.rs`: the app already reads the service's state
  every two seconds on a worker thread, so picking up a request file adds no new loop.
- A server started with `rub` alone has no desktop app, so it never checks (spec, Assumptions). The
  board then shows "Updates are managed by the desktop app", and offers no Check now or Install.
- This keeps the constitution exception to one process that can be named and switched off.

**Alternatives**: the service checks and the app only installs. That puts network calls in a
process that also runs headless, so the exception would be wider. Rejected.

## U5. Where settings and state live

**Decision**:
- Settings: `<config>/updates.toml`, a file of its own. Not a table in `rubban.toml`, which refuses
  unknown keys, so an older app after a rollback would stop reading its config. Both ports
  read and write it with the same rules. Survives app updates (FR-018) because it lives outside the
  app.
- State: `<state>/updates.json`, written only by the desktop app.
- Requests: `<state>/updates-request`, written by the service, read and deleted by the desktop app.
- Downloads: `<state>/updates/` with mode 0700.

Details in [data-model.md](data-model.md).

## U6. Replacing the Rust app on macOS

**Decision**, in order:
1. Download into `<state>/updates/`, check (U3).
2. Unpack with `ditto -x -k` into a hidden folder next to the installed app (the same volume, so
   the final move is a plain rename).
3. Check the unpacked app (U3).
4. Rename the running app to `.Rubban Rust.app.previous` and the new one into its place. Both
   renames happen in the same folder.
5. Write `<state>/updates/installing.json` (`from`, `to`, the pid of the old app).
6. The old app releases its single-instance lock and starts the new app through LaunchServices
   (`lsregister -f`, then `open -n`), as Finder does; the new app writes its own pid into
   `installing.json` first thing. The old app waits up to 60 s for it to write `started` there.
   (Started earlier by path as the old app's child, MEASURED 2026-12-05: the Dock showed it as a
   second "Running in Background" tile after every update, apart from the app's own.)
7. On `started`: the old app exits and the new app removes `.previous` and the marker.
8. On timeout (or when the new app exits first): the old app stops only the pid the new app wrote,
   waits for it, renames the apps back and takes its single-instance lock again; it never stopped
   running, so it needs no relaunch. The board then says "rolled back" (FR-011). Nothing is ever
   killed by name or pattern. The new app writes `started` only once it holds the lock and its
   event loop runs, so a new app that fails to open is rolled back too. A version that rolled
   back is not installed again on its own.

- INFERRED from `main.rs::relaunch`: the app already restarts itself by executing its own path.
  After step 4 that path is the new app.
- INFERRED: a file our own HTTP client downloads carries no `com.apple.quarantine` attribute, so
  Gatekeeper doesn't stop the new app. MEASURED 2026-12-02 (see T002 measurement).
- Write access: before downloading, the app checks that it can create and rename entries in its
  own parent folder. If it can't (an app copied somewhere only an administrator can change), it
  offers the release link instead (FR-013).

**Alternatives**: Sparkle. It's an Objective-C framework built around its own appcast feed and EdDSA
keys, more than this needs and awkward to bundle from Rust. Self-replacing crates
(`self_update`, `self-replace`) handle one binary, not a signed `.app` bundle. Rejected.

## U7. Agents across the restart

**Decision**: replacing the app never stops agents. After an update, the new app finds a server
running the old version (`server::foreign_version`) and restarts it without asking, because the
user chose Install. It uses the same restart the menu's Restart server item uses.

- INFERRED from `docs/desktop.md`: "Restart server" never stops agents, because they live in tmux,
  outside the server.
- MEASURED 2026-12-02 (see T002 measurement): with 3 agents running, replacing the app and
  restarting the server left all 3 running, with the same pids.

## T002 measurement (MEASURED 2026-12-02)

Released Rust apps were used instead of a branch build: v0.1.4 as the running app and v0.1.5 as
the update. That's the real case. The test copy ran on its own `RUBBAN_CONFIG_DIR`, `RUBBAN_STATE_DIR`
and `RUBBAN_RUNTIME_DIR`, on port 8799, with a scratch two-member workspace. Your live install and its
tmux sessions were not touched: the tmux session list at the end matched the start exactly.

| Step | Result |
|---|---|
| Download with `curl` | Checksum OK; extended attribute `com.apple.provenance` only, **no `com.apple.quarantine`** |
| `ditto -x -k` beside the running app, `codesign --verify --deep --strict` | OK (ad-hoc, no team); bundle id `io.github.rubban.desktop.rust`, version 0.1.5 |
| Rename running app to `.Rubban Rust.app.previous`, new one into place | OK while the 0.1.4 desktop app and server kept running |
| Stop the old desktop app (its own pid, SIGTERM), start the new one by path | The new app started with **no Gatekeeper prompt** and kept running |
| `rub server restart` from the new app | Server pid changed, recorded version 0.1.5, board answered 200 |
| The 3 agents (lead + 2 members) | **Same tmux sessions, same `claude` pids** before and after; `rub status` showed all 3 |

Not measured here: the rollback path (U6 step 8) and the restart started from the desktop app's
own code. The menu's Restart server and `rub server restart` both "restart the board alone; agents
keep running" (INFERRED from `rub server --help` and docs/desktop.md). The rollback is covered by
T014's test and quickstart step 5.

## Quickstart run (MEASURED 2026-12-03)

A branch build with its version lowered to 0.1.4 (built in a scratch copy, never committed), run
from a scratch folder on its own `RUBBAN_CONFIG_DIR`, `RUBBAN_STATE_DIR` and `RUBBAN_RUNTIME_DIR`,
against the real public release v0.1.5. The live install and its tmux sessions were not touched
(the tmux session list matched before and after).

| Quickstart step | Result |
|---|---|
| 1. No `updates.toml` | `result: "off"`, `checked_at: null`, no outbound connection from the app; the question showed in the window |
| 2. `check = true` | 0.1.5 offered about 1 s later, with the pinned file and `SHA256SUMS` addresses and `can_install: true` |
| 3/5. `install` request | `downloading` at +2 s; download, checksum, unpack, bundle id, version and `codesign` passed; swap done and marker written at +4 s; the new app started (v0.1.5 predates this feature, so it never writes `started`); at +64 s the old app killed only its child, put 0.1.4 back, kept running and took its lock back; `install: rolled_back` for 0.1.5; no `.previous`, `.failed` or stage folder left |
| 4. Read-only app folder | after a check: 0.1.5 still offered, `can_install: false`, so no Install |
| Quit | the app cleared `app_pid` from `updates.json` |

Not measured: a successful install (needs two releases that both carry this feature: the
first one, N, must be installed by hand, since 0.1.5 has no updater), the post-update server
restart started by the app, quickstart step 6 (needs `/etc/hosts`, an administrator change), the
Python app (step 7) and a run with agents (step 3's agents part was measured in T002).

## U8. Comparing versions

**Decision**: compare tags `vMAJOR.MINOR.PATCH[-pre]` as numbers. A pre-release sorts before its
release. Its own strict parser (whole tag, ASCII digits), not `versioncheck`'s lenient one, with no new dependency. Pre-release parts compare semver-style: dot-separated, numeric parts as numbers. On the stable channel a tag with a pre-release part is never offered, even without GitHub's flag. A tag that
doesn't parse is never offered. A local build newer than the latest release is offered nothing.

## U9. The Python app: notify only

**Decision**: the Python desktop app (pystray, httpx is already a dependency) follows U1, U2, U5 and
U8, and never downloads or installs. How it was installed decides the next step it shows:

| Installed as | Detected by | Next step shown |
|---|---|---|
| Mac app | running from inside `*.app/Contents/` | link to `Rubban-<v>-macos-arm64.zip` on the release page |
| Linux package | program under `/opt/rubban/` (INFERRED from `scripts/desktop/build.py`) | `sudo apt install ./rubban_<v>_amd64.deb` after downloading it |
| From a clone | anything else | update the clone, then `uv tool install --reinstall .` (README) |

The Python service gets the same three board routes as the Rust one, because both serve the same
board.

## U10. First start question

**Decision**: when `updates.toml` has no `check` key, the desktop app asks once at start. The Rust app
uses its existing `UserEvent::Ask` sheet; the Python app uses its existing `ask` (`window.py`,
`tray.py`). Yes writes `check = true`; No or closing it writes `check = false`. Nothing is
sent before the answer.
