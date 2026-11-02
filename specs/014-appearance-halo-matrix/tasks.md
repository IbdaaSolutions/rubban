# Tasks: Appearance — cloud halo, a Matrix palette and one place for the look

**Input**: Design documents from `specs/014-appearance-halo-matrix/`
**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/, quickstart.md

**Tests**: Few, per CLAUDE.md. Extend the existing files (`tests/contract/test_api_auth.py`, `tests/unit/test_store.py`, `board/tests/unit/palettes.test.tsx`); add no new test files.

## Format: `[ID] [P?] [V?] [G?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency on an unfinished task)
- **[V]**: validation checkpoint — run the fast checks for the touched domain (Project profile) when done
- **[G]**: phase gate — run `/akhiq.gate` for the phase before moving on
- **[USn]**: the user story from spec.md the task serves

---

## Phase 1: Setup

- [x] T001 Confirm the branch `014-appearance-halo-matrix` is checked out, `uv sync` and `(cd board && npm install)` succeed, and the baseline `uv run pytest -q` and `(cd board && npx vitest run)` pass before any change (record failures that pre-exist).
- [ ] G001 [G] Phase 1 quality gate

---

## Phase 2: Foundational (service + preference plumbing; blocks every story)

- [x] T002 [V] Migration 26 in `src/rubban/store/db.py`, in the style of migrations 23–25:
  - add `halo INTEGER NOT NULL DEFAULT 1 CHECK (halo IN (0, 1))` to `board_user`;
  - move `palette` through `palette_v26` with `CHECK (palette_v26 IN ('ember', 'slate', 'tide', 'candy', 'pop', 'matrix'))`, copying values, dropping the old column and renaming;
  - existing values must be kept (FR-031).
  - Extend `tests/unit/test_store.py` with one case: a v25 database with a Candy and comic user migrates to v26 with the palette and comic kept and `halo = 1`.
- [x] T003 [V] `src/rubban/service/auth/__init__.py`:
  - `User.halo: bool = True` read from the row;
  - `update_prefs(..., halo: bool | None = None)` writes `UPDATE board_user SET halo = ?`.
- [x] T004 [V] `src/rubban/service/app.py`:
  - `GET /api/v1/me` returns `"halo": u.halo`;
  - `PATCH /api/v1/me` accepts `halo` only as `bool | None` (else 400 `bad_request`, nothing written);
  - the palette allow-list gains `"matrix"` (unknown still 400 `unknown_palette`), per `contracts/me-api.md`.
  - Extend the existing prefs test in `tests/contract/test_api_auth.py`: `halo` round trip (default true, false saved), `palette: "matrix"` saved, `halo: "false"` refused.
- [x] T005 [P] [V] Board plumbing:
  - `board/src/api.ts`: `Me.halo?: boolean` (absent from an older service means on), and `updateMe` accepts `halo`.
  - `board/src/app/theme.ts` (Matrix is added to `PALETTES` only in T018, with its tokens):
    - add `applyHalo(value: unknown): boolean`: only an exact `false` sets `data-halo="off"` on `<html>`, anything else removes it and returns true.
  - `board/src/app/App.tsx`: call `applyHalo(m.halo)` beside `applyComic`.
- [x] T006 [P] [V] `board/src/app/prefs.ts`:
  - `PrefChange.halo?: boolean`;
  - change `onSettled(saved: boolean)` to `onSettled(failed: ReadonlySet<Field>)`, passing a fresh copy (`new Set(failed)`) each time so React state sees a change, and update the existing caller in `board/src/app/Header.tsx`;
  - keep one write at a time, newest last.
  - Update the prefs ordering test in `board/tests/unit/palettes.test.tsx` to the new callback.
- [ ] G002 [G] Phase 2 quality gate

---

## Phase 3: User Story 1 — Floating things rise out of a cloud that means something (P1) 🎯 MVP

**Goal**: The palette-driven halo on the four floating surfaces, from observed state only.
**Independent test**: Halo on, open the Overlay terminal (connected), the command palette and a Needs you item in several palettes, light and dark. Each glows in that palette's colours, and needs-you is used only for waiting items.

