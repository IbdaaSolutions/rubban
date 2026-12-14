# Feature Specification: Appearance page and resizable panes

**Feature Branch**: `019-appearance-panes`
**Created**: 2026-12-07
**Status**: Implemented
**Input**: "A full Appearance section in settings, and resizable panes." Appearance moves from a
pop-up sheet to a settings page with a new Conversation width choice; the sidebar and split panes
can be resized by dragging and by keyboard; wide tables and code blocks in a message get a rule
for the centred column. Builds on [014 appearance](../014-appearance-halo-matrix/spec.md),
[016 quiet board](../016-quiet-board-solid-terminals/spec.md) and the settings frame from 017.
Starts from the uncommitted centred column (a conversation's thread and composer in one centred
column, 60rem by default).

## Clarifications

### Session 2026-12-07

- Q: How should split panes work? → A: The head's switch gains a third place, "Both": the conversation and the terminal area side by side or stacked, one draggable divider; the terminal area keeps its 016 panes inside it (option A; not the conversation as a pane, not a second conversation).
- Q: Which further choices does the Appearance page gain? → A: Text size, Density, Column width (when Centred), Reduce motion, and a Reset layout action. Not a code font size. (Message style was added by the next question.)
- Q: May wide tables and code blocks grow wider than the centred column? → A: Yes, up to the pane's width, centred on the column; wider still, they scroll inside their own frame. Prose keeps the reading measure.
- Q: Should an agent's reply have its own bubble? → A: Yes, as an Appearance choice, Message style: Bubbles (the default) or Plain text (016's look); Comic style always draws cards. In a bubble, a wide table or code block stays inside the card and the card grows with it, up to the pane's width.
- Q: Are the new choices kept per device or with the user? → A: Per device (this browser), like Terminal opacity and pane sizes; Theme, Colours, Style and Effects stay saved with the user.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Appearance is a settings page (Priority: P1)

Everything about how the board looks is on one Appearance page that looks and behaves like the
other settings pages: a back link, a title, a short lede, a list of its sections beside the cards
(above them on a narrow screen). It holds Theme, Colours, Style, Effects, the Terminal window's
opacity, a new Conversation width and the choices in User Story 6. The account menu's "Appearance" item and the command
palette's "Appearance" command open the page. The pop-up sheet is gone.

**Independent Test**: open the account menu, choose Appearance. The page opens with its sections;
change the theme and the board changes at once; press Back and return to where you were. Do the
same from the command palette.

**Acceptance Scenarios**:

1. **Given** any board screen, **When** Appearance is chosen from the account menu or the command
   palette, **Then** the Appearance page opens with its own address, so Back returns to the
   previous screen and a reload stays on the page.
2. **Given** the Appearance page, **When** any choice is changed, **Then** it applies at once,
   without a save button, as the sheet did.
3. **Given** a choice that the service could not save, **Then** the page says which one and
   offers Try again, as the sheet did (014 FR-013).
4. **Given** a phone, **Then** the page is one column, every control works by touch, and the
   section list sits above the cards.
5. **Given** any signed-in user (not only the owner), **Then** the page is available: it holds
   that user's own look.

---

### User Story 2 - The conversation can be centred or full width (Priority: P1)

