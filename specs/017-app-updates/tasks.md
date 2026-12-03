# Tasks: App updates from public releases

**Input**: Design documents from `specs/017-app-updates/`
**Prerequisites**: [plan.md](plan.md), [spec.md](spec.md), [research.md](research.md), [data-model.md](data-model.md), [contracts/updates-api.md](contracts/updates-api.md), [quickstart.md](quickstart.md)

**Tests**: few, per the contributor guide. One table test per port for release selection, one
checksum refusal, one swap-and-rollback test on a temporary folder, one route-rights test. They go in
existing per-area test files where one fits. No break-the-code proofs. The rest is checked by hand
through quickstart.md.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency on an unfinished task)
- **[Story]**: US1 = Rust app installs, US2 = settings and board, US3 = Python app notifies

## Order chosen

Both P1 stories need the check itself, so it sits in Foundational. US2 comes before US1 in delivery,
because Install needs the settings and request file that US2 adds. The phase numbers follow the
spec's story numbers.

---

## Phase 1: Setup (gate)

**Purpose**: clear the constitution gate and measure the one thing the installer depends on.

- [x] T001 Amend `.specify/memory/constitution.md` to 1.10.0. Add the Platform Constraints exception
  worded exactly as in plan.md "Amendment". Add a Sync Impact Report entry at the top in the same
  style as v1.9.0 ("requested by the maintainer for 017-app-updates, 2026-12-02"), and update the
  footer `**Version**`/`**Last Amended**` line. Add **D-46** to the top of the table in
  `docs/decisions.md`: updates come only from the public release page through the desktop app,
  are off until the user agrees, use no token, and the Rust Mac app installs while Python
  notifies. Link spec 017. D-45 is reserved by the signing work, so don't use it. **Stop and get
  the maintainer's approval of the amendment text before any Phase 2 task starts.**
- [x] T002 Measure research U6/U7 on a **throwaway** install, never the live one; kill only pids
  you started. Build `Rubban Rust.app` with `rust/scripts/make-app.sh`, copy it to a temporary
  folder, and start its binary by path with `RUBBAN_CONFIG_DIR`, `RUBBAN_STATE_DIR` and
  `RUBBAN_RUNTIME_DIR` pointing at scratch folders, so it shares no lock, pidfile or database with
  the live install. Give its server a listen port the live one doesn't use. Start 3 agents on a
  scratch workspace, and note their tmux session names: agents share the user's tmux server, so
  never stop tmux and never touch any other session. Then, from a scratch script outside the repo:
  1. Download a release zip with `curl`, so no quarantine attribute is set, and `ditto -x -k` it
     next to the running app.
  2. Rename the running app to `.Rubban Rust.app.previous` and the new one into place while it runs.
  3. Start the new app by path, and check that it opens with no Gatekeeper prompt.
  4. Restart the server from the new app's menu.
  5. Confirm `tmux ls` still lists the 3 sessions and the board shows them live.
  Record MEASURED results with the date in research.md U6/U7. **If any step fails, stop and report
  to the maintainer before Phase 4 (US1).**

---

## Phase 2: Foundational (shared by every story)

**Purpose**: settings, state, release selection and the check itself, in both ports.