- [x] T007 *(as first built; later rounds changed it — see Phase 8)* [US1] [V] Create `board/src/theme/halo.css` (import it beside `comic.css`), per plan.md "Design notes" and research R1–R3:
  - `@property --halo-k` (number, initial 1);
  - tone variables on `[data-halo-tone="tool"]`: `--accent-fill` + `--accent`;
  - tone variables on `[data-halo-tone="needs"]`: `--attention` + `color-mix(in oklch, var(--attention), var(--ink) 30%)`;
  - dark and light alpha sets, using the same selectors tokens.css uses for dark (`[data-theme="dark"]` and the system-dark media without `data-theme="light"`);
  - the shadow stack: the surface's existing `var(--shadow)`, a 1px rim, two offset tinted glows and a wide mist below, all `color-mix(in oklab, <tone> calc(N% * var(--halo-k)), transparent)`;
  - `[data-halo-size="sm"]` for a tighter variant;
  - the bloom keyframes from `--halo-k: 0` to 1 over 1.1s `var(--ease)`, only under `prefers-reduced-motion: no-preference`;
  - everything scoped to `:root:not([data-halo="off"]):not([data-comic])` and dropped under `@media (prefers-contrast: more)` and `(forced-colors: active)`;
  - no other colour literals beyond `transparent` (FR-002); surfaces keep their opaque background (FR-007).
- [x] T008 [P] [US1] Wire the tones:
  - `board/src/app/CommandPalette.tsx`: the palette's `Modal` gets `data-halo-tone="tool"`. If `Modal` doesn't forward data attributes, add a typed `dataHaloTone?: "tool" | "needs"` prop to `board/src/components/Modal.tsx` that renders `data-halo-tone` on the `<dialog>`.
  - `board/src/app/NeedsYouOverlay.tsx`:
    - the overlay gets `"needs"` only when `view.kind === "item"` and `online` (from `useLive`) is true;
    - each inline card (`InlineRequest`, `InlineCard`) gets `data-halo-tone="needs" data-halo-size="sm"`.
- [x] T009 [P] [US1] `board/src/app/TerminalSheet.tsx`: the `form === "window"` aside gets `data-halo-tone="tool"` and `data-halo-cloud` only while its frame is shown (`notice === null && src !== null`). `found` is not a connection signal, so the halo claims nothing about session health. The drawer, pane and phone sheet get none (FR-001, FR-003).
- [x] T009a *(as first built; later rounds changed it — see Phase 8)* [US1] Cloud terminal (FR-001a) in `board/src/theme/halo.css`, under the same opt-outs as the halo:
  - `.terminal-window[data-halo-cloud]` gets no border, a larger radius, and no head divider (`.terminal-head` border off, transparent background over the terminal ground);
  - its shadow stack starts with a solid `--terminal-bg` spread band (e.g. `0 0 40px 28px color-mix(in oklab, var(--terminal-bg) 92%, transparent)`) so the box edge is invisible, then the tool-tint glow layers beyond it;
  - text, cursor and the iframe are untouched;
  - check that the head's buttons keep AA on the terminal ground and the resize corner still works.
- [x] T010 [US1] `board/src/theme/needs.css`: give `.needs-inline` enough block and inline padding for the `sm` halo to stay inside its own scroll frame without covering the message box (FR-009). Check that `.terminal-window` keeps `box-shadow` (its `overflow: hidden` does not clip it).
- [x] T011 *(as first built; later rounds changed it — see Phase 8)* [US1] [V] One test in `board/tests/unit/palettes.test.tsx`, reading `halo.css` as the palette test reads `tokens.css`:
  - it uses no colour literal other than `transparent` and only `var(--…)` tokens from the contract;
  - it is scoped off by `data-halo="off"`, `data-comic`, `prefers-contrast: more` and `forced-colors: active`;
  - `applyHalo(false)` sets `data-halo="off"`, and `applyHalo(undefined)` and `applyHalo("false")` leave it on.
- [ ] G003 [G] Phase 3 quality gate

---

## Phase 4: User Story 2 — One clear place to choose how the board looks (P1)

**Goal**: The Appearance dialog and a grouped, short account menu.
**Independent test**: Change the theme, palette and both effects from Appearance by mouse, keyboard and touch. Each applies at once and persists, and the menu fits a 390 × 844 phone for a non-owner.

