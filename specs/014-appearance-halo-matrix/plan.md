# Implementation Plan: Appearance — cloud halo, a Matrix palette and one place for the look

**Branch**: `014-appearance-halo-matrix` | **Date**: 2026-10-31 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/014-appearance-halo-matrix/spec.md`

## Summary

Three board changes on the existing appearance machinery (010):

1. **Cloud halo** — a palette-driven glow around four floating surfaces, drawn as layered
   `box-shadow`s whose colours are `color-mix()` of the active palette's tokens. A surface opts in
   with `data-halo-tone="tool|needs"`, set from observed state; `<html data-halo="off">`
   (the user's choice), Comic style, `prefers-contrast: more` and `forced-colors` switch it off.
   It blooms once (a registered custom property animated for 1.1 s) and is then still
   (research R1).
2. **Matrix palette** — a sixth palette block (light and dark, plus the system-dark copy) on the
   token contract, validated by the existing contrast test; the service accepts `matrix`.
3. **Appearance panel** — the account menu's inline Theme/Colours/Comic controls move into an
   Appearance dialog (bottom sheet on a phone) with Theme, Colours and Effects groups, a live
   preview and effective-state notes; the menu becomes grouped and short; the command palette
   can open it. The halo choice is saved per user (`halo`, default on).

## Technical Context

**Language/Version**: Python 3.14 (service), TypeScript 5 + React 18 (board)

**Primary Dependencies**: FastAPI + sqlite3 (service), Vite, react-i18next (board) — no new dependencies

**Storage**: SQLite `board_user` table — migration 26 adds `halo` and widens the palette CHECK

**Testing**: pytest (contract, store), vitest (board unit), existing palettes/i18n parity tests

**Target Platform**: The board in current evergreen browsers (Chrome, Safari, Firefox), phone to desktop

**Project Type**: Web application (Python service + React board)

**Performance Goals**: No extra long frames while typing in the Overlay terminal or scrolling (SC-005): the halo is static after a single 1.1 s bloom and adds no DOM nodes

**Constraints**: Tokens only (XII), every string in every locale (XI), state truthful (V), WCAG 2.1 AA

**Scale/Scope**: 6 palettes × 2 modes; 4 halo surfaces; 1 new dialog; ~20 new catalogue keys per locale

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | How this plan meets it |
|-----------|------------------------|
| I, II, III, VI (CLI, members, contexts, real sessions) | Untouched: board appearance only. |
| IV. The user's permissions stand | The halo decorates the Needs you surfaces; it adds no way to answer anything. |
| V. Truthful state | The tone comes from observed state only: the terminal gets the `tool` tint only while its frame shows and never claims health; `needs` only for a queue item still waiting while online (`view.kind === "item"`, inline notices from the live queue). Terminals showing a notice and answered/expired/read items get no halo (FR-003). A failed save is reported, never shown as saved; nothing is queued offline (XII). |
| VII. Documented interfaces | `/api/v1/me` gains `halo` and the palette value `matrix`: written in [contracts/me-api.md](contracts/me-api.md) and `docs/design/README.md`. No Claude Code interface involved. |
| VIII, X. Private / public-safe | No runtime data in the repo; the preview uses sample copy from the catalogue, no real names. |
| IX. Generic tool | No project-specific values. |
| XI. Multilingual and RTL | Every new string added to `en` and `ar` in the same change, Arabic composed by the i18n-specialist and recorded unconfirmed; summary built with named interpolation and `Intl.ListFormat` (no concatenation); logical properties only; the halo is symmetric. |
| XII. Every screen, tokens, AA | Halo colours are `color-mix()` of palette tokens; Matrix is a token block validated by `palettes.test.tsx`; reading surfaces stay opaque (FR-007), so measured contrast pairs are unchanged; dialog is the shared `Modal` (keyboard, focus return, sheet on phone). |

**Result**: PASS, no violations. Re-checked after Phase 1: PASS.

## Project Structure

### Documentation (this feature)

```text
specs/014-appearance-halo-matrix/
├── plan.md              # This file
├── research.md          # Phase 0
├── data-model.md        # Phase 1
├── quickstart.md        # Phase 1
├── contracts/
│   ├── me-api.md        # /api/v1/me: halo, matrix
│   └── board-ui.md      # data-halo / data-halo-tone, the Appearance dialog, menu grouping
└── tasks.md             # /speckit-tasks
```

### Source Code (repository root)

```text
src/rubban/store/db.py                 # migration 26: halo column, palette CHECK + matrix
src/rubban/service/auth/__init__.py    # User.halo; update_prefs(halo=)
src/rubban/service/app.py              # /api/v1/me returns halo; PATCH accepts halo, matrix
tests/contract/test_api_auth.py        # halo + matrix round trip (existing prefs test)
tests/unit/test_store.py               # migration 26 keeps existing choices

