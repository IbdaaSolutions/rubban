# Feature Specification: Board layout to the target design

**Feature Branch**: `005-board-layout` (not created yet; this spec is written ahead)

**Created**: 2026-10-20

**Status**: Draft (future; not clarified, not planned)

**Input**: Maintainer, 2026-10-20, after reviewing three layout directions for the board: "we'll
build towards this design and fill in the gaps in the code to add the missing functionality".
The design is in `docs/design/` (README, directions, tokens, screens). The layout chosen is the
mix recommended in `docs/design/directions.md`.

## Context

The board today is a plain chat layout. Its message column is narrow and centred, most of a wide
screen is empty, the thread header's actions wrap into three rows on a phone, and nothing shows
the team at a glance or agents at work. `docs/design/` sets the target:

- **Threads** use direction A ("Bridge"). A rail on the start side holds Needs you, then the
  Lead, then the agents. The thread is in the middle as a start-aligned record of replies at a
  readable measure. A context pane on the end side holds the live session or a file viewer.
- **The project view** uses direction B ("Deck"): a grid of agent tiles under an amber Needs you
  band.
- **Home**, and the phone's first tab, use direction C ("Queue"): what needs you across every
  project, then what is running, then what is quiet.

Screens referenced below are in `docs/design/screens/`. Their project ("harbour") is invented.

Already delivered (001, 002) and only re-laid-out here: state lanes with source and age;
answering a permission from the board (Allow once / Deny); Interrupt; Open in Claude app; the live
terminal behind `[terminal] enabled`; turn-origin labels ("Reply to the lead"); Home with
cross-project Needs you; history, search, spaces, settings.

**Depends on 004-follow-agent-work** for the *data* behind five parts of this design:

- the live tool progress line ("Running Bash · 7 tools · 3 min");
- the "From the lead" request in a member's thread;
- file chips and the file viewer's content;
- Markdown rendering;
- several Lead conversations.

This spec provides the layout slots and components they render into. Each slot shows nothing, and
takes no space, until 004 supplies its data. 005 can ship before 004.

**003-board-project-setup** is linked from the project view's "Project settings" and its empty
state (a project with no members). 003 also owns starting several members at once, from the
deck's Select mode.

**Additions approved 2026-10-20.** The maintainer approved ideas taken from a similar desktop tool,
drawn as placeholders in `docs/design/screens/sample-*.png`:

- session tabs;
- a per-session toolbar and status bar;
- an app footer and icon navigation;
- agent identity colours and effort;
- keyboard jumps;
- a Rate-limited state.

This spec owns their **layout and display**. The actions and data behind them belong to new
specs written ahead:

- **006-session-actions**: saved prompts, attach image, Retry, Compact, Restart, Lock. All are
  sent only when the owner presses them.
- **007-workbench**: the toolbar's panes: PRs & CI, Memory, Files, Partner shell, Browser, notes
  on files, Ask Rubban.
- **008-usage-status**: the status bar's numbers (context, tokens, estimated cost, lines changed,
  plan usage windows) and how a rate limit is detected. Research first.

Every slot whose feature is not built, or not turned on, is **absent**: not disabled, not a
dummy value.

## Constitution and decisions affected

| Principle | Effect |
|-----------|--------|
| V Truthful State | Two new display states, Stopped and Stale, each from a recorded observation (FR-010, FR-011). Nothing is inferred from silence |
| IV The User's Permissions Stand | The permission card moves into the rail, deck band and queue. Answering still needs a deliberate click or tap. No keyboard shortcut answers (FR-023) |
| VI Real Sessions Only | The real session control is on every thread header, tile and live pane (FR-020). Threads keep the "record of replies" label |
| XI Multilingual and RTL | Every new string goes in every locale. Mirrored layouts, with LTR islands for names, paths, commands and models |
| XII A Board for Every Screen | New breakpoints from 360 to 2000+ (FR-001 to FR-005). Tokens stay centralised |

No amendment is expected. Confirm at clarify.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - See what needs me, across projects, first (Priority: P1)

