# Board UI contract (005)

These are the components, routes and keys the board exposes. Selectors are listed so e2e tests
and Chrome checks stay stable. The visual reference is `docs/design/reference/` (`rb-*` classes).
It is rebuilt here as React components and never imported.

## Routes (hash, `board/src/app/router.ts`)

The existing routes are unchanged. The added routes are:

| Route | Shows |
|-------|-------|
| `#/` | Home: the queue (Needs you · Running now · Quiet), then projects |
| `#/q/<project>/<card>` | Home with that queue item open. On a phone it is full screen, with "n of m" |
| `#/p/<project>` | the deck (was: the thread list beside the room) |
| `#/more` | phone More screen (wider screens redirect to `#/`) |

## Shell regions (`.shell[data-layout]`)

| Width | `data-layout` | Regions |
|-------|---------------|---------|
| <768 | `phone` | header, one main, `.bottom-tabs` |
| 768–1279 | `split` | header, `.rail`, `main`, context as `.drawer` |
| ≥1280 | `wide` | header, `.inav`, `.rail`, `main` (`.tabstrip` above), `.context`, `.app-footer` |

The full terminal opens as `.terminal-drawer` in `wide` (≥1280, taking the context pane's place
while open) and as `dialog.terminal-sheet` below. In `wide` the context pane can be hidden from its
header (`context.hide`); the thread header's Live session button brings it back. The choice is
kept per viewer in the browser.

At `split` (768–1279), navigation stays in the header: the project switcher, search, and the
account menu with language, theme, Users, Spaces and sign out.

## Components (new or reshaped)

| Component | Root selector | Notes |
|-----------|---------------|-------|
| `StateBadge` | `.state[data-state]` | glyph + word + optional source and age. `data-state` is one of the 11 display states |
| `SessionControl` | `.session-control` | Terminal · Open in Claude app. `icon` variant on phones and tiles. Each part is disabled with its reason (`terminal.off`, `card.no_remote`) |
| `PermissionCard` | `.perm[data-form=full\|compact\|touch]` | tool, LTR command block, folder, Allow once, Deny, Answer in terminal. Never a keyboard shortcut |
| `AgentRow` | `.agent-row` | rail row: identity mark, name, role, model, age, state, activity |
| `AgentTile` | `.tile` | deck tile. `.tile--waiting` gets an amber border |
| `NeedsBand` | `.band` | amber band above the deck |
| `TeamStrip` | `.team-strip` | one chip per session: glyph, name, word, age |
| `QueueList` | `.queue` | sections `#queue-needs`, `#queue-running`, `#queue-quiet`. A list whose items are links, with roving focus: J/K move focus. Each item's SessionControl sits beside its link, not inside it |
| `QueueDetail` | `.queue-detail` | the full PermissionCard or the reply, with context pane |
| `ContextPane` | `.context` | live-session facts, the SessionControl, the on-demand terminal |
| `TabStrip` | `nav.tabstrip` | ≥1280 only. Links with `aria-current="page"` (they open pages, so not ARIA tabs); arrow keys move between them |
| `Toolbar` | `.toolbar[role=toolbar]` | 005 tools: Terminal, Record. Absent tools render nothing |
| `StatusBar` | `.statusbar` | model: "sonnet", with "launch settings · since <launch start>" as its title and description; conversation age: "2 h", with "Rubban's record · started <time>". An unknown value shows "—" plus its reason in a tooltip and an accessible description |
| `AppFooter` | `.app-footer` | board connection, Rubban version, Claude Code version and whether it meets the minimum |
| `IconNav` | `.inav` | Home, Search, Projects and spaces, Settings, Users (owner) |
| `BottomTabs` | `.bottom-tabs` | Needs you (count) · Team · Lead · More |

## Keys

| Key | Where | Does |
|-----|-------|------|
| J / K | queue focused | move the selection |
| Enter | queue | open the selected item |
| T | queue | open the selected item's terminal |
| Alt/Option+0 | anywhere except text fields and the terminal | open the Lead |
| Alt/Option+1–9 | same | open agent *n* (deck order) |
| ←/→, Home/End | tab strip | move between tabs (mirrored in RTL) |

No shortcut answers a permission (FR-023). A test presses every shortcut above, with focus in
the queue, while a permission waits, and asserts that no answer request is sent. Activating a
focused Allow once or Deny button with Enter or Space is a deliberate press, not a shortcut, and
a test shows it works.

## Catalogue namespaces (new keys, every locale)

- `display.*`: the 11 state words.
- `source.cli` and `source.launch`.
- `queue.*`: titles, kinds, position "{{n}} of {{total}}" and keys help.
- `deck.*`: team, filters and empty state.
- `context.*`: the facts' labels.
- `tabs.*`, `toolbar.*`, `statusbar.*`, `footer.*`, `inav.*` and `bottom.*`.
- `keys.alt` (the modifier word).

The Arabic drafts in `docs/design/README.md` ("بلا إشارة", "إشارة قديمة") are proposals for the
i18n specialist to confirm.