- [x] T012 [P] [US2] Create `board/src/app/appearanceStore.ts` with `openAppearance()` (dispatches `rubban:appearance`) and `APPEARANCE_EVENT`, in the style of `consoleStore.ts`.
- [x] T013 *(as first built; later rounds changed it — see Phase 8)* [US2] Create `board/src/app/Appearance.tsx`, a `Modal variant="sheet" title={t("settings.appearance")}` (bottom sheet on phones, dialog from 48rem). Props: `theme`, `palette`, `comic`, `halo`, their change handlers, `failed` and `onRetry`. Content, in this order:
  1. **Preview** (`role="group"`, labelled): a sample tool card (`data-halo-tone="tool"`) and a sample needs-you notice (`action-card action-waiting`, `data-halo-tone="needs"`), with copy from the catalogue and padding so their halos fit.
  2. **Theme**: the existing segmented radios. System's label is `settings.theme_system_now_dark` or `_light` from a `useMedia("(prefers-color-scheme: dark)")` hook in this file (FR-011).
  3. **Colours**: the existing `PaletteSwatches`, moved from Header.tsx into this file and exported.
  4. **Effects**: `ComicStyle` (moved here) and a new `HaloEffect` checkbox with `settings.halo` and `settings.halo_note`. When applicable, a second note line (FR-012b):
     - `settings.halo_hidden_comic` while comic is on;
     - `settings.halo_hidden_contrast` under `prefers-contrast: more` or `forced-colors: active`;
     - `settings.halo_still_motion` under `prefers-reduced-motion: reduce`.
  5. **The unsaved note** (`role="status"`): `settings.not_saved_what` with `{{what}}` = `Intl.ListFormat(i18n.language, {type: "conjunction"})` over the group names of the failed fields (locale → `settings.language`, theme → `settings.theme`, palette → `settings.colours`, comic/halo → `settings.effects`), plus a Try again button (`wizard.try_again`).

  Notes wrap, layout uses logical properties only, and controls are 44 px on phones.
- [x] T014 [US2] Rework `board/src/app/Header.tsx`:
  - **State**: Header keeps the theme, palette, comic and halo state (add `halo` from `me.halo !== false`, `changeHalo` → `applyHalo` + `save({halo})`) and the `failed` set from the writer (replacing `unsaved`).
  - **Retry**: `retry()` re-sends the current values of the failed fields.
  - **Dialog**: render `<Appearance>` when open. It opens on `APPEARANCE_EVENT` (all layouts) and, on close, returns focus to the avatar on a phone or the menu button on desktop if the opener is gone (FR-014).
  - **Account body** (contracts/board-ui.md):
    1. the name (desktop);
    2. Language;
    3. an Appearance `menu-item` that closes the menu, then `window.setTimeout(openAppearance, 0)`. It shows the summary as an `entry-note`: `settings.appearance_summary` (`{{palette}} · {{mode}}`), or `settings.appearance_summary_effects` (`{{palette}} · {{mode}} · {{effects}}`), with effects as an `Intl.ListFormat` of the ticked effect names;
    4. a `menu-rule` and a `menu-heading` "Workspace" (`settings.menu_workspace`) with the owner pages (owners only);
    5. a rule and rub console;
    6. a rule and Sign out.
  - **Unsaved note**: the short note (`settings.not_saved`) stays in the menu while anything is unsaved.
  - Remove the inline theme radios, swatches and comic box from the menu.
  - Keep the `rubban:account-menu` event from IconNav and More opening the account menu (desktop menu or phone sheet) as today (FR-017).
- [x] T015 [P] [US2] `board/src/app/CommandPalette.tsx`: add a command `{id: "appearance", label: t("settings.appearance"), group: t("inav.settings"), run: () => window.setTimeout(openAppearance, 0)}` after the palette closes (FR-016), reusing `inav.settings` ("Settings").
- [x] T016 [P] [US2] `board/src/theme/app.css`:
  - `.menu-heading` (caption style, `--ink-soft`);
  - the Appearance dialog layout: groups with `--space-5` between them; preview with room for halos;
  - the System label's live mode;
  - logical properties only;
  - nothing new in `comic.css` beyond adding the new dialog's class to its existing `:is(...)` list if needed.