board/src/theme/tokens.css             # Matrix light/dark/system-dark blocks; --swatch-matrix-*
board/src/theme/halo.css               # NEW: the halo recipe (tones, theme light/dark, bloom, opt-outs)
board/src/theme/app.css                # swatch[data-swatch=matrix]; menu headings; appearance dialog; needs-inline room
board/src/app/theme.ts                 # PALETTES + matrix; applyHalo()
board/src/app/prefs.ts                 # PrefChange.halo; onSettled reports failed fields
board/src/app/Appearance.tsx           # NEW: dialog with preview, Theme, Colours, Effects, notes, Try again
board/src/app/appearanceStore.ts       # NEW: openAppearance() event, as consoleStore does
board/src/app/Header.tsx               # menu grouped; Appearance entry with summary; owns pref state
board/src/app/CommandPalette.tsx       # "Appearance" command
board/src/app/TerminalSheet.tsx        # data-halo-tone="tool" on the window form while its frame shows
board/src/app/NeedsYouOverlay.tsx      # data-halo-tone="needs" on the overlay (item) and inline cards
board/src/app/App.tsx                  # applyHalo(me.halo) at sign-in
board/src/api.ts                       # Me.halo; updateMe(halo)
board/tests/unit/palettes.test.tsx     # matrix in PALETTES; halo apply; Appearance groups
i18n/en/board.json, i18n/ar/board.json # new keys
docs/design/README.md                  # Palettes (+Matrix), Effects (halo)
```

**Structure Decision**: Existing web-application layout (service in `src/rubban`, board in
`board/`, one shared catalogue in `i18n/`). New board files sit beside their peers
(`consoleStore.ts` pattern for the open event, `comic.css` pattern for an effect stylesheet).

## Design notes

- **Halo recipe** (`halo.css`): `[data-halo-tone]` sets `--halo-tone`/`--halo-partner` per tone
  (`tool`: `--accent-fill` + `--accent`; `needs`: `--attention` + its mix with `--ink`).
  Dark (`data-theme="dark"`, or system dark without `data-theme="light"`) and light define
  alpha levels. The surface keeps its own opaque background and gets
  `box-shadow: <its existing shadow>, rim, inner glow, two offset tinted glows, a wide mist below`.
  Active only under `:root:not([data-halo="off"]):not([data-comic])`, and not inside
  `@media (prefers-contrast: more)` or `(forced-colors: active)`.
- **Bloom**: `@property --halo-k { syntax: "<number>"; initial-value: 1 }`; alphas are multiplied
  by `--halo-k`; `animation: halo-bloom 1.1s var(--ease)` from 0 to 1 when the tone attribute
  first applies; none under reduced motion. Browsers without `@property` simply show the halo.
- **No drift**: the halo is still after its bloom (FR-005 allows it), so FR-008's pause while moving or hidden holds trivially; a browser without `color-mix()` or `@property` keeps the plain `var(--shadow)` (the first layer of the stack is the existing shadow and the declaration is inside `@supports (color: color-mix(in oklab, red, blue))`).
- **Needs inline**: `.needs-inline` gets block padding so its cards' glow is inside its own
  scroll frame (FR-009); the inline cards use a smaller recipe (`[data-halo-size="sm"]`).
- **Terminal**: only `form === "window"` with its frame shown gets `data-halo-tone="tool"`.
- **Appearance dialog**: `Modal variant="sheet"` with `title`; Header keeps the state and passes
  it in; opening from the menu or palette goes through `openAppearance()` after the opener has
  closed and returned focus, so the Modal's focus return lands on the opener (FR-014).
- **Saving**: `prefWriter`'s `onSettled` reports the failed field set; Header shows
  "Not saved: {{what}}" with `Intl.ListFormat` over the group names and a Try again button that
  re-sends the current values of the failed fields; the note lives in Header, so it survives the
  dialog closing (FR-013).

## Complexity Tracking

No constitution violations to justify.
