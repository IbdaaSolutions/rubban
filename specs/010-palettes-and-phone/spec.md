# Feature Specification: Palettes and a phone board that works

**Feature Branch**: `010-palettes-and-phone`
**Created**: 2026-10-21
**Status**: Draft
**Input**: Maintainer, after 006–008 shipped: "I do not like the theme in general. The colors are
still blended, too similar. Everything looks flat. Just design a completely different color
palette. I do like orange to be shown here and there. Dark and light mode. Maybe a different
color palette that I can press a button and change." And: "viewing the page on mobile just
doesn't work. The terminal doesn't show. We've got a lot of stuff that, on a mobile page, is
overflowing the conversation. So it's just useless. Do some deep browsing into the mobile pages
in Chrome and design different things and stuff we can hide. I'll leave that to you."

## Context

### What the phone audit found (MEASURED, 2026-10-21, demo board at 390 × 844, Chrome)

The board was opened at 390 × 844 CSS px with `scripts/dev.sh demo --terminal --composer`, then
again at 390 × 500, which stands in for an open on-screen keyboard.

1. **A thread leaves almost no room for the conversation.**
   - These stack above and below the messages:
     - the app header (≈55 px);
     - the thread head (≈75 px);
     - the full status bar, with model, effort, context, lines, cost, conversation time, Compact and Restart (≈150 px);
     - in the lead's thread, the team strip (≈45 px);
     - the "Your messages and this agent's replies…" notice (≈75–90 px);
     - the composer: a saved-prompts row, the text box, an Attach/Send row, and a hint or status line (≈230 px);
     - the bottom tabs (≈55 px).
   - The messages get **≈90–170 px** of 844.
   - With the keyboard open (500 px), the messages get **0 px**, and the lead's text box is pushed off screen.
2. **The terminal button looks dead.**
   - When the web terminal is off or unavailable, its reason sits only in a hover tooltip (`title`), and a touch screen never shows one. The tap does nothing visible.
   - When the terminal is on, it opens full screen, but:
     - its hint is about Ctrl+], a key a phone does not have;
     - there are no keys for Esc, Tab, arrows or Ctrl‑C;
     - the text runs at the session's desktop size until the phone's own size takes over.
3. **The thread head's subtitle is cut to noise.** It reads "Clau… 1… Remo…": three truncated items in one line.
4. **Home rows are squeezed.**
   - Every queue row carries two icon buttons (terminal, app) beside its text.
   - The Rate-limited row's Retry splits its text into a narrow column.
   - The header's count of what needs you (4) and the bottom tab's badge (6) disagree, with nothing saying why.
5. **Menus read as long pages.** The thread's ⋯ menu holds paragraphs (Lock's explanation, a busy note) in a narrow dropdown that runs off the screen bottom.
6. **The colour.** In both themes, the planes (frame, list, thread, cards, composer) sit within a few lightness steps of one teal-tinted hue. Lines barely show, and accent, working and selected all share that teal. The maintainer finds it flat and confusing (screenshots, 2026-10-21).

## Constitution and decisions affected

- **V (truthful state).** Anything folded away on a phone still shows its source and age when opened. The folded summary never hides a stale or unknown state: it shows it.
- **IV.**
  - The terminal key bar sends a key only on a press, and only into the terminal the user opened. It never answers a prompt for the user.
  - The message box stays disabled while a permission decision is pending, in every layout.
- **XI.** Every new string is in every locale. Palettes never carry text. Direction comes from locale data.
- **XII.**
  - Every palette meets WCAG 2.1 AA in both modes.
  - State is never shown by colour alone.
  - Touch targets stay at 44 px or more.
  - There is no horizontal page scroll at 360 px.
- **Constitution theme line** ("Light and dark themes follow the system preference with a manual override") is unchanged. A palette is a second, independent choice beside it.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A palette that separates things, with orange in it (Priority: P1)

The maintainer opens the board and can tell its regions apart at a glance:
- the frame;
- the list of agents;
- the thread;
- message cards (theirs, the lead's, an agent's);
- the composer;
- the status strip.

They can also tell what needs them from what is working, ready or idle. Orange shows up in a few
meaningful places. In both light and dark, nothing blends.

**Independent Test**: open the demo in each palette and mode at 2000 and 390 wide. Every region
has its own plane, lines are visible on every plane, the lane colours are distinct hues, and axe
AA passes.

**Acceptance Scenarios**:

1. **Given** the default palette in dark mode, **When** the thread view is open, **Then** the frame, rail, thread canvas, message cards and composer are at distinct lightness steps of a neutral grey. Lines are visible between each. Orange marks the brand, the primary action and the active or selected item.
2. **Given** any palette and mode, **When** cards in different states are on screen, **Then** working, needs-you, ready, idle, error and offline each have their own hue as well as their own icon and word.
3. **Given** light mode, **When** the same view is open, **Then** the same separation holds, with cards on a tinted canvas and a visible shadow or line.

