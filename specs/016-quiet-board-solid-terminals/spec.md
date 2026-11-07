# Feature Specification: Quiet board and solid terminals

**Feature Branch**: `016-quiet-board-solid-terminals`
**Created**: 2026-11-04
**Status**: Clarified; approach and layout chosen by the maintainer on 2026-11-04
**Input**: The maintainer tried Herdr and loves its solid terminals and clean interface. Rubban's
terminals do not feel as good, and the board shows too much, too permanently. Information should appear
when it is needed. Herdr is reference only. Rubban keeps what Herdr lacks: one lead managing several agents
as one conversation, a signed-in web board reachable from a phone, and several users.

Measurements behind this spec: [research.md](research.md).

## Clarifications

### Session 2026-11-04

- Q: Which terminal approach? → A: Option C: the board's own terminal library over tmux control mode; ttyd stops being a dependency. Option B stays the fallback if C's open proofs fail.
- Q: Is the proposed layout accepted? → A: Yes, as in the audit and the mockups.
- Q: Who sets a session's size with several viewers? → A: The viewer that most recently typed (FR-010).
- Q: How is the private-data failure on the repository's own changelog links resolved? → A: The repository's own public URL is allow-listed in the check; nothing else about the check changes.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Type to an agent without surprises (Priority: P1)

Someone working in a session's terminal types as they would in a native terminal: multi-line input, every key
reaching the program unchanged, and text they select landing on their clipboard.

**Why this priority**: Today Shift+Enter sends a half-written message to the agent (research F1). That loses
work and is the most serious defect found.

**Independent Test**: With a real Claude Code session, type a line, press Shift+Enter, type a second line, and
check the input holds both lines and nothing was sent.

**Acceptance Scenarios**:

1. **Given** a session's terminal is focused, **When** the user presses Shift+Enter, **Then** the session receives a new line and sends nothing.
2. **Given** the key list in FR-002, **When** each is pressed, **Then** the program receives the same bytes as in a direct terminal.
3. **Given** a program that does not capture the mouse, **When** the user drags over text, **Then** that text can be pasted elsewhere on the same device.
4. **Given** a program that captures the mouse, **When** the user selects with the documented modifier or the phone's select action, **Then** the terminal's own selection is copied.

---

### User Story 2 - A terminal that survives real life (Priority: P1)

Someone on a phone or laptop loses the connection, changes window size or rotates the phone. The terminal comes back by itself, showing what the session shows, in their language.

**Why this priority**: Today a drop asks a phone to press Enter, in English, and a layout change reloads the terminal.

**Independent Test**: Drop the terminal's connection under a running session, restore it, and compare the screen to the session's own.

**Acceptance Scenarios**:

1. **Given** an open terminal, **When** the connection drops, **Then** the board says so in the user's language and reconnects without being asked, and anything typed while disconnected is not sent later.
2. **Given** it has reconnected, **When** the user compares, **Then** the screen matches the session's and paste and mouse behave as before the drop.
3. **Given** a window crosses a layout width, **When** the layout changes, **Then** the terminal keeps its connection and history.
4. **Given** a sign-in ended, **When** the socket closes, **Then** the board shows sign-in and never reconnects by itself.
5. **Given** a slow phone on a busy session, **When** output outruns it, **Then** the service's memory stays bounded and the viewer resynchronises visibly, while other viewers and the agent carry on.

---

### User Story 3 - The session takes the screen (Priority: P1)

Someone opens the board on a desktop and sees a quiet sidebar with spaces and agents, and one session taking most of the screen: its conversation or its terminal, one switch apart.

**Why this priority**: The board's second half of the request. Today the session gets less than half of the width on a 1440 px screen.

**Independent Test**: At 1440×900 open an agent's terminal, and measure its columns and the share of the screen it covers.

**Acceptance Scenarios**:

1. **Given** a wide screen, **When** an agent is open, **Then** the sidebar is the only permanent column, and one thin head sits above the session.
2. **Given** a session, **When** the user switches between conversation and terminal, **Then** the switch is one action and the terminal does not reconnect.
3. **Given** the sidebar, **When** the user wants more room, **Then** it collapses and the choice is remembered on this device.
4. **Given** a phone, **When** an agent is open, **Then** the session has the whole screen except one thin head and, for the terminal, the key bar.

---

### User Story 4 - What needs me still finds me (Priority: P1)

Someone with several agents sees at a glance who needs them, and can answer, without keeping a panel open for it.

**Why this priority**: Quiet must not mean missed. This is what a lead-and-agents board exists for.