On a wide window the conversation reads as one centred column (today's uncommitted default).
Someone who prefers the old layout (their messages at the pane's end edge, the agents' at its start
edge) chooses Full width on the Appearance page.

**Independent Test**: on a 1600px-wide window, open a conversation: thread, activity line,
needs-you cards and composer line up in one centred column. Choose Full width: they span the
pane, as before this feature. Choose Centred again: the column returns.

**Acceptance Scenarios**:

1. **Given** no choice made, **Then** the conversation is Centred.
2. **Given** Full width, **Then** messages, the activity line, the needs-you cards, the
   writing-off notice and the composer use the pane's full width, as before the centred column.
3. **Given** Centred and a pane narrower than the column, **Then** nothing changes from Full
   width: the column only matters when there is room to spare.
4. **Given** right-to-left text direction, **Then** both choices mirror correctly (the user's own
   messages at the end edge, the agents' at the start edge).

---

### User Story 3 - The sidebar can be resized (Priority: P1)

The sidebar's inner edge can be dragged to make it wider or narrower, within limits, and the
width is remembered. The same edge can be moved with the keyboard.

**Independent Test**: drag the sidebar's edge 100px wider and reload: it is still wider. Focus
the edge with Tab and press the arrow keys: it moves in steps; Home and End reach the limits.
Double-click the edge (or press Enter on it): back to the default width.

**Acceptance Scenarios**:

1. **Given** a window 768px or wider, **When** the sidebar's edge is dragged, **Then** the
   sidebar follows the pointer between a minimum and a maximum width and stops at them.
2. **Given** the edge has focus, **When** an arrow key along the edge's axis is pressed, **Then**
   the sidebar moves one step; with Shift, a larger step; Home and End go to the minimum and
   maximum. The arrow keys follow the text direction (the edge is on the other side in RTL).
3. **Given** a new width, **Then** it is remembered on this device and restored after a reload.
4. **Given** the sidebar is collapsed, **Then** there is no edge to drag; expanding it restores
   the remembered width.
5. **Given** a phone (and a very short screen, where the sidebar is a drawer), **Then** the
   drawer stays as it is today and has no edge to drag.
6. **Given** the edge, **Then** screen readers announce it as a resizable separator with its
   current value, and its look on hover and focus shows it can be dragged.

---

### User Story 4 - Split panes beside the conversation (Priority: P2)

On a wide screen a session's conversation and its terminal can be seen at the same time, side by
side or one above the other, and the split between them can be dragged left and right, or up and
down, and moved by keyboard. The split and its sizes are remembered.

The session head's switch gains a third place, **Both**: the conversation and the session's
terminal area together, side by side or stacked (a choice beside it), with one divider between
them. The terminal area inside Both keeps its own 016 panes and dividers as they are. The
conversation is not a pane of 016's pane tree, and only one conversation is shown at a time.

**Independent Test**: on a 1440px-wide window, open a session and show the conversation and the
terminal side by side; drag the divider; switch to stacked; reload: the same arrangement and
sizes return. Move the divider with the arrow keys.

**Acceptance Scenarios**:

1. **Given** a split, **When** its divider is dragged, **Then** both sides resize live, and
   neither becomes narrower (or shorter) than a usable minimum.
2. **Given** the divider has focus, **Then** the arrow keys move it in steps, Shift for larger
   steps, Home and End to the limits; Enter (or a double-click) returns it to an even split.
3. **Given** a split and its sizes, **Then** they are remembered on this device for this user and
   project, and restored after a reload.
4. **Given** the session's area becomes too narrow for both sides (a narrow window or a wide
   sidebar), **Then** the board falls back to one
   side at a time with the head's switch, without forgetting the remembered split.
5. **Given** a phone, **Then** the layout is today's: one screen at a time, the terminal sheet,
   no split.
6. **Given** a terminal shown in a split, **Then** it is the same terminal as before (no new
   session is started by showing it), and a terminal set to Overlay or Floating is unaffected.

---

### User Story 5 - Wide tables and code blocks in a centred conversation (Priority: P2)

A message with a wide table or a long code line stays readable in the centred column. The prose
of a message keeps its reading width; the wide part may use more of the pane.

The rule: in Centred, a table or code block may grow past the
column up to the pane's full width (less its margins), centred on the column; if it is wider still,
it scrolls sideways inside its own frame, never the page. The message's prose stays at the reading
measure. Full width follows the same rule (the column is the whole pane).

**Independent Test**: in the demo board, open a message with a twelve-column table and a
200-character code line on a 1800px window: the table and code block use the extra width and the
prose around them does not. On a 1000px window they scroll sideways inside their frames.

**Acceptance Scenarios**:

1. **Given** Centred and a wide table, **Then** the table is as wide as it needs up to the pane's
   width, and scrolls sideways inside itself beyond that.
2. **Given** a wide part, **Then** the page itself never scrolls sideways.
3. **Given** RTL, **Then** the wide part grows evenly on both sides of the column, and code stays
   left-to-right.

---

### User Story 6 - Text size, density, column width, motion and reset (Priority: P3)

The Appearance page also has: **Text size** (Small, Default, Large, Larger; the whole board's
text, never the terminal's), **Density** (Comfortable, today's look, or Compact: tighter sidebar
rows, lists and message spacing), **Column width** (Narrow, Default, Wide; shown and applied only
when Conversation width is Centred), **Reduce motion** (Follow the system, or Always reduce) and a
**Reset layout** action that puts the sidebar width and the Both split back to their defaults,
and **Message style**: Bubbles (the default; an agent's reply in its own card, as the user's own
messages are) or Plain text (replies as text on the page, 016's look). A separate code font size
is out of scope.

**Independent Test**: set Text size to Large, Density to Compact and Column width to Wide: the
board's text grows (the terminal's does not), lists tighten, the centred column widens; reload:
all three stay. Choose Reset layout: the sidebar and the Both split return to their defaults.

---

### Edge Cases

- A remembered sidebar width larger than the current window allows: the sidebar uses the largest
  width that still leaves the main pane its minimum; the remembered value is kept for a wider window.
- A remembered split whose terminal or session no longer exists: that side falls away and the
  conversation fills the area.
- A drag that leaves the window, or a pointer released over a terminal or a frame: the drag ends
  cleanly and the terminal does not take the pointer.
- Text size larger than default with a narrow sidebar: labels truncate with their full
  text available, never overlap.
- Two tabs of the board on one device: a size changed in one is picked up by the other, as panes
  already are.
- Storage off or full: sizes and device choices still apply for this visit, and nothing breaks.
- An old link or a habit that opened the Appearance sheet: the account menu and palette open the
  page; no other entry point keeps the sheet.

## Requirements *(mandatory)*

### Functional Requirements

**Appearance page**

- **FR-001**: The board MUST have an Appearance page in the shared settings layout (back link,
  title, lede, section list), at its own address under the signed-in user's pages, available to
  every signed-in user.
- **FR-002**: The page MUST hold, in this order, Theme, Colours, Style, Effects, Message
  style, Text size, Density, Conversation width (with Column width), Motion, Terminal window
  opacity and Layout (Reset layout), each as its own section in the section list. On a phone,
  Terminal window opacity and Layout are left out: a phone's terminal is always the solid sheet
  and it has no resize handles.
- **FR-003**: The account menu's Appearance item and the command palette's Appearance command
  MUST open the page; the pop-up sheet MUST be removed.
- **FR-004**: Every choice MUST apply at once, without a save button. A choice saved by the
  service MUST say when it was not saved and offer Try again (014 FR-013), and the page MUST
  never claim a choice was saved when it was not (Principle V).
- **FR-005**: The page MUST keep the live preview the sheet had, so a choice's effect is visible
  without leaving the page.
- **FR-005a**: The page MUST also offer Text size (Small, Default, Large, Larger) for the board's
  text but not the terminal's, Density (Comfortable, Compact), Column width (Narrow, Default,
  Wide; only when Centred), Reduce motion (Follow the system, Always reduce), Message style
  (Bubbles, the default, or Plain text; Comic style always draws cards), and a Reset layout action
  that restores the default sidebar width and Both split and says that it did.