---

### User Story 2 - Change the palette with one press (Priority: P1)

From the account menu in the header, and from Settings, the user picks a palette from swatches.
The board changes at once. The choice is saved to the user, like the light/dark choice, so it
follows them to another device.

**Independent Test**: pick each palette in the header menu. The board recolours without a reload,
and after signing in again on a fresh browser the choice is still there.

**Acceptance Scenarios**:

1. **Given** the account menu, **When** the user presses a palette swatch, **Then** the board recolours immediately and the swatch shows as selected (not by colour alone).
2. **Given** a saved palette, **When** the user signs in elsewhere, **Then** the board opens in that palette.
3. **Given** the light/dark choice, **When** the palette changes, **Then** the light/dark choice is untouched, and the reverse.

---

### User Story 3 - A phone thread that is mostly conversation (Priority: P1)

On a phone, a thread is mostly messages. The status details, the explanatory notice, saved prompts
and tools fold into compact controls that open on a press.

**Independent Test**: at 390 × 844 the messages get at least 60% of the height. At 390 × 500
(keyboard open) the messages and the text box both stay visible.

**Acceptance Scenarios**:

1. **Given** a phone, **When** a thread is open, **Then** the status bar collapses to one line: the context meter, the model, and any stale or unknown flag. Pressing it opens a sheet with every reading, each with its source and age, plus Compact and Restart.
2. **Given** a phone, **When** a thread is open, **Then**:
   - the "Your messages…" notice is reduced to an info button that opens it;
   - the lead's team strip becomes one compact row that scrolls on its own;
   - the thread head shows the name and state only, with the rest in the ⋯ sheet.
3. **Given** a phone, **When** the composer is shown, **Then** it is one row: a saved-prompts button that opens them as a sheet, an attach button, an auto-growing text box and Send. The keyboard hint is hidden on touch. A busy or refusal reason shows as one line above the box, only when there is one.
4. **Given** a phone with the keyboard open, **When** the text box has focus, **Then** the bottom tabs and the app header step aside, and the messages and the box stay on screen.
5. **Given** a pending permission, **When** the phone composer is shown, **Then** it stays disabled with its reason, as on every layout.

---

### User Story 4 - The terminal works from a phone (Priority: P1)

**Independent Test**: on a phone, press Terminal. With the web terminal off, the reason appears on
screen. With it on, the session fills the screen, a key bar sends Esc, Tab, arrows, Ctrl‑C and
Enter on a press, and the text size can be changed.

**Acceptance Scenarios**:

1. **Given** the web terminal is off or unavailable, **When** the user taps Terminal on a phone, **Then** the reason shows on screen (a sheet or a note), not only in a tooltip. This holds for every control whose reason is only a `title` today.
2. **Given** the web terminal is on, **When** it opens on a phone, **Then**:
   - it fills the screen below a slim bar holding Close and a text-size control;
   - a key bar sits above the keyboard with Esc, Tab, ↑, ↓, ←, →, Ctrl‑C and Enter;
   - the Ctrl+] hint is hidden on touch.
3. **Given** the key bar, **When** a key is pressed, **Then** exactly that key goes to the terminal the user opened, and nothing else is sent.

---

### User Story 5 - Home and menus that fit a phone (Priority: P2)

**Acceptance Scenarios**:

1. **Given** Home on a phone, **When** queue rows are shown, **Then** each row is full width text with its state, source and age. The terminal and app actions move into the opened item, or into a single ⋯ per row. Retry sits on its own line.
2. **Given** the header counts what needs you, **When** the bottom tab also counts, **Then** both count the same set, or each says what it counts.
3. **Given** a phone, **When** a menu that holds explanations opens (the thread's ⋯, the account menu), **Then** it opens as a bottom sheet with a close control, is scrollable, and never runs off screen.


### User Story 6 - A project deck that says something (Priority: P1)

The maintainer opened a project on a 2000 px desktop (screenshot, 2026-10-21). The deck showed:
- eight identical tiles, each reading:
  - "medium" (the effort, unlabelled);
  - "Context —";
  - "Idle";
  - "Claude Code (SessionStart), 16 minutes ago", repeating the age already shown at the top;
- three buttons per tile (Open thread, Terminal, App);
- half the screen empty.

The maintainer called the page weird. Nothing on it told the agents apart, and every tile gave the same facts in the same words.

**Acceptance Scenarios**:

1. **Given** a deck, **When** it shows, **Then** each tile is one link that opens the agent's thread, with nothing nested inside it. The terminal and app actions are small icon buttons in the tile's header, outside that link.
2. **Given** a tile, **When** it shows its state, **Then** it is one line: an icon, the state word, the age, and the source in small text. The age is not repeated anywhere else on the tile.
3. **Given** a tile with readings, **When** it shows them, **Then** model, effort and context sit on one labelled line (for example "opus · effort medium · context 32%"). The line is left out when there is no reading.
4. **Given** a tile, **When** the agent has replied or worked, **Then** the last reply's first line, or the current activity, is the tile's main text.
5. **Given** several agents idle with nothing to show yet, **When** the deck renders, **Then** they collapse into one compact roster row (for example "8 idle · waiting for their first instruction") with each name as a link. Agents that need you and agents that are working come first, as full tiles.

### User Story 7 - Terminal overlay and scrolling (Priority: P2)

**Acceptance Scenarios**:

1. **Given** the terminal is open on a split or wide layout, **When** the user picks Overlay in its bar, **Then**:
   - the terminal floats over the thread and context area;
   - its background is about 92% opaque, so the board shows faintly behind it;
   - its text is fully opaque;
   - the choice is remembered per device.
   - Docked (today's pane) stays the default. On a phone the terminal stays full screen.
2. **Given** a session's terminal, **When** the user scrolls with the wheel, a trackpad or a swipe, **Then** it scrolls back through earlier output (FR-020), and typing returns to the prompt.

### User Story 8 - A permission mode set outside Rubban shows on the board (Priority: P1)

The maintainer's lead session showed "auto mode on (shift+tab to cycle)" in its terminal (screenshot, 2026-10-21). Rubban launches nothing in that mode (R5), so it came from the user's own Claude Code settings. Constitution IV requires that any mode beyond the default shows on the board while it is active.

**Acceptance Scenarios**:

1. **Given** Claude Code reports a session's permission mode, and the mode is anything but `default` or `plan`, **When** the card renders, **Then**:
   - a badge names the mode (for example "Auto mode");
   - the badge shows the reading's source and age;
   - it appears on the tile, the thread head and the queue.
   - Rubban never changes the mode.

### Edge Cases

- A phone in landscape (844 × 390): the same folding applies, and the composer never covers the messages.
- A foldable or tablet in the split layout (MEASURED 2026-10-21, the maintainer's unfolded foldable):
  - the lead's messages got about 130 of about 1,650 px;
  - the full notice, the three-row composer and the full status bar were all shown.
  - The compact thread (FR-017) applies there too.
- RTL (Arabic):
  - sheets, the key bar and the folded status line mirror;
  - terminal keys keep their meaning;
  - the terminal stays left-to-right.
- A palette saved by a newer board that this board doesn't know falls back to the default.
- High-contrast system settings (`prefers-contrast: more`) strengthen lines in every palette.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The board MUST offer three palettes, each with light and dark:
  - **Ember** (the new default): neutral graphite or paper planes, with orange as the accent;
  - **Slate**: cool blue-grey planes, a blue accent, and orange for what needs you;
  - **Tide**: the 006 teal palette, kept for continuity.
- **FR-002**: Each palette MUST define a plane ladder: frame < canvas < rail < card < raised, plus the composer panel and the status strip.
  - Adjacent planes MUST differ by at least 1.12:1 in contrast.
  - Lines MUST reach at least 1.6:1 against both planes they separate.
  - All text MUST be AA on every plane.
- **FR-003**: Each palette MUST give the six lanes distinct hues (working, needs-you or waiting, ready, idle, error, offline/unknown), and none may share the accent's hue except where the palette defines the accent as "needs you" (Slate).
- **FR-004**: The palette MUST be a user preference: stored with the user, returned by GET `/api/v1/me`, and set by PATCH `/api/v1/me` `{palette}`. An unknown value MUST give 400 `unknown_palette`. The default MUST be `ember`.
- **FR-005**: The account menu and Settings MUST offer the palettes as swatch buttons. The selected one MUST be marked by more than colour (a check and `aria-pressed`), and the change MUST apply without a reload.
- **FR-006**: On a phone (< 48rem), the status bar MUST fold to one line, and that line MUST show a stale or unknown state when there is one. Pressing it MUST open a sheet with every reading's value, source and age, plus Compact and Restart.
- **FR-007**: On a phone, the conversation notice MUST fold to an info button. The thread head subtitle MUST be dropped, with its items moved into the ⋯ sheet.
- **FR-008**: On a phone, the composer MUST be one row:
  - saved prompts behind a button that opens a sheet;
  - attach as an icon button;
  - an auto-growing text box, up to 40% of the viewport;
  - Send.
  - The keyboard hint MUST be hidden on touch-only devices.
- **FR-009**: On a phone, while the text box has focus and the visual viewport is shorter than the layout viewport, the app header and the bottom tabs MUST hide.
- **FR-010**: At 390 × 844 the message list MUST get ≥ 60% of the viewport height in a member thread and ≥ 50% in the lead's thread. At 390 × 500 with focus in the box, both the last message and the box MUST be visible.
- **FR-011**: Any control that is unavailable MUST show its reason on a press on touch devices, not only through `title`. This applies board-wide.
- **FR-012**: On a phone, the terminal view MUST have:
  - a slim bar (Close, text size A−/A+, remembered per device);
  - a key bar with Esc, Tab, ↑, ↓, ←, →, Ctrl‑C and Enter, each sending exactly that key on a press;
  - no Ctrl+] hint on touch.
  - The terminal itself MUST stay left-to-right and untranslated.
- **FR-013**: On a phone, Home queue rows MUST NOT carry the terminal and app buttons inline. They move into the opened item. Retry MUST sit on its own line.
- **FR-014**: The header's needs-you count and the bottom tab's badge MUST count the same set.
- **FR-015**: On a phone, the thread ⋯ menu and the account menu MUST open as bottom sheets, using the shared Modal primitive, with focus handling as specified there.
- **FR-017**: The compact thread chrome MUST apply in more places than the phone layout:
  - the folded status line (FR-006);
  - the notice behind ⓘ (FR-007);
  - the one-row composer (FR-008).
  - It applies wherever the primary pointer is coarse (touch), at any width, and wherever the viewport is shorter than 50rem.
  - On a desktop with a fine pointer and enough height, the full status bar and composer stay. The notice moves behind ⓘ on every layout: it repeats on every visit and costs about 80 px.
  - SC-001's ratio applies to the split layout on touch as well.
- **FR-018**: The deck tile MUST be one link plus header icon buttons, with:
  - one state line (icon, state, age, and the source in small text);
  - a labelled readings line, only when there is a reading;
  - the last reply or activity as its main text.
  - Idle agents with nothing to show MUST collapse into a roster row.
  - Agents that need you, then working agents, MUST come first.
- **FR-019**: The terminal bar MUST offer Docked and Overlay on split and wide layouts:
  - Overlay is about 92% opaque behind fully opaque text;
  - the choice is remembered per device, in try/catch storage;
  - phone is unchanged.
- **FR-020**: Wheel, trackpad and swipe in the terminal MUST scroll back through the session's earlier output. The maintainer chose this on 2026-10-21 over sending Up/Down.
  - Rubban turns tmux's `mouse` option on per session, for its own `rub_` sessions only, never in the user's global tmux config.
  - Typing returns to the prompt. A wheel puts the pane in tmux copy mode, which takes every key. So the first key after a scroll is held while the service takes that session's own pane out of copy mode (POST `/api/v1/cards/{id}/terminal/leave-scroll`, only while `#{pane_mode}` is `copy-mode`), and then it is typed as pressed. When the pane did leave, a held Enter, Escape, `q` or Ctrl-C is dropped: in copy mode it would only have left copy mode, and replayed it could answer a dialog out of view (IV). No tmux key binding or global option changes. Measured in plan.md ("Typing after a scroll").
  - Prompt history stays on the ↑ key and the key bar's ↑.
- **FR-021**: If Claude Code reports a session's permission mode (T060 measures where), the board MUST show any mode other than `default` or `plan` as a badge, with its source and age, on the tile, the thread head and the queue. Rubban MUST NOT change the mode.
- **FR-016**: Every new user-visible string MUST be in every locale, with Arabic composed in Arabic.

### Key Entities

- **User preference `palette`**: one of `ember`, `slate`, `tide`. Default `ember`. Lives beside `theme` and `locale`.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: At 390 × 844, the messages take ≥ 60% of the height in a member thread and ≥ 50% in the lead's thread. The 006 baseline is 11–20%.
- **SC-002**: At 390 × 500 with the keyboard open, the last message and the text box are both on screen.
- **SC-003**: On a phone, a press on Terminal always produces something visible: the terminal, or the reason it can't open.
- **SC-004**: The axe AA checks pass for all 3 palettes × 2 modes × phone, split and wide.
- **SC-005**: No horizontal page scroll at 360 px on every page.

## Assumptions

- Phone means the existing phone layout (< 48rem, `layout.ts`). Split and wide keep their structure and only take the palette.
- The keyboard-open state is detected with `window.visualViewport` (INFERRED: supported in iOS Safari 13+ and Chrome Android; to be confirmed on a device).
- The terminal key bar sends keys through the same terminal connection that typing uses, so no new service route is needed for it (confirmed in plan). FR-020's scroll gate adds one route, `.../terminal/leave-scroll`.
- On a phone the deck tile is the compact one: it leaves out the role and the readings line (FR-018), so the tile stays a name, a state line and the last reply. The readings stay one press away, in the thread's folded status line and its sheet (FR-006), each with its source and age.

## Out of Scope

- A user-defined custom palette or colour picker.
- Per-project palettes.
- A native app.