**Independent Test**: Put agents in Waiting, Stale and Rate-limited, and check each is visible with no action on desktop and phone.

**Acceptance Scenarios**:

1. **Given** something needs the user, **When** they are on any page, **Then** a count and the items are visible with no action on a wide screen, and the count is visible on a phone.
2. **Given** a pending permission request with answering turned on, **When** the user opens that agent, **Then** the request, its exact command and Allow once / Deny sit above the session, with every Principle IV check unchanged.
3. **Given** nothing needs the user, **When** the sidebar shows, **Then** the group is absent.

---

### User Story 5 - Truthful at a glance, detail on demand (Priority: P2)

Someone sees every agent's state in a word and an age, and can get its source in one action.

**Why this priority**: Showing less must not make the board untruthful (Principle V).

**Independent Test**: For each state on each surface, read the word and age at rest, activate the disclosure by touch and by keyboard, and read the source.

**Acceptance Scenarios**:

1. **Given** a sidebar row, **When** it is at rest, **Then** it shows shape, word and age.
2. **Given** a row, **When** its state is activated by touch, keyboard or hover, **Then** source and age appear; age advances with no new event.
3. **Given** a state is stale, unknown or missing, or the board's feed is lost, **When** the user looks, **Then** that is visible with no action.
4. **Given** an open session, **When** its head shows, **Then** word, source and age are on screen together.

---

### User Story 6 - The lead and its conversation stay central (Priority: P2)

Someone talks to one lead that manages several agents as one conversation; the new layout makes that the natural place to be.

**Why this priority**: The thing Herdr lacks must stay first-class, not become one row among many.

**Independent Test**: Open a project; the lead is first and its conversation's agents are visible as a group.

**Acceptance Scenarios**:

1. **Given** a project, **When** the sidebar shows, **Then** the lead is first, and agents in the open conversation are grouped under it.
2. **Given** a lead conversation, **When** a member joins, **Then** it appears in that group with its state.
3. **Given** another signed-in user, **When** they use the same project, **Then** their own language, theme and read state hold, and messages stay attributed.

---

### User Story 7 - Everything else, one action away (Priority: P3)

Someone looking for usage, versions, files, plans, settings or the console finds them from one menu or the command palette.

**Independent Test**: Every destination reachable today is reachable from the new layout, within two actions, by touch and keyboard.

**Acceptance Scenarios**:

1. **Given** the audit below, **When** an item is marked "on demand", **Then** it is reachable within two actions, on a phone too.
2. **Given** a value crosses its threshold (usage high, context high, version below minimum), **When** the user is anywhere, **Then** it surfaces with no action.

### Edge Cases

- Several viewers at different sizes: the session has one size. See FR-010.
- Typing at once from two viewers: one input stream, as tmux gives today.
- A terminal opened on a session whose process ended: says so, with the record one action away.
- A browser without the fast renderer: falls back and stays correct.
- A session in the alternate screen on reconnect: the visible screen is restored; earlier browser scrollback may not be, and that is shown as a fresh start rather than hidden.
- Arabic in a terminal: the terminal stays LTR and unshaped; the composer is the named path for RTL input, one action away (Principle XI).
- A locked conversation, or a mode beyond the default: stays visible at rest (Principle IV).
- Very long agent, project and conversation names: never clip the state word or the age.
- macOS app window: the same board, with the title bar's own controls respected.

## Requirements *(mandatory)*

### Functional Requirements

**Terminal**

- **FR-001**: The terminal MUST deliver Shift+Enter and Ctrl+Enter so that a program can tell them from Enter.
- **FR-002**: Enter, Tab, Shift+Tab, Esc, Backspace, Alt+Backspace, Ctrl letters, Alt letters, arrows and their modified forms, Page keys, Home, End and function keys MUST reach the program unchanged by the path.
- **FR-003**: Wheel and swipe MUST scroll history directly, from the first notch, with no marker drawn into the terminal, when the program has not asked for the mouse; when it has, they MUST reach the program.
- **FR-004**: The first key after scrolling MUST reach the program as pressed, and return the view to the bottom.
- **FR-005**: Selected text MUST reach the device's clipboard, including with a mouse-capturing program through a documented way, and on a phone through a select action.
- **FR-006**: A program's own request to set the clipboard MUST reach the device's clipboard only while the terminal has focus, or be refused, and never read back.
- **FR-007**: A lost connection MUST show a state from the catalogue, reconnect by itself with back-off, restore screen and input modes, and MUST NOT replay anything typed while disconnected.
- **FR-008**: A layout change, a rotation and a switch between conversation and terminal MUST NOT drop the connection while the terminal stays open.
- **FR-009**: Terminal output MUST be bounded per viewer in the service. A viewer too slow to keep up MUST be resynchronised and told, without affecting the session or others.
- **FR-010**: When several viewers show one session at different sizes, the viewer that most recently typed MUST set the session's size. Other viewers MUST keep showing the session correctly at that size, scaled or letterboxed, and MUST say so.
- **FR-011**: Nothing Rubban draws (a status line, a position marker) may appear inside the terminal.
- **FR-012**: The terminal MUST draw box-drawing, emoji and common symbol-font glyphs in status lines correctly with a shipped font.
- **FR-013**: The terminal's size, place and opacity choices from 010 and 014 MUST keep working, with Docked now meaning the session's main area.
- **FR-014**: The phone key bar MUST keep every key from D-36 with no overlap, by touch, in both directions.
- **FR-015**: Keyboard users MUST keep a way out of the terminal (Ctrl+]).

