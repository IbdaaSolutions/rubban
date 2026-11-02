# Research: 014 Appearance — cloud halo, Matrix, one place for the look

## R1. How to draw the halo

- **Decision**: Layered `box-shadow` on the surface itself, colours from `color-mix(in oklab, <token> N%, transparent)`, a one-off bloom through a registered custom property, then still.
- **Rationale** (INFERRED from the board's markup, 2026-10-31):
  - The Overlay terminal window has `overflow: hidden` (its iframe and resize corner). Pseudo-elements and child blobs outside its box would be clipped; `box-shadow` is not.
  - The command palette and Needs you overlay are `<dialog>`s in the top layer. Sibling glow elements would sit under their backdrops; `box-shadow` on the dialog is drawn above.
  - Shadows add no DOM nodes, so the Modal focus trap and the terminal frame are untouched.
  - A static shadow is rasterised once. A blurred element with a continuous transform animation would keep a compositor layer busy beside a live terminal (SC-005).
  - FR-005 allows a still halo; the bloom keeps the "rising out of a cloud" moment.
- **Alternatives considered**:
  - Blurred blob children with `filter: blur()` and drift, as on the design canvas: clipped by `overflow: hidden`, needs portals around top-layer dialogs, and runs a continuous animation. Rejected for this change; drift can return later as a separate wrapper if wanted.
  - `backdrop-filter` frosted surfaces: makes reading surfaces translucent (FR-007) and is costly over a terminal. Rejected.
  - An SVG or canvas glow: adds DOM and paint cost for the same look. Rejected.

## R2. Light vs dark glow

- **Decision**:
  - Dark mode uses higher alphas: the tint reads as light on a dark plane.
  - Light mode uses lower alphas and a small offset downwards: the tint reads as a coloured cloud, not a grey shadow (FR-004).
  - The mode is read from the same selectors tokens.css uses (`[data-theme]`, and the system-dark media query without `data-theme="light"`).
- **Rationale**: `mix-blend-mode` does not apply to shadows, but alpha alone is enough in both modes (checked visually on the canvas recipe).

## R3. Tone colours per palette

- **Decision**:
  - `tool` uses `--accent-fill` (the palette's filled primary) with `--accent` as the partner tint.
  - `needs` uses `--attention`, with a partner mixed 30 % towards `--ink`.
  - No new colour tokens.
- **Rationale**:
  - `--accent-fill` is the colour each palette uses for its primary action: orange in Ember, yellow in Candy and Pop, blue in Slate.
  - `--attention` already means needs you alone (design README).

## R4. Matrix palette values

- **Decision**: A complete contract block per mode, tuned to pass `palettes.test.tsx` (AA text, plane ladder ≥ 1.12:1, lines ≥ 1.6:1, lane hues ≥ 25° apart and ≥ 20° from the accent).
  - Dark: near-black green-tinted planes (`#050a07` chrome to `#1a2a20` raised), ink `#d4f5dc`, accent phosphor green.
  - Light: pale "terminal paper" planes (`#dfeee3` bg, white surface), ink `#0b1f12`, deep-green accent.
  - Needs you is amber, working is cyan, ready is chartreuse/lime (≥ 20° from the green accent), error is pink-red.
  - Exact values are fixed in implementation against the test.
- **Rationale**: "Matrix-like" is read as a colour palette (spec Assumptions); the test is the arbiter of contrast.

## R5. Saving and the unsaved note

- **Decision**:
  - `prefWriter`'s settle callback receives the set of failed fields, not a boolean.
  - Header maps fields to group names (Language, Theme, Colours, Effects), joins them with `Intl.ListFormat` in the board language, and offers Try again.
  - Try again writes the current values of the failed fields.
- **Rationale**: FR-013 asks for a per-kind report and a retry. The per-field failure tracking already exists (010 review). Nothing is queued: a retry is a user action (XII).

## R6. Opening the dialog without breaking focus

- **Decision**: `appearanceStore.ts` exposes `openAppearance()`, which dispatches a window event Header listens for. Callers close their own menu or palette first, then call it on the next tick, as `openConsole` does.
- **Rationale**: The shared `Modal` returns focus to whatever had focus when it opened. Opening after the opener has restored focus makes that the menu button or the palette's opener. If that element is gone, Modal's documented fallback applies, and Header passes the avatar or menu button as `returnFocus`.

## R7. System mode, reduced motion and contrast in the notes

- **Decision**: One small `useMedia(query)` hook (matchMedia with a change listener) inside Appearance.tsx. It covers `prefers-color-scheme: dark` ("System, now dark"), `prefers-reduced-motion: reduce` (still) and `prefers-contrast: more` or `forced-colors: active` (hidden).
- **Rationale**: FR-011 and FR-012b. Reading the media queries directly is truthful about what the system currently asks for.
