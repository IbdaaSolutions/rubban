# Contract: device look and pane sizes (board only)

The board is shared by the Python and Rust apps (D-44); no service route changes. This contract is
between `deviceLook.ts` (state), `main.tsx` (applies it before first paint), the Appearance page
(changes it) and the theme CSS (draws it).

## `<html>` attributes

Absent means the default. Each is set by an `apply*` function in `deviceLook.ts` at boot and on
change.

| Attribute | Values | Theme effect |
|---|---|---|
| `data-conversation` | `full` | `--column: 100%` |
| `data-column` | `narrow`, `wide` | `--column: 48rem` / `72rem`; no effect with `data-conversation="full"` |
| `data-messages` | `plain` | agent replies drawn without a card (016's look); Comic always draws cards |
| `data-text` | `small`, `large`, `larger` | root font size 93.75% / 112.5% / 125%; terminal text unaffected |
| `data-density` | `compact` | spacing tokens `--space-2`…`--space-5` and desktop row heights about 25% smaller; `--touch` kept |
| `data-motion` | `reduce` | transitions and animations end at once, smooth scroll off; same as the system's reduced motion |

## Resize handle (`components/Divider.tsx`)

Every handle (sidebar edge, Both divider, terminal pane border) is one `Divider`:

- `role="separator"`, `tabIndex=0`, `aria-label`, `aria-orientation` (vertical when it moves
  along the inline axis), `aria-valuemin/max/now`, `aria-valuetext`.
- Keys: arrows along its axis step (following `direction`), Shift for a big step, Home/End to the
  limits, Enter resets. Double-click resets. Pointer capture while dragging; `onLive` during,
  `onChange` once at release; a lost capture ends the drag cleanly.
- Hit area 7px on fine pointers, 24px on coarse pointers; the line shows on hover, drag and focus,
  with a focus outline, so the affordance is not colour alone.

## Routes

- `/-/appearance` (router name `appearance`): the Appearance page, for every signed-in user.
