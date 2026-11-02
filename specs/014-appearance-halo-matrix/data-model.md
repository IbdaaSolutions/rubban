# Data model: 014

## board_user (SQLite, existing table)

| Column | Type | Change | Rule |
|--------|------|--------|------|
| `palette` | TEXT NOT NULL DEFAULT 'ember' | CHECK widened | IN ('ember','slate','tide','candy','pop','matrix') |
| `comic` | INTEGER NOT NULL DEFAULT 0 | unchanged | IN (0,1) |
| `halo` | INTEGER NOT NULL DEFAULT 1 | **new** | IN (0,1); every existing user gets 1 (on) |
| `theme` | TEXT | unchanged | system / light / dark |

Migration 26 follows migrations 23–25: the palette moves through a new column with the wider CHECK, the old column is dropped and the new one renamed. `halo` is added with its default. Every existing value is kept (FR-031).

## User appearance preferences (board state, from `/api/v1/me`)

| Field | Values | Unknown or absent value |
|-------|--------|-------------------------|
| `theme` | system, light, dark | system |
| `palette` | ember, slate, tide, candy, pop, matrix | ember (`knownPalette`) |
| `comic` | boolean | off (only an exact `true` turns it on) |
| `halo` | boolean | **on** (only an exact `false` turns it off, FR-030) |

Applied on `<html>`:
- `data-theme`, `data-palette` and `data-comic="on"`, as today.
- `data-halo="off"` only when the halo is off.

## Halo meaning (per surface, not stored)

`data-halo-tone` is set on a floating surface from what the board has observed:

| Surface | Tone | When |
|---------|------|------|
| Command palette dialog | `tool` | always while open |
| Terminal, Overlay and Floating window | `tool` | while its frame is shown; none while a notice shows (opening, off, failed); claims nothing about session health |
| Needs you overlay | `needs` | `view.kind === "item"` and the board is online; none for loading, held (read reply), gone (answered or expired) or offline |
| Needs you inline card | `needs` | rendered from the live queue: present only while waiting |
| Appearance preview samples | `tool` / `needs` | always (they are labelled samples) |

## Save state (Header, not stored)

`failed: Set<"theme"|"locale"|"palette"|"comic"|"halo">`. Each field enters the set when a write carrying it fails and leaves it when a later write carrying it succeeds. The note shows while the set is not empty.

## Per device (browser storage, not sent anywhere)

| Key | Values | Default |
|-----|--------|---------|
| `rubban.terminal.place` (010) | docked, overlay, floating (014) | docked |
| `rubban.terminal.opacity.v2` | whole percent, 80–100 | 98 |

## Palette token added

`--terminal-ground` in every palette block: the Floating terminal's own very dark ground (also set as
the xterm's background through the same-origin bridge). Terminal ink and dim text are AA on it, also when
composited at the minimum opacity over a white board.