- [x] T017 *(as first built; later rounds changed it — see Phase 8)* [US2] [V] One test in `board/tests/unit/palettes.test.tsx`: render `Appearance` with the en catalogue and check:
  - the groups Theme, Colours and Effects exist by role and name;
  - the swatch buttons, with the chosen one `aria-pressed`;
  - ticking Cloud halo off calls the handler;
  - with `comic` true, the halo note reads the comic text;
  - with a failed palette, the note names "Colours" and Try again calls `onRetry`.


- [ ] G004 [G] Phase 4 quality gate

---

## Phase 5: User Story 3 — A Matrix palette (P2)

**Goal**: The sixth palette, light and dark, passing the contract checks.
**Independent test**: Choose Matrix in both modes. Every contrast and hue check passes, and the choice is saved and restored.

- [x] T018 [US3] [V] `board/src/theme/tokens.css`:
  - Add the Matrix blocks, the full `CONTRACT` set in each (palettes.test.tsx), per research R4:
    - `:root[data-palette="matrix"]` (light);
    - the identical system-dark copy inside the existing `@media (prefers-color-scheme: dark)` as `:root[data-palette="matrix"]:not([data-theme="light"])`;
    - `:root[data-palette="matrix"][data-theme="dark"]`.
  - Colours: needs-you amber, working cyan, ready chartreuse (each ≥ 25° apart and ≥ 20° from the green accent), error pink-red.
  - Add `--swatch-matrix-1..3` on `:root` and update the header comment's palette list.
  - Add `.swatch[data-swatch="matrix"]` in `board/src/theme/app.css`.
  - Add `"matrix"` to `PALETTES` in `board/src/app/theme.ts` and in `board/tests/unit/palettes.test.tsx` (the swatches test goes from five to six buttons), then tune the values until the 12 palette × mode cases pass.
- [ ] G005 [G] Phase 5 quality gate

---

## Phase 6: User Story 4 — Turning the halo on or off (P2)

**Goal**: The Cloud halo tick box saved per user, and Comic style winning while ticked.
**Independent test**: Untick, reload and open the Overlay terminal: no halo. Tick: it returns. With Comic on, the note says the halo is hidden.

- [x] T019 [US4] Verify end to end on the demo board (quickstart steps 4–6):
  - unticking sets `data-halo="off"`, saves `halo: false`, and survives a reload;
  - Comic hides the halo and the note says so.

  Fix any gap in `Header.tsx`, `Appearance.tsx` or `halo.css`. The code for this story lands with T005, T007, T013 and T014; this task closes it.
- [ ] G006 [G] Phase 6 quality gate

---

## Phase 7: Polish & cross-cutting

- [x] T020 *(as first built; later rounds changed it — see Phase 8)* [P] [V] Catalogue, composed per language (XI-b) by the i18n-specialist for `ar`, the same keys in `i18n/en/board.json` and `i18n/ar/board.json`:
  - settings: `settings.appearance`, `settings.appearance_summary`, `settings.appearance_summary_effects`, `settings.effects`, `settings.colours_matrix`, `settings.halo`, `settings.halo_note`, `settings.halo_hidden_comic`, `settings.halo_hidden_contrast`, `settings.halo_still_motion`, `settings.theme_system_now_dark`, `settings.theme_system_now_light`;
  - preview: `settings.preview`, `settings.preview_tool_body`, `settings.preview_needs_body` (titles reuse `palette.title` and `nav.needs_you`);
  - saving: `settings.not_saved_what` (Try again reuses `wizard.try_again`);
  - menu and palette: `settings.menu_workspace` (the palette group reuses `inav.settings`).

  Reuse existing keys where one already says the concept. Record the Arabic as unconfirmed in the catalogue's metadata, as earlier features did. Run `uv run python scripts/check_i18n_parity.py` and the board's `no-ui-literals` test.
- [x] T021 [P] `docs/design/README.md`:
  - **Palettes**: six palettes, adding Matrix and its intent.
  - **Effects**: Comic style and the Cloud halo (meanings → tokens, when it is off, `data-halo` and `data-halo-tone`).
  - **Account menu**: the account menu now holds Appearance.
  - Link `specs/014-appearance-halo-matrix/contracts/me-api.md` for `/api/v1/me`.
