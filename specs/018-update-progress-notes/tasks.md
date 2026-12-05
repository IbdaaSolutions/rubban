# Tasks: Update progress and release notes

**Input**: [spec.md](spec.md), [plan.md](plan.md). US1 = progress, US2 = release notes.

## Phase 1: Data (both ports)

- [x] T001 [P] Rust core (`rust/crates/rubban-core/src/updates.rs`):
  - `Release.notes` from `body`.
  - `MAX_NOTES_BYTES = 32 * 1024` and `cut_notes(&str) -> (String, bool)`, which cuts at a char
    boundary.
  - `Offer.notes: Option<String>` and `Offer.notes_cut: bool`, both `#[serde(default)]`, set in
    `choose`.
  - `InstallResult.step: Option<String>` and `InstallResult.done/total: Option<u64>`, all
    `#[serde(default)]`.
  - `download_to` takes `progress: impl FnMut(u64)`, called after each chunk.
  - One test: notes cut at a boundary, and a state without the new fields still reads.
- [x] T002 [P] Python port (`src/rubban/updates.py`): the same fields, parsing and cut, with
  `_opt` defaults so 0.1.6 files read. One test in `tests/unit/test_versioncheck.py`.
- [x] T003 Services: `public_state` in `rust/crates/rubban-service/src/updates_routes.rs` and
  `src/rubban/service/updates_routes.py` adds `notes` and `notes_cut` to `offered`. `install`
  passes through with its new fields. Update `specs/017-app-updates/contracts/updates-api.md`
  with the fields.

## Phase 2: US1 progress

- [x] T004 [US1] Desktop (`rust/crates/rubban-desktop/src/updater.rs`):
  - `working` takes a step.
  - `fetch` reports `download` with `done/total`, writing at most every 500 ms and once at the
    end, then `verify`, `unpack` and `check`.
  - `install` sets `swap`, then `restart` before launching the new app.
  - Progress writes don't run after stop.
- [x] T005 [US1] Tray (`rust/crates/rubban-desktop/src/tray.rs`): `State` gains `update_progress`,
  read from `install`. While busy, the Updates submenu reads `desktop.updates.downloading`
  ({version}, {percent}), `desktop.updates.preparing` (checking the download) or
  `desktop.updates.installing_now` ({version}), chosen on `install.state`. Add the strings to
  `i18n/{en,ar}/cli.json`.
- [x] T006 [US1] Board:
  - `api.ts` types.
  - `updates.ts`: `progressOf(view) -> {installing, percent|null, done, total, step}`.
    `useUpdates` takes the busy interval (3 s) while busy or a request waits, and an answer one
    instance gets from a change reaches the others at once.
  - `UpdatesSection.tsx`: a `<progress>` bar with "x MB of y MB · n%" and the step label.
  - `UpdateNotice.tsx`: the percent while busy.
  - Strings: `updates.step.*`, `updates.progress_line`, `updates.progress_label`, the `updates.notice_*` lines, in
    `i18n/{en,ar}/board.json`.

## Phase 3: US2 release notes

- [x] T007 [US2] `board/src/app/ReleaseNotes.tsx`: a Modal titled "Release notes for {version}"
  whose body is `<Markdown>` of the notes (a "no notes" line when empty, a "cut" line when cut).
  "Open on GitHub" uses `notesLink` with `target=_blank rel="noopener noreferrer"`. The notes body
  is `dir="auto"`.
- [x] T008 [US2] Wire it in: "Release notes" in `UpdatesSection.tsx` becomes a button that opens
  the overlay, and the notice gains a "Release notes" button. Strings: `updates.notes_title`,
  `updates.notes_none`, `updates.notes_cut`, `updates.notes_open_github`. One unit test in
  `board/tests/unit/` for the overlay.

## Phase 4: Polish

- [x] T009 Docs: `docs/desktop.md` Updates section (progress and notes). List the Arabic strings in
  `i18n/ar/_review.json` under `update_progress_notes_018`.
- [x] T010 Review rounds (up to 3), then the full gate from the akhiq Project profile.