The owner opens the board on a phone away from the desk and sees, before anything else, every
item waiting on them in every project. A permission question can be answered from there.

**Why this priority**: "what needs me?" is the most frequent visit and the one where a delay
costs work.

**Independent Test**: Run two projects with one permission waiting in each. Open Home at 390
wide. Both items show first, each with its project, and either can be answered without leaving
Home.

**Acceptance Scenarios**:

1. **Given** permissions waiting in two projects and one unread reply, **When** the owner opens
   Home, **Then** a "Needs you" section lists all three first, oldest permission first. Each shows
   its project, agent, kind and age. Below come "Running now" and "Quiet"
   (`c-queue-1440.png`, `c-queue-phone.png`).
2. **Given** a permission item is selected, **When** it opens, **Then** the full permission card
   shows the exact command and folder, the request that led to it (when 004 provides it), and the
   live session beside it on desktop (`c-queue-1440.png`).
3. **Given** the queue has focus, **When** the owner presses J or K, **Then** the selection moves.
   No key answers a permission.
4. **Given** a phone, **When** a permission item is open, **Then** Allow once and Deny sit in the
   thumb zone, each at least 44px tall, with "1 of 3" and previous/next above
   (`c-queue-phone.png`, second screen).

---

### User Story 2 - The team at a glance in a project (Priority: P1)

Opening a project shows every agent as a tile: its state, what it is doing or last said, its
model, the source and age of its state, and a way into its thread and its real session.

**Why this priority**: today nothing shows the many-agents-plus-lead model. The design calls
this the main gap.

**Independent Test**: A project with six members in different states shows six tiles, each with
the correct glyph, word, source and age, under a Needs you band.

**Acceptance Scenarios**:

1. **Given** a project, **When** it opens on desktop, **Then** the Lead room fills the start
   column and agent tiles fill the rest, under an amber Needs you band that holds the compact
   permission card and unread replies (`b-deck-1440.png`).
2. **Given** a working agent, **Then** its tile shows Working, the turn's origin, and the 004
   progress line once 004 supplies it.
3. **Given** a phone, **When** the Team tab is open, **Then** tiles form two columns, with the
   Needs you band above (`b-deck-phone.png`).
4. **Given** more than nine agents, **Then** state filters (All · Working · Needs you) appear and
   the deck scrolls.

---

### User Story 3 - A thread that uses the screen (Priority: P1)

A member's or the Lead's thread shows the record of replies at a readable measure. The space
left over holds the rail and a context pane, not empty margins.

**Why this priority**: today's narrow centred column wastes most of a desktop screen.

**Independent Test**: At 1440 wide, a member's thread shows rail, thread and live-session pane
side by side, and the header's actions fit on one row.

**Acceptance Scenarios**:

1. **Given** 1440 wide, **When** a member's thread is open, **Then** the rail (Needs you → Lead
   → agents), the thread, and the live session pane (terminal plus this turn's facts) show side
   by side (`a-bridge-2000.png`; a 1440 render is still to do, see the design README).
2. **Given** 2000 wide, **When** a file is open from a reply (004), **Then** the file viewer takes
   the end pane and the thread keeps its measure (`a-bridge-2000.png`).
3. **Given** any width, **Then** the thread header's actions stay on one row. Below 1280, History
   and New conversation become icon buttons with accessible names. On a phone only the session
   control and ⋯ remain (`a-bridge-phone.png`).
4. **Given** the Lead's thread, **Then** the message box shows "To: Lead" and @mention chips,
   and a team strip shows each agent's state above the record on a phone.
5. **Given** a message, **Then** it is start-aligned with an author line, a label saying whom it
   answers, and a measure of at most 70 characters.

---

### User Story 4 - Truthful state, everywhere (Priority: P1)

Every agent shows one observed state as a glyph plus a word, with its source and age, in rows,
tiles, the team strip and thread headers.

**Independent Test**: Force each state on a test member and check that each surface shows the
right glyph, word, source and age, in English and Arabic, light and dark.

**Acceptance Scenarios**:

1. **Given** a member stopped by `rub down` or the board's Stop, **Then** it shows **Stopped**,
   source "rub command" or "board action", and the stop's age. It is not shown as Offline.
2. **Given** a member whose session ended without Rubban stopping it, **Then** it shows
   **Offline**, source "process check".
3. **Given** a working member with no event for longer than the stale limit, or no signal since
   launch, **Then** it shows **Stale** with the age of the last signal. It never shows Working
   or Idle.
4. **Given** colour is removed (greyscale), **Then** every state is still identifiable by glyph
   and word.

---

### User Story 5 - The real session is one action away (Priority: P2)

Every thread header, agent tile, queue item and live pane carries the same two-part control:
Terminal and Open in Claude app.

**Independent Test**: From each surface, one click or tap opens the terminal (drawer on desktop,
full sheet on phone) or the Claude app link.

**Acceptance Scenarios**:

1. **Given** the terminal is turned off, **Then** the Terminal part says why and how to turn it
   on (existing `terminal.off` text). The Claude app part still works.
2. **Given** a session without a Remote Control address, **Then** the Claude app part is
   disabled with its reason.

---

### User Story 6 - Arabic, right to left (Priority: P2)

Every screen above works in Arabic, mirrored. Names, paths, commands and models stay LTR islands.

**Independent Test**: The phone screens in `*-phone-ar.png` are reproducible from the running
board with an Arabic locale.

**Acceptance Scenarios**:

1. **Given** Arabic, **Then** the rail is on the right, Back and Send mirror, terminal glyphs
   do not, and command blocks stay left-to-right (`a-bridge-phone-ar.png`).

### User Story 7 - A workbench around each session (Priority: P2)

Open threads sit as tabs. Each session has a toolbar of its tools and a status bar of its
facts, so the owner can manage several agents the way a desktop IDE manages several files.

**Independent Test**: open three threads at 1440 wide. Three tabs show. Each thread has a
toolbar and a status bar. Every status value shows its source, or "—" with the reason it is
unknown.

**Acceptance Scenarios**:

1. **Given** the owner opens threads, **Then** each opens as a tab across the main pane with the
   agent's identity colour, state glyph and name. Closing a tab stops nothing.
2. **Given** a thread, **Then** a toolbar under the message box offers that session's tools in a
   fixed order: Attach, Terminal, Record, Files, PRs & CI, Memory, Partner, Browser, Lock. Only
   the tools that are built and turned on appear. On a phone they move into ⋯.
3. **Given** a thread, **Then** a status bar shows:
   - model and effort;
   - the slots 008 provides: context, tokens, estimated cost, lines changed, plan usage;
   - this conversation's age;
   - Compact and Restart (006).

   A value Rubban cannot observe shows "—" and says why when touched.
4. **Given** a member is rate-limited, **Then** every surface shows **Rate-limited · resets
   HH:MM** with its source, and the thread offers Retry (006) (`sample-thread-1440.png`,
   `sample-phone.png`).
5. **Given** the owner presses Ctrl/⌘+1 to 9, **Then** the matching agent's thread opens, in deck
   order. Ctrl/⌘+0 opens the Lead.

### Edge Cases

- **No members**: the deck shows an empty state linking to project setup (003).
- **A permission arrives while the owner is typing**: the message box turns off and keeps the
  draft, saying why (existing `composer.result.not_submitted_dialog` path).
- **The Lead is not running**: the Lead column shows Offline or Stopped with how to start it. The
  deck still works.
- **Only one project**: Home's queue still shows, without project labels on items.
- **Widths between 768 and 1279 (tablets, unfolded foldables)**: two panes, rail plus thread. The
  context pane opens as a drawer.
- **A very long command** in a permission card wraps and is never cut off.
- **Interrupt while waiting**: Interrupt is disabled and says why (Escape would answer the
  question).
- **The board itself is offline**: every surface says so. Nothing shows cached state as live
  (XII).

## Requirements *(mandatory)*

### Functional Requirements

**Layout and breakpoints**

- **FR-001**: Below 768px the board MUST use the phone layout:
  - bottom tabs: Needs you · Team · Lead · Search;
  - one screen at a time;
  - sheets for the terminal and files;
  - every control at least 44px.

  (`*-phone.png`)
- **FR-002**: From 768 to 1279px the board MUST show two panes (rail plus main), with the context
  pane as a drawer.
- **FR-003**: From 1280px the thread view MUST show three panes: rail, thread and context
  (`a-bridge-2000.png`).
- **FR-004**: From 1800px the board MUST give extra width to panes (a wider rail, the file viewer
  at 700px or more, more deck columns), never to message text (`a-bridge-2000.png`,
  `b-deck-2000.png`, `c-queue-2000.png`).
- **FR-005**: Message bodies MUST be start-aligned with a measure of at most 70 characters,
  labelled with author and whom they answer.

**Screens**

- **FR-006**: Home MUST lead with a cross-project queue: Needs you (permissions oldest first,
  then unread replies), then Running now, then Quiet. The project list follows. On a phone it is
  the first tab.
- **FR-007**: The project view MUST be the deck: the Lead room (start column on desktop, Lead
  tab on phone), an amber Needs you band, and one tile per member. A tile shows:
  - glyph, name, age, role, model and state word;
  - its live line (from 004) or last reply summary;
  - its state's source;
  - Open thread and the session control.
- **FR-008**: The thread view MUST have a rail (filters, Needs you with compact permission cards,
  the Lead row, agent rows, links to All conversations, Search and Project settings) and a context
  pane showing the live session (terminal, this turn's origin, start time, session name, path) or
  a file viewer (004).
- **FR-009**: The thread header MUST keep its actions on one row at every width, as in User Story
  3 scenario 3.

**State**

- **FR-010**: **Stopped** MUST be shown only when Rubban recorded the stop itself (`rub down`, the
  board's Stop, or the conversation's stop), with that action as its source. It replaces Offline
  for that member until the member starts again.
- **FR-011**: **Stale** MUST be the display of today's Unknown lane with reason `stale` or
  `no_signal`, labelled with the age of the last signal. Unknown keeps its own word for other
  reasons (`conflict`). Starting keeps "Starting".
- **FR-012**: Each state MUST have a distinct glyph. Stopped is a circle with a bar and Stale a
  dashed clock (`docs/design/README.md`, State glyphs). Each glyph appears with its word and
  `lane-*` colour, never alone.

**Workbench (added 2026-10-20)**

- **FR-013**: Each member MUST have an identity colour from a fixed set of identity tokens. By
  default it is assigned in member order; the owner can change it in project settings (003). It
  is a 10px mark and a tile's top edge beside the name. It MUST NEVER carry state, and it MUST
  NEVER be the only way to tell agents apart.
- **FR-014**: A member's effort MUST be shown beside its model only when a documented source
  reports it (its launch settings or a hook). Otherwise it is absent.
- **FR-015**: **Rate-limited** MUST be shown only from an observed signal (detection is defined
  in 008), with its source and, when reported, the reset time. It overrides Idle, never Waiting on
  me.
- **FR-016**: Ctrl/⌘+0 MUST open the Lead and Ctrl/⌘+1 to 9 the agents in deck order. Ctrl+Tab
  and Ctrl+Shift+Tab move between open tabs. None of these answers anything or sends anything.
- **FR-017**: From 1280px open threads MUST show as tabs (identity colour, state glyph, name, close).
  Closing a tab stops nothing. Below 1280px there are no tabs; Back returns to the previous screen.
- **FR-018**: Each thread MUST have a toolbar with the fixed tool order of User Story 7. Tools not
  built or turned off are absent.
- **FR-019**: Each thread MUST have a status bar. Every value shows its source and age, or "—"
  with the reason. No value is estimated without being labelled an estimate (008).
**Permissions and the real session**

- **FR-020**: One session control (Terminal · Open in Claude app) MUST appear on every thread
  header, tile, queue item and live pane. It is icon-only with accessible names on a phone.
- **FR-021**: The permission card MUST show the tool, the full command in a dark LTR block, and
  the folder, with Allow once (primary), Deny, and Answer in terminal. It comes in full (thread,
  queue item), compact (rail, band) and touch (phone) forms.
- **FR-022**: While a permission waits, the message box and Interrupt MUST be disabled, each
  with a sentence saying why.
- **FR-023**: No keyboard shortcut, swipe or other gesture MUST answer a permission. Queue
  navigation keys (J, K, Enter, T) only move, open, or open the terminal.

**App chrome (added 2026-10-20)**

- **FR-024**: The app footer MUST show Rubban's version, Claude Code's version and whether it
  meets the recorded minimum (existing version check), and whether the board is connected.
- **FR-025**: Desktop MUST have an icon navigation and the phone a More tab. They reach: Home,
  Activity (existing timeline), Usage (008), Projects and spaces, Help and Ask Rubban (007),
  Settings, Users (owner only). Each icon has a visible label on hover or focus and an accessible
  name.

**Tokens, language, accessibility**

- **FR-030**: Colours, spacing, radii and type MUST come from the board's tokens. The three new
  terminal tokens (`terminal-dim`, `terminal-warn`, `terminal-track`) are added to `tokens.css`
  in both themes.
- **FR-031**: Every new string MUST exist in every locale in the same change, including Stopped,
  Stale, Running now, Quiet, Team and the queue's position text.
- **FR-032**: Every screen MUST meet WCAG 2.1 AA in light and dark, in every locale: keyboard
  operable, a visible 3px focus ring, and state never shown by colour alone.

### Key Entities

- **Queue item**: something waiting on the owner (a permission question or an unread reply),
  with its project, member, kind, age and source. Derived from existing Needs you data.
- **Display state**: one of Working, Waiting on me, Ready to review, Idle, Stopped, Offline,
  Stale, Unknown or Starting, with source and age. Derived from the existing lane and reason
  plus Rubban's stop record.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: From a phone, the owner can answer a waiting permission in any project in at most
  two taps from opening the board.
- **SC-002**: At 1440 and 2000 wide, no screen leaves more than a third of its width empty
  around the thread.
- **SC-003**: At 360, 390, 768, 1280, 1440 and 2000 wide, no header wraps and nothing scrolls
  horizontally, in English and Arabic.
- **SC-004**: Each state is identifiable in a greyscale screenshot, on every surface.
- **SC-005**: The screens in `docs/design/screens/` (names as in its README, after the rename to-do) can be reproduced from the running board
  with the example workspace, apart from the 004 data slots.
- **SC-006**: Every screen passes an automated accessibility check with zero AA violations in
  light and dark, English and Arabic.
- **SC-007**: With every 006–008 feature off, no toolbar or status slot shows a placeholder or a
  dummy value.

## Assumptions

- The chosen layout is the mix in `docs/design/directions.md` (Recommendation). Directions A, B
  and C as drawn are reference, not three things to build.
- Breakpoints are 768, 1280 and 1800px. These are reasonable defaults that clarify may adjust.
- Stopped needs Rubban to keep a record of its own stop actions per member. If that record does
  not exist yet, this feature adds it. Making that record is observation, not inference.
- The Arabic words proposed in the design ("بلا إشارة" for Offline, "إشارة قديمة" for Stale) are
  drafts for the i18n specialist to confirm.
- The reference renderer in `docs/design/reference/` is never imported by the board.
- The tab strip, the toolbar, the status bar, the footer and the icon navigation are drawn in
  `workbench-1440.png` and `workbench-phone*.png`. At 1440 wide with a context pane open, the
  toolbar is icon-only except the open tool; labels show from 1600px.

## Out of Scope

- Everything 004 owns: progress data, handoff text, file detection and serving, Markdown, several
  Lead conversations.
- The data and actions behind workbench slots (006, 007, 008).
- A multi-account usage strip and account switching: Rubban never touches Claude credentials
  (Principle I).
- A transcript or "Logs" viewer: the Record tool shows Rubban's own record of replies (Principle VI).
- Project creation and the folder picker (003).
- New state lanes in `rub status`: CLI output keeps its current lanes unless clarify decides
  otherwise.
- Push notifications and installable-app changes.
