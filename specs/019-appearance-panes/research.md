# Research: Appearance page and resizable panes (019)

Labels follow `docs/research.md`: MEASURED (seen running), INFERRED (read from code or docs),
GUESSED (a choice to confirm in use).

## What the runnable preview already settled (MEASURED, demo board, 2026-12-07)

The preview was built before the plan, as the brief asked (the 016 lesson), and the maintainer
steered it in use: Appearance as a settings page, Conversation width, Message style (Bubbles by
default after the maintainer asked for replies in their own card), the sidebar edge, Both side by
side and stacked, the wide-content breakout, the formats audit (FR-015a), a reply's direction from
its own words, and syntax colouring (D-47). Checked at 1600px and 375px, English and Arabic, light
and dark; 337 board unit tests, tsc, eslint, i18n parity and the private-data check pass.

## R1 Text size

- **Decision**: one attribute on `<html>` (`data-text="small|large|larger"`, none for Default)
  scales the root font size: 93.75%, 100%, 112.5%, 125%. Every board size is in rem, so the whole
  board follows; the terminal's font is set in pixels by its own choice (`terminalStore.ts`
  `fontSize()`), so it does not.
- **Rationale**: one rule, no component change. Browser zoom and the user's own default font size
  still multiply with it (a percentage, not pixels).
- **Alternatives**: a `--text-scale` multiplied into each `--text-*` token (misses spacing and
  control sizes, so large text would crowd); CSS `zoom` (also scales the terminal and breaks pointer
  maths for the dividers).
- Sidebar limits and Both's thresholds are in rem, so they grow with the text (INFERRED, wanted:
  larger text needs a wider sidebar).

## R2 Density

- **Decision**: `data-density="compact"` lowers the spacing tokens `--space-2` to `--space-5` by
  about a quarter and the desktop row height tokens; `--touch` is untouched, so phone targets stay
  44px.
- **Rationale**: the spec asks for tighter sidebar rows, lists and message spacing; those all read
  the space tokens (Principle XII: tokens, not per-component values).
- **Alternatives**: per-component compact rules (many selectors, drift).

## R3 Column width

- **Decision**: `data-column="narrow|wide"` sets `--column` to 48rem or 72rem (Default 60rem);
  ignored under `data-conversation="full"`. The page shows the choice only while Centred.
- **Rationale**: FR-008 already puts the column in one token.

## R4 Reduce motion

- **Decision**: `data-motion="reduce"` makes the board behave as under
  `prefers-reduced-motion: reduce`: one global rule ends transitions and animations at once and
  turns smooth scrolling off, and the Appearance preview's `useMedia("(prefers-reduced-motion)")`
  also reads the device choice. "Follow the system" (default) adds nothing.
- **Rationale**: duplicating each of the existing reduced-motion blocks under a second selector
  would drift; a global end-state rule is the common pattern and the halo already stops under it.
- **Alternatives**: rewriting every `@media (prefers-reduced-motion)` block as a mixin (no CSS
  build step for that here).

## R5 Reset layout

- **Decision**: a button in a Layout section calls `resetLayout(user)` (already in
  `deviceLook.ts`): sidebar width to default, every Both split of this user to even and side by
  side, the Both switch itself kept. A polite live status says it was done.

## R6 One divider (merge with 016's `term-border`)

- **Decision**: `TerminalPanes.tsx`'s border uses `components/Divider.tsx` for behaviour (pointer
  capture, keys, Shift steps, Home/End, Enter and double-click reset, RTL) and keeps its own
  absolute position and terminal colour through `className="term-border"` and `style`. Its value
  is the pane share in percent, so `aria-valuenow` stays a percent as today; the terminal border
  gains Shift steps and `aria-valuetext`.
- **Rationale**: one behaviour to test and keep accessible; the spec's assumption ("016's
  dividers are reused, not replaced") holds for their look and place.

## R7 Touch target

- **Decision**: the visible line stays 2px and the hit area 7px on fine pointers; on coarse
  pointers (`@media (pointer: coarse)`) the hit area grows to 24px through a transparent
  pseudo-element centred on the line, for every divider (sidebar, Both, terminal).
- **Rationale**: Principle XII, "every function works by touch". 24px is WCAG 2.2's AA minimum
  (2.5.8) and fits between panes without covering content much; dividers only exist from 768px.

## R8 Both gated on the pane, not the window

- **Decision**: the thread's body is measured with a `ResizeObserver`. Each side has a minimum in
  rem: 24rem wide side by side, 12rem tall stacked. Both is offered when the body holds both
  minimums plus the divider (about 48.5rem wide, or 24.5rem tall), and never where the sidebar is a
  drawer (the same `useFoldedHead()` test the drawer uses, so a wide, short window has no split).
  The divider's limits come from the space: `min = side / size`, `max = 1 − min`, never looser than
  0.25–0.75. The shown ratio is clamped to them while the stored ratio is kept. The window gate
  (`BOTH_FROM`) goes.
- **Rationale**: a wide sidebar or a narrow window with the sidebar hidden changes the pane, not
  the window; the old gate offered Both in a pane too narrow to hold it.
- Fallback keeps the remembered split (US4 scenario 4).

## R9 The three-way switch (decisions log)

- **Decision**: D-48 in `docs/decisions.md` amends D-43 and D-20: the session head's switch has
  three places, Conversation, Terminal and Both; Both is Docked-only and wide-only; the terminal
  stays one switch away. **No constitution amendment**: Principle VI holds (Both never starts a
  session), Principle IV untouched.

## R10 e2e

- **Decision**: `board/tests/e2e/board.spec.ts` `openAppearance` follows the menu item to the page
  (region "Appearance") instead of a dialog; `choose` works on the page, then goes Back. No new e2e
  file.
