# Quickstart: checking that updates work

Run these on a Mac with Apple silicon, on a test install. **Never on the install that runs your real
sessions**: step 3 replaces an app and restarts its server.

## Prerequisites

- Two consecutive releases on the public page, for example v0.1.5 and the first release with this
  feature (call it N). Before N exists, a local build with a lowered version stands in for "older".
- `rust/target/dist/Rubban Rust.app` from the feature branch, built with its version lowered locally
  (never committed) so the latest release counts as newer.
- The app copied to a folder you can write, for example `~/Applications`.

## 1. Off by default, asked once (FR-020, SC-003)

1. Remove `updates.toml` from the config folder and start the app.
2. Expect the question once. Choose No.
3. Watch the network for a day, or for 10 minutes with the check interval shortened in a test
   build: `nettop -p <pid>` or Little Snitch shows **no** connection to `api.github.com`.
4. Restart: the question is not asked again.

## 2. Check and notify (US1-1, US2-2, SC-001)

1. Turn on "Check for updates automatically" in the menu.
2. Within 1 minute, the menu and the board show "Version X is available".
3. Server settings → Updates shows the time, the result and a notes link that opens the GitHub
   release page.
4. Sign in as a user without Server settings rights: the notice is visible, Install and the
   settings aren't.

## 3. Install, with agents running (US1-2, US1-3, SC-002), measures research U6 and U7

1. Start 3 agents and note their tmux session names (`tmux ls`).
2. Choose Install. Time it until the board is back.
3. Expect under 2 minutes. The app's About shows the new version, the server's recorded version is
   the new one, `tmux ls` shows the same 3 sessions, and the board shows them live.
4. `~/Applications` contains no `.previous` app afterwards, and `<state>/updates/` is empty.

## 4. Refusals (US1-4, SC-005)

- Point a test build at a local copy of the release JSON whose `SHA256SUMS` line is altered: the
  download is refused, the file deleted, the app unchanged, and the board shows "could not be
  verified".
- Truncate a download mid-way (cut the network): no half-replaced app, and the next attempt starts
  over.
- Make the install folder read-only: Install isn't offered; the release link is (FR-013).

## 5. Rollback (FR-011)

Use a test build whose new app exits at once. After 60 s the old app is back in place and running,
and the board shows "rolled back".

## 6. Unreachable host (FR-004, SC-004)

Block `api.github.com` (for example `/etc/hosts` → `0.0.0.0`). Compare start-to-board time with checks
on and off: no more than 2 s apart. Start, stop, attach and the board all work, and settings show
"Could not check".

## 7. Python app (US3)

Run the Python Mac app at an older version: the notice links to `Rubban-<v>-macos-arm64.zip`, never
the Rust file. On the Ubuntu container used for the `.deb` (docs/desktop.md), the board shows the
`apt install` step.

## Checks

The akhiq Project profile's checks for the domains touched (rust, python, board, i18n), plus the
i18n parity check (SC-006).