**Conversation width**

- **FR-006**: Conversation width MUST offer Centred (default) and Full width, each a labelled
  option with a short note.
- **FR-007**: Centred MUST put the thread, its activity line, the needs-you cards, the writing-off
  notice and the composer's contents in one column centred in the pane; Full width MUST restore
  the layout before the column.
- **FR-008**: The column's width MUST come from a design token, not per-component values.

**Resizing**

- **FR-009**: From 768px wide (where the sidebar is a column), the sidebar's inner edge MUST be a
  resize handle, by pointer (mouse, pen, touch) and by keyboard, between a minimum and a maximum
  width that keep the sidebar usable and the main pane at least its minimum width.
- **FR-010**: Every resize handle (the sidebar's and each split's) MUST be focusable, be announced
  as a separator with its orientation and current value, move by arrow keys in steps (larger with
  Shift), reach its limits with Home and End, reset with Enter or a double-click, and follow the
  document's direction.
- **FR-011**: Sizes MUST be remembered on this device: the sidebar width per user, splits per user
  and project. A stored size that no longer fits MUST be shown clamped and kept as stored.
- **FR-012**: The session head's switch MUST offer Conversation, Terminal and Both. Both MUST show
  the conversation and the terminal area side by side or stacked (the user's choice, remembered),
  with one divider between them; the terminal area keeps 016's panes. The divider resizes both
  sides live with a minimum per side. Both falls back to one side at a time with the switch when
  the session's own area is too narrow (or, stacked, too short) to hold both sides, and is offered only while the terminal's place is Docked (Overlay and
  Floating keep working as today). Showing the terminal in Both never starts a session
  (Principle VI).
- **FR-013**: On a phone, and wherever the sidebar is a drawer, the layout MUST stay as today: no
  resize handles and no splits.
- **FR-014**: Resizing MUST NOT send anything to a session except the terminal's new size, which
  terminals already send when their pane changes size.

**Wide content**

- **FR-015**: A table or code block in an agent's message MAY grow past the column up to the
  pane's width (less its margins). In Plain text each one is at least the column wide and centred
  on it, so one that fits starts where the column starts; with Bubbles it stays inside the reply's
  card, which grows with it, centred on the column. Beyond the pane's width it MUST scroll sideways
  inside its own frame. Full width follows the same rule with the column already the whole pane. Before
  019 a rule meant for prose also capped tables at the reading measure; that cap is removed. The
  page MUST never scroll sideways, and the message's prose MUST keep the reading measure and start
  where the column starts.

- **FR-015a**: A reply's formats MUST read clearly in both message styles. Headings keep their
  order by size and stand apart from the text before them. Each fenced code block MUST be one
  framed unit with a head naming its language (data, never translated) and a Copy button that
  copies the code exactly, so two blocks in a row never read as one, and it MUST show no empty
  last line. A diff's added and removed lines MUST be marked by colour as well as by their own
  "+" and "-". An HTML comment in a reply MUST NOT be shown; other raw HTML stays visible as text.
  A table MUST take its direction from its own words (an English table in an Arabic board is not
  mirrored), and each cell's text keeps its own order. A code block whose fence names a known
  language MUST colour its keywords, strings, numbers, names and comments in the palette's own
  readable colours (comments dimmed and slanted); an unnamed or unknown language, a diff and a
  block over 100,000 characters (too long to colour quickly) stay plain, and Copy still takes the
  code as written.

**Language and access**

- **FR-016**: Every new board string (page title, lede, section names, option names and notes,
  separator labels, announcements) MUST be added to every active locale in the same change, the
  Arabic composed in Arabic and recorded as unconfirmed for review (Principle XI).
- **FR-017**: The page and the handles MUST meet WCAG 2.1 AA in every locale, in light and dark
  themes (Principle XII); a handle's affordance MUST not rely on colour alone.

### Key Entities

- **Appearance choices**: one user's look. Theme, colours, style and effects are saved with the
  user (as today). Terminal opacity, Conversation width, Column width, Text size, Density, Reduce
  motion and Message style are kept on this device.
- **Pane sizes**: the sidebar's width (per user, this device) and each split's arrangement and
  share (per user and project, this device).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: From any board screen, the Appearance page is reached in two actions (open the menu
  or palette, choose Appearance).
- **SC-002**: Every choice the sheet offered is on the page, and changing any one shows its effect
  within a second.
- **SC-003**: The sidebar and every split can be resized across their whole allowed range using
  only the keyboard, in their documented steps (any size in between by pointer), and the size
  survives a reload in 100% of tries on the same device.
- **SC-004**: On widths from 320px to 2560px, in English and Arabic, no board screen scrolls
  sideways, including messages with tables and code blocks.
- **SC-005**: At 375px wide the conversation and terminal layout is unchanged (no handles, no
  Both, the terminal sheet); the Appearance page and its choices are available, one column.
- **SC-006**: The maintainer accepts the runnable preview (demo board or mockup) before the full
  build starts.

## Assumptions

- Conversation width, Column width, Message style, Text size, Density, Reduce motion and Terminal
  opacity are per device, kept in this browser (a wide monitor and a laptop may want different layouts);
  theme, colours, style and effects stay saved with the user, as today. No service change is
  needed for this feature.
- The board is shared by the Python and Rust apps (D-44), so this feature is board-only and lands
  in both at once.
- Sidebar limits: about 12rem minimum and 28rem maximum, default today's 15rem; steps of about
  1rem, 4rem with Shift. Exact numbers are settled in plan.
- 016's terminal pane tree and its dividers' place and look are reused; the dividers' pointer and
  keyboard handling becomes the one shared resize handle, so every handle behaves alike.
- D-20 and D-43 stand: one collapsible sidebar, one thin session head, the terminal one switch away
  from the conversation; a split adds a way to see both, it does not remove the switch.
- A runnable preview is shown to the maintainer in the demo board (tests/fixtures/board_demo.py)
  before the full build (the 016 lesson).
- Tests stay few and go in the existing per-area files.
- Syntax colouring uses an existing, widely used highlighter with a fixed set of common languages
  rather than one written here (decided 2026-12-07, D-47 in `docs/decisions.md`).
