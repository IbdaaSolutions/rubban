---
description: "Task list for 010-palettes-and-phone"
---

# Tasks: Palettes and a phone board that works

**Input**: `specs/010-palettes-and-phone/`: spec.md and plan.md.

**Tests**: required.
- New tests go in the **existing per-area files**.
- Every check must first fail on known-bad input.
- Every new string goes in every locale in the same task, with Arabic composed by the i18n specialist.

**Chrome validation**: at every [G], run `scripts/dev.sh demo --composer --terminal --answer` and check the board in a 390 × 844 frame, a 390 × 500 frame and at 2000 wide.

Legend:
- **[P]** marks a task that can run in parallel.
- **[V]** means run the quick checks.
- **[G]** is a gate.

## Phase 1: Palette preference (service) [US2]

- [x] T001 [US2] `src/rubban/store/db.py`:
  - schema v16 adds `user.palette TEXT NOT NULL DEFAULT 'ember' CHECK (palette IN ('ember','slate','tide'))`;
  - the migration keeps every row and rolls back on a broken copy.
  - Test in `tests/unit/test_store.py`.
- [x] T002 [US2] `src/rubban/store/repo.py` and `src/rubban/service/auth.py`: `User.palette`, and `update_preferences(palette=)`.
- [x] T003 [US2] `src/rubban/service/app.py`:
  - GET `/api/v1/me` returns `palette`;
  - PATCH accepts `palette`, and an unknown value gives 400 `unknown_palette`.
  - Contract tests in `tests/contract/` go in the existing `/me` test file.
- [x] T004 [V] Run the python quick checks.

## Phase 2: Palettes (board) [US1, US2]

- [x] T010 [US1] `board/src/theme/tokens.css`:
  - Ember, Slate and Tide in light and dark, on the plan's token contract and anchors;
  - Ember is the default on bare `:root`;
  - `prefers-contrast: more` strengthens lines.
  - Remove any literal colour left in `app.css`.
- [x] T011 [US1] `app.css`: use the plane ladder region by region, give lanes their hues, and place orange as the plan says (the brand mark, the primary action, active and selected, links, the meter fill). State is never shown by colour alone.
- [x] T012 [US1] A contrast check over every token pair the plan names, for 3 palettes × 2 modes. It lives in the board unit tests, reads `tokens.css`, and fails on a planted low-contrast pair.
- [x] T013 [US2] `theme.ts` `applyPalette` sets `data-palette`. App applies it from `/me`. An unknown value falls back to Ember.
- [x] T014 [US2] Header account menu and Settings: a palette group of 3 swatch buttons (`aria-pressed`, a check icon, the name). A press applies at once and PATCHes `/me`. Strings go in every locale.
- [x] T015 [US1] e2e: axe AA for every palette × mode at phone, split and wide, and no overflow at 360. Update the theme test that pins colours.
- [x] T016 [G] Gate, plus a Chrome look at each palette.

## Phase 3: Phone thread [US3]

- [x] T020 [US4] Measure first, in Chrome against the demo with `--terminal`:
  - whether ttyd's iframe exposes `window.term`, with `input()` or `paste()`;
  - how font size and fit can be driven.
  - Record the answer in plan.md (MEASURED).
- [x] T021 [US3] `Modal.tsx` `variant="sheet"`: a bottom sheet, max 85dvh, scrollable, with a close button, focus handling unchanged.
- [x] T022 [US3] StatusBar phone fold:
  - one line (the meter, the model, and a stale or unknown flag);
  - a press opens a sheet with all readings, each with its source and age, plus Compact and Restart.
  - Unit test: a stale reading shows on the folded line.
- [x] T023 [US3] Thread head on a phone:
  - the subtitle is dropped and its items move into the ⋯ sheet;
  - the notice becomes an ⓘ button that opens a sheet;
  - the ⋯ menu becomes a sheet.
- [x] T024 [US3] Composer on a phone:
  - one row: the saved-prompts button (opens a sheet), attach as an icon, an auto-growing box, Send;
  - the reason line shows only when there is a reason;
  - no keyboard hint on `(hover: none)`;
  - the permission-pending block is unchanged (test).
- [x] T025 [US3] Lead team strip on a phone: one 40 px row that scrolls on its own.
- [x] T026 [US3] Keyboard open (`visualViewport`): the app header and bottom tabs hide while the box has focus.
- [x] T027 [US3] e2e at 390 × 844:
  - messages ≥ 60% of the height in a member thread, ≥ 50% in the lead's;
  - at 390 × 500 with focus, the last message and the box are visible;
  - landscape 844 × 390 is usable.
