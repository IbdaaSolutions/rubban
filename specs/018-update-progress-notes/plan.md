# Implementation Plan: Update progress and release notes

**Branch**: `018-update-progress-notes` | **Date**: 2026-12-03 | **Spec**: [spec.md](spec.md)

## Summary

This plan adds fields to 017's files and route; no new channel is added. The desktop app writes
download progress and the step it's on into `install` in `<state>/updates.json`. The check keeps
the offered release's notes in `offered`. The service passes both through `GET /api/v1/updates`.
The board shows a progress bar, a percent on the notice, and a release-notes overlay built from
the existing `Modal` and `Markdown` components. The tray shows the percent in its Updates item.

## Technical Context

Same stack as 017 (Rust core, desktop and service; Python app and service; React board).
- Progress is written at most every 500 ms. Server settings already polls every 3 s.
- The notice polls every 60 s, and every 3 s while `install.state` is `downloading` or
  `installing`.
- Notes are capped at 32 KB and cut at a UTF-8 character boundary.

## Constitution Check

- **V (observed state):** progress is the desktop app's own record, read from its file. A stale
  record is still cleared at start, as in 017.
- **VIII (one authorize per route):** the route is unchanged, and the new fields go through the
  same projection.
- **X (no private data):** notes are public release text. Progress holds sizes only, no paths.
- **XI (i18n):** step names, the percent text and the overlay's strings come from the catalogue,
  in en and ar. The notes are release content and are not translated.
- **XII (keyboard):** the overlay is the one Modal.
- **Network exception (1.10.0):** no new request. `body` comes in the release-list answer 017
  already reads.

Result: PASS, no amendment needed.

## Data model (changes to 017's)

`offered` gains `notes` (string or null, at most 32 KB) and `notes_cut` (bool, default false).

`install` gains three fields, all serde-default and null when absent:
- `step`: one of `download`, `verify`, `unpack`, `check`, `swap` or `restart`.
- `done`: bytes received so far.
- `total`: expected bytes, from the asset size.

Both ports read files without these fields (written by 0.1.6).

## Contract (changes to 017's)

`state.offered` gains `notes` and `notes_cut`. `state.install` gains `step`, `done` and `total`.
Both are public, like the version.

## Source

- `rust/crates/rubban-core/src/updates.rs`: `Release.notes` from `body`, `cut_notes`, the new
  fields on `Offer` and `InstallResult`, and a `progress` callback on `download_to`.
- `rust/crates/rubban-desktop/src/updater.rs`: throttled progress writes and step changes.
- `rust/crates/rubban-desktop/src/tray.rs`: the percent in the Updates item.
- `rust/crates/rubban-service/src/updates_routes.rs`: notes in `public_state`.
- `src/rubban/updates.py`, `src/rubban/service/updates_routes.py`: the Python port of the same
  fields.
- `board/src/api.ts`, `board/src/app/updates.ts`: the types, the poll that speeds up while busy,
  and the progress text.
- `board/src/app/ReleaseNotes.tsx` (new): the overlay.
- `board/src/app/UpdatesSection.tsx`, `board/src/app/UpdateNotice.tsx`: the bar, the percent and
  the notes button.
- `i18n/{en,ar}/board.json`, `i18n/{en,ar}/cli.json`, `i18n/ar/_review.json`.

## Tests (few)

- One Rust core test: notes are kept and cut at a character boundary, and a 0.1.6 state file
  still reads.
- One Python test in `tests/unit/test_versioncheck.py`: the same.
- One board unit test: the overlay shows rendered notes, the GitHub link, and the "none" text.