- [x] T022 *(checked in the in-app review on the demo board, 2026-10-31; a real foldable drag and SC-005's measured run remain for the maintainer)* Rebuild the bundled board (`(cd board && npm run build)`) so `src/rubban/service/static/` carries the change, as earlier features did. Then run the quickstart by hand on the demo board, light and dark, in English and Arabic, at 390 × 844 and desktop: menu fit (SC-003), the 3-action palette change (SC-004), reduced-motion and increased-contrast behaviour. SC-005: in the in-app browser, register a `PerformanceObserver` for `long-animation-frame` (falling back to `longtask`), then run 30 s of scripted input: key events into the Overlay terminal plus `scrollBy` steps over a long demo conversation at desktop width, and scrolling only at 390 px. Run it with the halo on and off; on must record at most one more frame over 50 ms than off.
- [ ] G007 [G] Final quality gate (full: every profile check, tests, build, i18n parity, private-data scan, gitleaks)

---

---

## Phase 8: Maintainer rounds after the first build (2026-10-31)

Each was asked for on the running board; done in this order.

- [x] T023 [US1] Floating, a third terminal position (FR-001a): `TerminalSheet.tsx` (`TERMINAL_PLACES`, `data-halo-cloud`, the window form) and `halo.css` (the cloud: a solid core box + 104px with 128px corners, nine blobs drawn at random per opening via `cloudDraw()`, palette tint lobes, a pale mist on light boards, a cheap stand-in while moving, resizing or settling). Overlay is the bordered window again.
- [x] T024 [US2] Terminal window opacity (FR-001b): `board/src/app/terminalOpacity.ts` (80–100, default 98, per device, key `rubban.terminal.opacity.v2`), applied in `board/src/main.tsx` and `app.css`; the Appearance group, hidden on a phone.
- [x] T025 [US3] Per-palette terminal ground (FR-001c): `--terminal-ground` in every `tokens.css` block, set on the xterm through the same-origin bridge while Floating, restored on leaving; the xterm page made dark (`colorScheme`, a thin dim scrollbar).
- [x] T026 [US2] [US4] Style (Plain | Comic) and Effects (Glow around pop-ups) as independent choices (FR-011): `Appearance.tsx`, `Header.tsx`, `theme.ts`, `halo.css` (the halo replaces Comic's hard shadow on halo surfaces); keys `settings.style`, `settings.style_plain`, `settings.terminal_window`, `settings.terminal_opacity`, `settings.terminal_opacity_note`, `terminal.place_floating`; `settings.halo` renamed "Glow around pop-ups".
- [x] T027 Review fixes: comic save failures name Style; opacity floor keeps ink and dim AA over a white board (test); e2e appearance tests drive the Appearance dialog (`board/tests/e2e/board.spec.ts`) incl. Matrix; halo.css padding from tokens; Arabic notes agree with the renamed label; `tests/unit/live-refresh.test.tsx` covers the new place.

## Dependencies & execution order

- Phase 2 blocks everything (the API field, `PALETTES`, `applyHalo`, prefs callback).
- US1 (Phase 3) and US3 (Phase 5) are independent of each other. US2 (Phase 4) uses the halo for its preview but works without it. US4 (Phase 6) closes over US1 + US2.
- T020 (catalogue) is needed by T013–T015 at runtime and by the no-ui-literals test. Write the en/ar keys alongside T013–T015 (Constitution XI: write with, not after); T020 is the final parity pass.

## Parallel opportunities

- Phase 2: T005 and T006 are both board-side, in different files from each other and from the service tasks T002–T004.
- Phase 3: T008 and T009 touch different files once T007 exists.
- Phase 4: T012, T015 and T016 are in different files. T013 then T014 are sequential (Header imports Appearance).
- Phase 7: T020 and T021 are in parallel.

## Implementation strategy

MVP = Phase 2 + US1 (the halo) + US2 (the panel), the two P1 stories the maintainer asked for. Then Matrix (US3), the tick box closure (US4) and polish. Everything lands on the one branch; nothing is committed until the maintainer says so.