- [x] T028 [G] Gate, plus Chrome phone frames (Chrome audit 2026-10-21; Playwright Chromium screenshots at 390×844, 390×500 and 844×390).

- [x] T029 [US3] FR-017 (from the maintainer's foldable screenshot):
  - Drive the compact thread chrome (folded status line, notice behind ⓘ, one-row composer) from one `useCompactThread()`. It is true for the phone layout, for `(pointer: coarse)` at any width, and for `max-height: 50rem`. Use CSS media queries for the styling and the hook for the structure.
  - The notice goes behind ⓘ on every layout.
  - e2e on the foldable and tablet projects with touch emulation (`hasTouch`, `isMobile`): messages take ≥ 60% of the thread column.

## Phase 4: Terminal and reasons on touch [US4]

- [x] T030 [US4] `WhyNote` with `showWhy()`: on `(hover: none)`, a press on an `aria-disabled` control shows its reason on screen. Apply it to SessionControl and every control whose reason is only in `title` (grep `aria-disabled`). Test.
- [x] T031 [US4] TerminalHost on a phone:
  - a slim bar: Close, plus A− and A+ (stored per device, in try/catch);
  - no Ctrl+] hint on touch;
  - a key bar (Esc, Tab, arrows, Ctrl‑C, ⏎) above the keyboard;
  - each key sends exactly one sequence into this terminal, as T020 measured;
  - the terminal stays LTR.
  - Unit test of the key map, and e2e that a key bar press reaches the demo pane (`paneText`).
- [x] T033 [US4] The terminal's text never drew at device pixel ratio 2 (ttyd's default WebGL renderer). Measure every renderer at ratios 1, 2 and 3 and on touch, then start ttyd with `-t rendererType=dom` (`src/rubban/service/terminal.py`). The argv test is in `tests/unit/test_terminal_theme.py`, and the measurement is in plan.md (MEASURED).
- [x] T032 [G] Gate, plus a Chrome check of the terminal at 390 (T020 and T033 measured in Chrome and Chromium).

## Phase 5: Home and counts [US5]

- [x] T040 [US5] Find which sets the header needs-you count and the bottom tab badge each count, and make both use one selector. Test that both show the same number.
- [x] T041 [US5] Home queue rows on a phone: text only and full width, with the actions in the opened item. Retry on its own line. e2e: no row squeezes text below 60% of the row width.
- [x] T042 [US5] Account menu as a sheet on a phone.
- [x] T043 [G] Final gate: every profile check, the full Playwright run, `/akhiq.review` and a Codex review, all fixed.

## Phase 6: Deck, terminal overlay and the permission mode [US6, US7, US8]

- [x] T060 [US8] Measure (MEASURED, Claude Code 2.1.306): does any hook payload, or the status line JSON, carry the session's permission mode?
  - If one does: carry it on the card (`permission_mode`, with its source and age), and keep it out of anything that would act on it.
  - If none does: record that, and mark FR-021 blocked on the maintainer.
- [x] T061 [US8] If T060 found the mode: show a badge (with its source and age) on the tile, the thread head and the queue row. Strings go in every locale. Test.
- [x] T062 [US6] Deck tile redesign per FR-018. Unit and e2e tests:
  - a tile is one link;
  - the age shows once;
  - the readings line is left out when there is no reading;
  - the idle roster appears with ≥ 3 idle agents and nothing to show;
  - needs-you and working come first.
- [x] T063 [US7] Terminal Docked/Overlay switch per FR-019. e2e on wide: overlay covers the thread, its opacity is between 0.88 and 0.95, and the text is opaque.
- [x] T064 [US7] FR-020:
  - set `mouse on` as a session option on every `rub_` session Rubban creates (launch/tmux.py), including the partner server;
  - never touch the global options or the user's tmux.conf;
  - argv test;
  - e2e: a wheel over the terminal enters copy mode and scrolls (tmux `#{pane_in_mode}`).
  - review follow-up: typing after a scroll returns to the prompt. Scroll gate (`board/src/app/scrollKeys.ts`) plus POST `/api/v1/cards/{id}/terminal/leave-scroll` (`tmux.leave_copy_mode`, only in copy mode, only the launch's own session); Enter, Escape, `q` and Ctrl-C are dropped when the pane did leave. Contract, safety (R5 exemption), unit and e2e tests. MEASURED in plan.md "Typing after a scroll".
- [x] T065 [G] Gate, plus `/akhiq.review` and Codex.

## Phase 7: Docs

- [x] T050 [P] Record the palettes and phone folding in `docs/design/README.md`, and the `/me` `palette` field in the 010 contract notes in plan.md. Add the README screenshots line if any.