**Security and session rules**

- **FR-016**: Every terminal route MUST keep sign-in, authorisation, Origin and access-gate checks, and MUST close when the sign-in ends (Principle VIII).
- **FR-017**: A browser MUST never be able to send a terminal command, target or flag: only bytes to the pane the service chose.
- **FR-018**: Rubban MUST NOT press any key on its own or answer a prompt by this path; terminal input is only what a signed-in user pressed (Principle IV). The R5 check MUST keep failing on every other send.
- **FR-019**: The rub console and partner shell MUST keep their own servers, owner rules and off switches.

**Truthful state**

- **FR-020**: A sidebar row MUST show state shape, state word and age at rest.
- **FR-021**: Its state MUST open source and age by touch, keyboard and hover, as a labelled control.
- **FR-022**: Stale, unknown, missing and disconnected MUST be visible with no action.
- **FR-023**: An open session's head on a wide screen, and the Overview's tiles, MUST show word, source and age on screen together. On a narrower head there is no room for the source: word and age stay, and the source is one press away (FR-021).
- **FR-024**: Check R9 MUST be extended to cover FR-020 to FR-022 by real interaction; its existing board half stays as it is. It MUST NOT be satisfied by hidden text.

**Layout**

- **FR-025**: On wide screens the only permanent column MUST be one sidebar, collapsible, with spaces and projects, then agents, then a small foot.
- **FR-026**: The top bar, icon rail, left-pane tabs, permanent footer and bottom tabs MUST go, per the audit.
- **FR-027**: A session MUST have one head line: name, state line, the conversation/terminal switch, a menu.
- **FR-028**: Open tabs MUST show only when two or more are open.
- **FR-029**: A needs-you group MUST sit first among the sidebar's groups when non-empty, across projects, under the Overview link.
- **FR-030**: The lead MUST be first among agents, and the open conversation's agents grouped under it.
- **FR-031**: Every destination that exists today MUST stay reachable within two actions (the audit's "on demand" items).
- **FR-032**: Board connection problems, usage over a threshold, context over a threshold and versions under the minimum MUST surface with no action.

**Constitution XI and XII**

- **FR-033**: Every new string MUST be in the catalogue in every locale, composed for its language. Layout MUST mirror in RTL, except the terminal.
- **FR-034**: Every surface MUST meet WCAG 2.1 AA and work by touch from phone width to desktop. All palettes, light and dark, Comic and appearance settings from 010 and 014 MUST keep working.
- **FR-035**: The board in the macOS app window MUST behave as in a browser.
- **FR-036**: From tablet width up, a person MAY show other agents beside the open one, up to four terminals, per project and per device. Each is its session's own terminal; closing a pane closes only the view. A keyboard MUST be able to reach every pane.
- **FR-037**: The sidebar MUST list the first six open conversations and always the one open now, each with its agents and their states, and a link to the rest. An agent running in a listed conversation is listed there only; every other agent stays under Agents, so none is left out. History MUST group an agent's thread under its conversation.

### The audit

Every always-visible element. **Keep**: visible at rest. **On demand**: reached by an action. **Remove**: gone, its function elsewhere.

| Element (today) | Where | Decision | Goes to, and why |
|-----------------|-------|----------|------------------|
| Top bar | All | Remove | Its parts move below; 56 px returned |
| Brand mark | Top bar | Keep, small | Sidebar head |
| Project switcher | Top bar | Remove | Sidebar's spaces and projects |
| Project count pill | Top bar | Remove | Per-project count in the sidebar |
| Search | Top bar | On demand | Sidebar head icon and the palette |
| "6 need you" pill | Top bar | Remove | Sidebar's group; a badge on the phone's menu |
| Account circle | Top bar | Keep, small | Sidebar foot (several users: who am I stays visible) |
| Icon rail | Wide | Remove | Home goes to the sidebar's top, and its brand name links there too; Search, Usage, Projects, Settings, Users go to the sidebar foot menu and palette |
| Left-pane tabs (Conversations, Agents) | Wide | Remove | One sidebar; Conversations behind a history control |
| "Back to agents" and Live session block | Left pane | Remove | Sidebar selection shows it |
| Needs-you stack with full cards | Left pane | Keep as rows | One line each in the sidebar; the full card over that session |
| Permission card, Allow once / Deny | Left pane | Keep, moved | Over the session, and Home; IV checks unchanged |
| Tab strip | Main | On demand | Only with two or more open |
| Thread head, two rows, 74 px | Main | Keep, one line | FR-027 |
| Terminal and open-in-window buttons | Head | Keep, merged | The switch; open in window in the menu |
| Info, history, new, stop, split buttons | Head | On demand | Menu and palette |
| Tool strip: context meter, model, record, plan, files, PRs, memory, partner, lock | Main | On demand | Menu. The meter surfaces at high use; lock and non-default mode stay at rest (IV) |
| Composer | Conversation | Keep | Named RTL path (XI); attachments and prompts inside it |
| Footer: Board connected | All | On demand | Loud when lost (XII); a quiet mark on the sidebar's Overview row otherwise |
| Footer: Rubban and Claude Code versions | All | On demand | Settings; surfaces if below minimum |
| Footer: usage meters | All | On demand | Sidebar foot popover and Usage; surfaces at high use and at a limit |
| Footer: rub console | All | On demand | Menu and palette |
| Terminal head: title, hint, size, place, close | Terminal | On demand | Menu; size by menu or keyboard |
| Bottom tabs | Phone | Remove | Menu button with a badge opens the sidebar |
| Phone top bar plus thread head plus status strip | Phone | Keep one | One head line |
| Phone key bar | Phone terminal | Keep | The keys a phone lacks (D-36) |
| Home: Projects grid and needs list | Home | Keep as Overview | The page behind "Overview", tiles for what needs you, what runs and plan usage; Needs you and Running now lists while they have something to show; then the projects with their open conversations beside the latest replies; Stop project in each project's menu; word, source and age stay |
| Home: queue pane and its Quiet list | Home | Remove | Idle and stopped sessions are in the sidebar and All conversations |
| Settings, Usage, Users, Spaces, Server, Readiness, Danger zone pages | Own routes | Keep | Bodies unchanged; reached from the foot menu |

### Key Entities

- **Terminal view**: one person's live viewing of a session's pane. Lives only in that browser's memory (Principle VI).
- **Sidebar preferences**: collapsed or not, per device.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Shift+Enter never submits, in 10 of 10 tries with a real Claude Code session.
- **SC-002**: Every key in FR-002 matches a direct terminal, by the input log.
- **SC-003**: At 1440×900 the terminal gets at least 140 columns (68 today) and covers at least 75% of the screen.
- **SC-004**: On a 390×844 phone, the open terminal covers at least 80% of the height with the keyboard down (today's thread leaves about 66%).
- **SC-005**: Fixed chrome around a session is at most one sidebar and one 44 px head on desktop; visible controls on a session page drop from about 50 to at most 25.
- **SC-006**: After a dropped connection the terminal is back within 3 seconds of the network returning, with no user action, and the screen matches the session's.
- **SC-007**: 0 reconnects across 6 resizes that cross every layout width (2 today).
- **SC-008**: Key-to-frame stays within 10% of today's 27 ms p50, on the same machine and method.
- **SC-009**: Every state on every surface passes the extended R9, in English and Arabic, at phone and desktop widths.
- **SC-010**: Every Project-profile check passes, and the comparison table in research.md carries before and after.

## Assumptions

- Claude Code's own full-screen mode keeps owning the wheel and drag when it asks for the mouse; Rubban does not override that.
- The Herdr comparison is limited to its core's answers until its window can be driven or the maintainer runs the short hand checklist.
- Real iPhone use is checked on the iOS Simulator's Safari; hardware is the maintainer's check.
- The macOS app's web view is the same WebKit engine family as Safari, so a Safari check gives early signal, and the final check is in the app itself.

## Dependencies

- A terminal library in the board, recorded in `docs/dependencies.md` with its licence.
- `docs/decisions.md`: D-04 and D-20 are amended by this feature.
- Constitution: **no amendment proposed**. R9 gets stricter; R5 gets one narrow, tested exemption.
