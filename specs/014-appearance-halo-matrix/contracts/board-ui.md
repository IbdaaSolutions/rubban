# Contract: board UI hooks (014)

## Document attributes (`<html>`)

| Attribute | Set by | Meaning |
|-----------|--------|---------|
| `data-palette="matrix"` | `applyPalette` | the sixth palette |
| `data-halo="off"` | `applyHalo(false)` | the user turned the halo off; absent means on |

## Surface attributes

- `data-halo-tone="tool" | "needs"` on a floating surface opts it into the halo with that meaning (data-model.md says when each applies). Omit the attribute for no halo.
- `data-halo-size="sm"` is a tighter halo for surfaces inside a scrolling frame (the Needs you inline cards).
- The halo is drawn only when all of these hold:
  - `<html>` has no `data-halo="off"`;
  - `prefers-contrast` is not `more`;
  - `forced-colors` is not `active`.
- The halo never changes the surface's own background, text or focus ring. Under `data-comic` it
  replaces Comic's hard offset shadow on these surfaces (the ink outline stays).
- The Floating terminal window carries `data-halo-cloud` (`"lit"` while its frame shows), `data-ground="palette"`
  once its xterm takes the palette's `--terminal-ground`, `data-settling` while the screen resizes, and the
  per-opening draw `--cloud-s1..9`, `--cloud-p1..5` (0–1). Its cloud is drawn whatever the effect choice,
  except under `prefers-contrast: more` or forced colours.
- `--terminal-window-opacity` on `<html>` (0.80–1.00, per device, storage key `rubban.terminal.opacity.v2`,
  default 0.98) applies to the Overlay and Floating window.

## Appearance dialog

- **Opening**: `openAppearance()` from `board/src/app/appearanceStore.ts`. The account menu's Appearance entry and the command palette's Appearance command both use it.
- **Name**: a dialog named by its title ("Appearance"); a bottom sheet on a phone.
- **Content, in order**:
  1. Preview: a group with two labelled samples (`tool` and `needs` halos).
  2. Theme: System (says the current mode), Light, Dark.
  3. Colours: six swatch buttons, `aria-pressed` with a check.
  4. Style: a radio, Plain or Comic style.
  5. Effects: one checkbox, Glow around pop-ups (the halo), with its note and, when it applies, why it
     is hidden (more contrast) or shown without its bloom (less motion).
  6. Terminal window: an opacity slider, 80–100 % (not on a phone).
  7. A status note when a save failed, naming its group, with a Try again button.

## Account menu (desktop menu and phone sheet)

The entries, in order:
1. The user's name (desktop).
2. Language.
3. Appearance, with the summary as its description.
4. A rule, then the "Workspace" heading and the owner's pages: Users, Spaces, Readiness, Danger zone (owners only).
5. A rule, then rub console (when offered).
6. A rule, then Sign out.

The unsaved note shows here too while any choice is unsaved.