- [x] T003 [P] Create `rust/crates/rubban-core/src/updates.rs` and add `pub mod updates;` to
  `rust/crates/rubban-core/src/lib.rs`:
  - **Types**: `Settings {check: Option<bool>, when_found: WhenFound, channel: Channel, skipped:
    Option<String>}` with `WhenFound` = `"notify" | "download" | "install_next_start"` (default
    `notify`) and `Channel` = `"stable" | "prerelease"` (default `stable`). `State` with exactly the
    fields of data-model.md "Update state", including `result` = `"up_to_date" | "available" |
    "failed" | "off"` and `failure` = `"network" | "timeout" | "limited" | "bad_answer" | null`.
  - **Files**: `read_state`/`write_state` for `<state>/updates.json`, written atomically (temp file
    + rename). `take_request`/`put_request` for `<state>/updates-request`, holding one word, `check`
    or `install`.
  - **Choosing a release** (research U8): `fn choose(releases: &[Release], installed: &str,
    settings: &Settings, app: AppKind) -> Option<Offer>`. Versions are compared as numbers from
    `vMAJOR.MINOR.PATCH[-pre]` with its own strict parser (semver-style pre-release order); a pre-release sorts before its
    release; drafts and unparsable tags are never offered.
  - **File names** (research U2): `Rubban-Rust-<v>-macos-arm64.zip`, `Rubban-<v>-macos-arm64.zip`,
    `rubban_<v>_amd64.deb`. A release is offered only when it has this app's file **and**
    `SHA256SUMS`, and only if `notes_url` starts with
    `https://github.com/IbdaaSolutions/rubban/releases/` and every download URL starts with
    `https://github.com/IbdaaSolutions/rubban/releases/download/v<v>/`. A file whose API `size`
    is over 300 MB is not offered.
  - **Checking a file**: `fn verify_sha256(path, sums_text, file_name, api_digest: Option<&str>)
    -> Result<(), VerifyError>`.
  - **The request**: `fn fetch_releases(channel) -> Result<Vec<Release>, Failure>` using the
    existing blocking `reqwest` client. Send only `User-Agent: rubban`; no other header, no query
    beyond `per_page=10` on the pre-release channel. 10 s timeout, HTTPS only. 403/429 →
    `limited`, timeout → `timeout`, connect error → `network`, unparseable body → `bad_answer`.
  - **Tests**: one `#[cfg(test)]` table test for `choose` (newer, equal, older, skipped,
    pre-release on each channel, missing file, missing SHA256SUMS, Python vs Rust file) and one for
    `verify_sha256` refusing a mismatch.
- [x] T004 [P] In `rust/crates/rubban-core/src/updates.rs`, the settings file `<config>/updates.toml`
  (its own file, never a table in `rubban.toml`, which refuses unknown keys and would break an older
  app after a rollback). `load_settings(locs) -> Result<Settings, String>`: no file → defaults with
  `check: None` ("absent means the user hasn't been asked"); unreadable or invalid → `Err(code)`,
  which callers treat as checks off. `update_settings(locs, |s| …)` validates, then writes owner-only
  and atomically (`paths::write_private_file`) under the same `flock` beside the file that `rubban.toml` edits use (`.updates.toml.lock`).
- [x] T005 [P] Mirror T003 and T004 in Python, with the same rules and names:
  `src/rubban/updates.py` (httpx, the same headers and timeout, the same file names and selection),
  and the same `updates.toml` reader and writer in `src/rubban/updates.py`. Add the selection table test and the checksum refusal to
  `tests/unit/test_versioncheck.py`, and one settings validation case to
  `tests/unit/test_config.py`.
