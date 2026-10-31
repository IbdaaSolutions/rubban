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
  - `<html>` has no `data-comic`;
  - `prefers-contrast` is not `more`;
  - `forced-colors` is not `active`.
- The halo never changes the surface's own background, text or focus ring.

## Appearance dialog

- **Opening**: `openAppearance()` from `board/src/app/appearanceStore.ts`. The account menu's Appearance entry and the command palette's Appearance command both use it.
- **Name**: a dialog named by its title ("Appearance"); a bottom sheet on a phone.
- **Content, in order**:
  1. Preview: a group with two labelled samples.
  2. Theme: a radio group with System, Light and Dark. System's label says the current mode.
  3. Colours: six swatch buttons, `aria-pressed` with a check.
  4. Effects: two checkboxes, Comic style and Cloud halo, each with its note. The halo note may state hidden or still, and why.
  5. A status note when a save failed, with a Try again button.

## Account menu (desktop menu and phone sheet)

The entries, in order:
1. The user's name (desktop).
2. Language.
3. Appearance, with the summary as its description.
4. A rule, then the "Workspace" heading and the owner's pages: Users, Spaces, Readiness, Danger zone (owners only).
5. A rule, then rub console (when offered).
6. A rule, then Sign out.

The unsaved note shows here too while any choice is unsaved.
