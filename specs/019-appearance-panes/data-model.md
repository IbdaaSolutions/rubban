# Data model: Appearance page and resizable panes (019)

Nothing new reaches the service. Theme, colours, style and effects stay saved with the user as in
014. Everything below is kept in this browser's `localStorage` by `board/src/app/deviceLook.ts`
(storage off: the choice holds for this visit only), picked up by other tabs through the `storage`
event, and drawn through attributes on `<html>` ([contracts/device-look.md](contracts/device-look.md)).

| Entity | Key | Values (default first) | Drawn as |
|---|---|---|---|
| Conversation width | `rubban.look.conversation` | `centred`, `full` | `data-conversation="full"` |
| Column width | `rubban.look.column` | `default`, `narrow`, `wide` | `data-column` (only while centred) |
| Message style | `rubban.look.messages` | `bubbles`, `plain` | `data-messages="plain"` |
| Text size | `rubban.look.text` | `default`, `small`, `large`, `larger` | `data-text` |
| Density | `rubban.look.density` | `comfortable`, `compact` | `data-density="compact"` |
| Motion | `rubban.look.motion` | `system`, `reduce` | `data-motion="reduce"` |
| Terminal opacity | (014, unchanged) | 014's range | 014 |
| Sidebar width | `rubban.sidebar.<user>` | rem, 12–28, default 15, quarter steps; keys step 1rem, Shift 4rem | `--sidebar-w` on `.shell` |
| Both split | `rubban.both.<encoded user>:<project>` | `{on: false, dir: "row", ratio: 0.5}`; `dir` row/column; ratio 0.25–0.75; keys step 0.05, Shift 0.15 | `data-both`, `--both` on `.thread-body` |
| Terminal pane tree | (016, unchanged) | 016 | 016 |

## Rules

- A value that does not parse falls back to its default; a number is clamped on read (FR-011).
- A stored size that does not fit the window is shown clamped and kept as stored.
- The sidebar never goes under 12rem. Its maximum is what leaves the main pane 30rem. Where even
  the minimum cannot leave 30rem (a 768px window at Larger text is 38.4rem), the sidebar keeps
  12rem and the main pane takes the rest; it is not a drawer there.
- Reset layout: sidebar width to 15, every `rubban.both.<encoded user>:*` (through its store, so a project opened later this visit shows it) to ratio 0.5 and `row`; `on` is
  kept.
- Both is shown when `on`, the terminal's place is Docked, a project is open, not on a phone, and
  the session's area (the thread less its head) holds both sides' minimums in either direction (the remembered one first), and the sidebar is not a drawer (research R8); otherwise one place at a time, the
  stored split untouched.