- [x] T006 Create `rust/crates/rubban-desktop/src/updater.rs` (`mod updater;` in `main.rs`) with the
  scheduler only. A worker thread runs a check at start, then every 24 h, and whenever
  `take_request` returns `check`, only while `check == Some(true)`. With checks off it writes
  `result: "off"`, clears `offered`/`pending` and deletes `<state>/updates/*`. At start, write `app_pid` (this process). Only the copy
  holding the single-instance lock runs the scheduler. Each check writes
  `checked_at`, `result`, `failure`, `installed`, `app: "rust-macos"`, `offered` and `can_install`
  (true only if the app's parent folder accepts a create and a rename; research U6). The check never runs on the main
  thread or in the start path, so an unreachable host can't delay the board (SC-004). It runs on a
  thread of its own (every 2 s it looks for a request), not on the `tray.rs` poll, so a slow check
  never holds up the menu's state. The
  first-start question (research U10): when `check` is absent, show it once through
  `UserEvent::Ask`; Yes → `check = true`, No or dismissed → `check = false`; nothing is sent
  before the answer.

**Checkpoint**: with checks on, `<state>/updates.json` shows the right offer for an older build; with
checks off, no request is made.

---

## Phase 3: User Story 2 - I control whether and how updates happen (P1, delivered first)

**Goal**: settings on the board and in the menu, and the notice for every signed-in user.

**Independent test**: quickstart steps 1, 2 and 6.

- [x] T007 [P] [US2] Create `rust/crates/rubban-service/src/updates_routes.rs`, merged into the
  router beside `server_routes::routes()`, with the three routes in contracts/updates-api.md:
  - `GET /api/v1/updates`: any signed-in session. Returns `managed` (true while the `app_pid` in
    `updates.json` is alive, checked with signal 0; never by taking the desktop app's lock), `settings` (with `asked` = `check` present), `state`, `request`
    and `can_change`.
  - `PUT /api/v1/updates/settings` and `POST /api/v1/updates/request`: the existing
    `owner(board, req, true)` check and Origin checks. The error codes are exactly `invalid_value`,
    `forbidden`, `checks_off`, `not_managed`, `nothing_to_install` and `cannot_install`.
  - Log changes as `server settings` lines are logged today, with the username only.
- [x] T008 [P] [US2] The same three routes in `src/rubban/service/updates_routes.py`, registered
  where `server_routes` is, with the same shapes and codes. Add one rights case to
  `tests/contract/test_access.py`: a user without Server settings rights gets the `GET` body but a
  403 on `PUT …/settings` and `POST …/request`.
- [x] T009 [P] [US2] Catalogue keys in `i18n/en/board.json` and `i18n/ar/board.json`, composed in
  Arabic and not translated word for word (Constitution XI-b). Under `updates.*`: section title, the
  on/off label and its "nothing is sent while off" hint, the three `when_found` choices, the two
  channels, Check now, Skip this version, Install, "Version {version} is available", release notes,
  last checked {time}, each `result` and `failure` code, "checked, not signed", "could not be
  verified", "rolled back", "Updates are managed by the desktop app", and the three next steps for
  the Python app (with `{version}` and the command shown as code). In `i18n/en/cli.json` and
  `i18n/ar/cli.json`, under `desktop.updates.*`: the first-start question, the menu items in
  contracts/updates-api.md, and the Install confirmation.
- [x] T010 [US2] Add the Updates section to `board/src/app/ServerSettings.tsx`, refreshed with the
  page's existing visible-only polling. It shows the settings controls, Check now, Skip and Install,
  enabled per `can_change`, `managed`, `check` and `can_install`; the last check time and result;
  a notes link that opens in a new tab with `rel="noopener noreferrer"`; and version text only, with
  nothing rendered from the release body.
- [x] T011 [US2] Create `board/src/app/UpdateNotice.tsx`, mounted in `board/src/app/App.tsx` for
  every signed-in user. It's a dismissible notice while `state.offered` is set, linking to Server
  settings → Updates. It polls `GET /api/v1/updates` no more often than every 60 s, and only while
  the page is visible.
- [x] T012 [US2] Menu items in `rust/crates/rubban-desktop/src/tray.rs`, from the
  contracts/updates-api.md menu table, all except Install: the available item (opens the board's
  Server settings at Updates), Skip this version (writes `skipped`), Check for updates (puts a
  `check` request), and Check for updates automatically (a checkbox writing `check`).

**Checkpoint**: settings round-trip between the board and the menu; checks off sends nothing; the
notice shows for every user.

---

## Phase 4: User Story 1 - The Rust app installs a new version (P1) MVP

**Goal**: download, verify, swap, restart; agents keep running; a failed start rolls back.

**Independent test**: quickstart steps 3, 4 and 5.

**Depends on**: T002 passing.

- [x] T013 [US1] Add download and verification to `rust/crates/rubban-desktop/src/updater.rs`:
  1. Download the offered file and `SHA256SUMS` into `<state>/updates/` (mode 0700), following
     redirects on HTTPS only, under a fresh partial name that is deleted on any failure.
  2. Run `updates::verify_sha256` against `SHA256SUMS` and the API `digest`.
  3. `ditto -x -k` into a hidden folder in the installed app's parent folder.
  4. Check that the unpacked folder holds exactly one `Rubban Rust.app`, whose `Info.plist` has
     `CFBundleIdentifier` `io.github.rubban.desktop.rust` and `CFBundleShortVersionString` equal
     to the offered version. Stop a download that passes the API `size`.
  5. `codesign --verify --deep --strict`. If the running app has a `TeamIdentifier`
     (`codesign -dv`, fixed argv), require the same one on the new app; otherwise set
     `pending.signed_by_team = false`, which shows as "checked, not signed".
  On success write `pending`. Any failure deletes the files and writes `install: {state: "failed",
  reason}`. Run this on `when_found = "download"` and `"install_next_start"`, and on an `install`
  request.
- [x] T014 [US1] Add the swap and rollback to `updater.rs`, following research U6 steps 4–8 exactly:
  rename to `.Rubban Rust.app.previous` and the new app into place, then write
  `<state>/updates/installing.json` as `{from, to, old_pid, started: false}`; release the
  single-instance lock (`single.rs`), start the new app by path as a child we own, and wait up to
  60 s for `started: true`. In `main.rs`, at start:
  - If the marker exists and this is the `to` version, set `started: true`, remove `.previous` and
    the marker.
  - If the marker exists with `started: false` and `old_pid` is gone, finish the rollback first.
  On timeout the old app stops only the pid it started, renames back, writes `install: {state:
  "rolled_back"}` and takes its lock back (it never stopped, so no relaunch). Never kill by name or pattern. With
  `install_next_start`, run the swap at start before the board opens, only if `pending.verified`.
  Add one `#[cfg(test)]` test in `updater.rs`: a fake `.app` in a temp folder whose "new app" never
  writes `started`, which must end with the original app back in place and `rolled_back`.
- [x] T015 [US1] After an update in `rust/crates/rubban-desktop/src/tray.rs`: when the app starts
  with a just-finished marker and `server::foreign_version` reports the old version, restart the
  server through the same path as the Restart server item, without the usual question. Agents are
  untouched. Add the Install item, which asks first through the existing sheet and then puts an
  `install` request.

**Checkpoint**: quickstart step 3 passes with 3 agents running; steps 4 and 5 refuse and roll back.

---

## Phase 5: User Story 3 - The Python app notifies (P2)

**Goal**: same check and settings, no install, the right next step.

**Independent test**: quickstart step 7.

- [x] T016 [US3] In `src/rubban/desktop/tray.py` and `src/rubban/desktop/__main__.py`:
  - Add the scheduler (start, every 24 h, a `check` request on the existing poll; off → `result:
    "off"`) using `rubban.updates`.
  - Ask the first-start question with the existing `ask` (`tray.py`, `window.py`).
  - Add the menu items except Install.
  - Write `app` as `python-macos` when running inside `*.app/Contents/`, `python-deb` when the
    program is under `/opt/rubban/`, otherwise `python-clone`, and always `can_install: false`; write `app_pid` at start.
  The board's Updates section (T010) shows the matching next step from `updates.*`: a link to
  `Rubban-<v>-macos-arm64.zip`, `sudo apt install ./rubban_<v>_amd64.deb`, or update the clone then
  `uv tool install --reinstall .`.

---

## Phase 6: Polish

- [x] T017 [P] Add an Updates section to `docs/desktop.md`: what is sent (one anonymous request,
  `User-Agent: rubban`, nothing else), that checks are off until you agree, the settings, what
  Install does and how rollback works, the Python next steps, and that `rub` alone never checks.
  Note in `docs/releasing.md` that the file names and `SHA256SUMS` are now a contract the apps
  depend on, and recommend GitHub immutable releases (research U3).
- [x] T018 Run the akhiq Project profile checks for the rust, python, board and i18n domains, plus
  the repo-wide checks (i18n parity, private data, gitleaks). Run quickstart steps 1–7 on a
  throwaway install and record MEASURED results and dates in research.md. Update
  `checklists/requirements.md` if anything moved.

---

## Dependencies & Execution Order

- T001 → no code task starts before the maintainer approves the amendment. T002 → Phase 4.
- T003, T004 and T005 run in parallel; T006 needs T003 and T004.
- US2 (T007–T012) needs Phase 2. T007, T008 and T009 run in parallel; T010 and T011 need T009;
  T012 needs T006 and T009.
- US1 (T013–T015) needs T002, T006 and the request route T007; T015 also needs the menu (T012).
  T013 → T014 → T015.
- US3 (T016) needs T005, T008 and T010; it can run alongside US1.
- Polish last.

## Parallel examples

```text
Phase 2:  T003 (rust core) | T004 (rust config) | T005 (python core + config)
US2:      T007 (rust routes) | T008 (python routes) | T009 (catalogue)
After US2: US1 (T013–T015) | US3 (T016)
```

## Implementation strategy

1. T001 and T002 first. Show the maintainer the amendment and the T002 measurement before writing
   the installer.
2. Phase 2 + US2: something runnable early. Checks, notice and settings work on both apps with no
   installing yet. Show it to the maintainer.
3. US1: the installer. Then US3, then polish.
4. Delivery by agent domain (akhiq): rust (T003, T004, T006, T007, T012–T015), python (T005, T008,
   T016), board (T010, T011), i18n (T009), docs (T017).
