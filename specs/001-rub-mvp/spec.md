# Feature Specification: Rubban MVP — one workspace, many sessions, one board

**Feature Branch**: `001-rub-mvp`

**Created**: 2026-10-19

**Status**: Draft

**Input**: User description: "Rubban (CLI `rub`): a personal, local-first tool
that coordinates several Claude Code sessions, each owning one folder or repo,
from one lead conversation, with a board reachable from desk, laptop and phone.
MVP: `rub init` (create a workspace, detect and select members), `rub up`
(start member sessions, dev-server windows and the lead), `rub status`,
`rub attach <member>`, `rub down`. Board: one card per member session with live
state and a click-through to the real session. The lead can message members via
Claude Code's native messaging." (Full brief: maintainer's session prompt of
2026-10-19. Platform facts: `docs/research.md`. Prior decisions:
`docs/decisions.md`.)

## Context

Today the user runs one Claude Code session per repo in separate terminal tabs,
each beside its own environment and local dev server. When work spans repos,
the user copies prompts and replies between sessions by hand. Rubban removes
that copying:

- a lead conversation can talk to every repo's agent;
- each agent works in its own repo under that repo's own rules;
- a board shows every session and opens the real one with a click, from any
  of the user's devices.

Vocabulary used throughout:

- **Workspace:** a named root folder plus a list of members.
- **Member:** one folder, usually a git repo, that gets its own agent session.
- **Member session:** the real, unmodified Claude Code session running for one
  member.
- **Lead session:** the real Claude Code session the user talks to in order to
  coordinate members.
- **Auxiliary window:** a terminal window running a member's start command
  (e.g. activating an environment, running a dev server).
- **Board:** the web view of the workspace.

## Clarifications

### Session 2026-10-19 (during /speckit-specify)

- Q: Where does workspace config live? → A: In Rubban's per-user config
  folder (source of truth), with an optional opt-in export to the workspace
  root that the user keeps ignored. The repo ships a placeholder example to
  copy and fill in. Environment values, if any are needed, follow the same
  pattern: a committed example, and the real file ignored.
- Q: Default for instructions inherited from parent folders? → A: No default.
  Init scans every inherited source (CLAUDE.md, CLAUDE.local.md, AGENTS.md,
  imports, other relevant parent config) and the user ticks the ones to
  include.
- Q: How does a user type RTL text such as Arabic to a session? → A: Both a
  native composer on the board that delivers into the real session (never
  able to answer permission prompts) and the Remote Control link when known.

### Session 2026-10-19 (/speckit-clarify)

- Q: Will anyone besides the owner use the board in the MVP? → A: Yes, a few
  trusted people, each with their own login and full access (view and type).
  Authentication and authorisation are built with clear extension points for
  later roles, permission sets and SSO. Those are not implemented in the MVP.
- Q: How do people sign in to the board in the MVP? → A: Username and
  password per user. The sign-in method is pluggable so passkeys, SSO or
  other methods can be added later without reworking the board.
- Q: How do other devices reach the board? → A: That is not Rubban's job.
  Rubban listens on a configurable address (loopback by default). The
  operator's own reverse proxy and VPN handle HTTPS and routing. Rubban
  trusts forwarded headers only from configured proxy addresses.
- Q: Which lanes does a session card move through? → A: Working, Waiting on
  me, Ready to review (per user), Idle, Offline, Unknown, each derived only
  from observed signals.
- Q: Is the lead session always started? → A: Started by default. A
  workspace setting or a per-run option can skip it, and it can be started
  on its own later. The board and status show "no lead running" when it is
  absent.

### Session 2026-10-19 (during delivery, maintainer review of the demo board)

- Q: How does the user talk to several members at once, the way a group chat
  works? → A: The lead is the room. The board shows a Room panel for the lead
  session above the member lanes: its state, a way to open its real
  conversation (web terminal or Claude app), and a message box with member
  mentions (`@name`, or everyone as `@all`). The text reaches the lead exactly
  as typed. The lead passes it to the mentioned members through native
  messaging and reports back in its own conversation (FR-083 to FR-085,
  decision D-18).
- Q: (after trying the demo room) A box that only sends is not useful; how do
  replies show? → A: As a chat thread in the room: the user's room messages and
  the lead's final reply per turn, taken from Claude Code's Stop hook, kept in
  Rubban's state with a retention limit and a clear action. Constitution
  v1.1.0 adds this as the room exception to Principle VI (FR-086, FR-087,
  decision D-19).

## User Scenarios & Testing *(mandatory)*

### User Story 1 — Define a workspace (Priority: P1)

The user points Rubban at a root folder. Rubban finds the folders under it
that look like agent homes:

- folders with version control;
- folders with agent instruction files (CLAUDE.md, AGENTS.md);
- folders with agent configuration folders;
- folders with spec-kit setup.

The user picks which become members. For each member the user can set:

- a short name;
- a role description;
- an optional model;
- optional start commands for auxiliary windows;
- whether instructions inherited from parent folders apply.

Members outside the root can be added by path. Members can be added, edited or
removed later.

**Why this priority**: Nothing else works without a workspace definition, and
this is where isolation choices are made explicit (Constitution III).

**Independent Test**: Run init against a root containing nested repos, loose
files, a root that is itself a repo, and a plain folder elsewhere on disk.
Verify that:

- the candidate list is correct;
- the saved definition matches the user's choices;
- no file inside any member or the root changed (Constitution II).

**Acceptance Scenarios**:

1. **Given** a root folder containing three nested repos, a folder with only an
   instruction file, loose documents and an image folder, **When** the user runs
   init, **Then**:
   - the four agent-home candidates are offered, each with the reason it was
     detected;
   - loose documents and the image folder are not offered;
   - nothing is selected without the user's confirmation.
2. **Given** the root folder is itself a repo, **When** init runs, **Then** the
   root is offered as a possible member like any other candidate, and the user
   decides.
3. **Given** a member nested under a folder that has its own instruction file,
   **When** the user configures that member, **Then** Rubban lists every
   inherited instruction or configuration source as an unticked checklist and
   records exactly the ones the user ticks.
4. **Given** an existing workspace, **When** the user adds a member by an
   absolute path outside the root, edits a role, or removes a member, **Then**
   the change is saved and shows on the next status and start.
5. **Given** two candidates would get the same short name, **When** init
   proposes names, **Then** it makes them unique and lets the user rename them.

---

### User Story 2 — Start, inspect, attach to and stop the workspace (Priority: P1)

With one command the user starts:

- one real agent session per member, each working in that member's folder;
- each member's auxiliary windows;
- the lead session.

The user can list what is running with its observed state, open any session in
their own terminal, and stop everything cleanly.

**Why this priority**: This replaces the hand-run terminal tabs and is useful
on its own, even before the board exists.

**Independent Test**: Start a 3-member workspace and check that:

- each session's working folder is its member path;
- each session loaded only the instructions configured for it;
- the lead loaded no member's instructions;
- auxiliary windows are running;
- the user can attach from a terminal;
- after stopping, no session or window that Rubban started remains.

**Acceptance Scenarios**:

1. **Given** a defined workspace, **When** the user starts it, **Then** each
   member session starts in its member folder, under its member name, with
   Remote Control enabled. It runs under the member's own permission settings,
   with no permission bypass.
2. **Given** a member with start commands, **When** the workspace starts,
   **Then** each command runs in its own auxiliary window beside that member's
   session, and a failing command is reported without stopping other members.
3. **Given** a running workspace, **When** the user asks for status, **Then**
   each session is listed with:
   - its observed state;
   - where that state came from;
   - how old it is;
   - "unknown" wherever Rubban has no signal.
4. **Given** a running workspace, **When** the user attaches to a member by
   name, **Then** their terminal shows that member's real live session and they
   can type into it. Detaching leaves the session running.
5. **Given** the workspace is already running, **When** the user starts it
   again, **Then** nothing is duplicated. Missing pieces are started and
   running ones are left alone.
6. **Given** a running workspace, **When** the user stops it, **Then** every
   session and window Rubban started ends, and nothing Rubban did not start is
   touched.
7. **Given** any session Rubban started, **When** the user doesn't use Rubban
   at all, **Then** they can still reach it with standard terminal tools.

---

### User Story 3 — Lead coordinates members (Priority: P2)

The user talks to the lead session. The lead knows the roster: member names,
roles, and what each is for. It can send instructions to member sessions and
receive their replies through Claude Code's native cross-session messaging.
Each member acts in its own repo under its own rules and permissions.

**Why this priority**: This removes the manual copy-paste between sessions, the
core pain. It depends on User Story 2.

**Independent Test**: With two members running, ask the lead to have member A
describe an interface and member B check a consumer of it. Verify that both
members receive the instructions, act in their own folders, and that the lead
receives both replies, with no text copied by the user.

**Acceptance Scenarios**:

1. **Given** a running workspace, **When** the lead lists available sessions,
   **Then** every running member is reachable under its member name.
2. **Given** an idle member, **When** the lead sends it an instruction, **Then**
   the member starts work on it. Any permission prompt it hits still waits for
   the user and is never answered by the message.
3. **Given** the lead asks to be told when a member finishes, **When** that
   member goes idle, **Then** the lead is notified.
4. **Given** a member configured to refuse or hold inbound messages, **When**
   the lead tries to message it, **Then** the refusal or hold is visible to the
   user, and Rubban does not override the member's setting.
5. **Given** the user writes to the lead in Arabic, **When** the lead relays
   work to members, **Then** the text reaches each session exactly as written.
6. **Given** the lead is running and idle, **When** the user writes in the
   board's room with `@app` and `@site` mentioned, **Then** the lead receives
   `@app @site <text>` exactly once, passes the text to those two members, and
   its reply with their answers appears in the room's thread.

---

### User Story 4 — Live board with click-through to the real session (Priority: P2)

The user opens the board from the desk machine, a laptop or a phone. They see
one card per session: each member, plus the lead. Each card shows the
session's observed state, with its source and age, and places it in one of
these lanes:

- Working
- Waiting on me
- Ready to review (per user)
- Idle
- Offline
- Unknown

Opening a card reaches the real live session, where the user can read and
type.

**Why this priority**: Remote awareness and access are the second half of the
value. The board depends on User Story 2 but not on User Story 3.

**Independent Test**: With a running workspace, trigger these in members:

- a permission prompt;
- a finished turn;
- an API error;
- a crash.

Watch each card move to the right lane within the target time. Open a card from
a phone over the private network and type into the session. Disable the
member's signals and confirm its card shows "unknown", not a guess.

**Acceptance Scenarios**:

1. **Given** a member asks for permission, **When** the board is open, **Then**
   that card moves to "Waiting on me" and says why.
2. **Given** a member finishes a turn, **When** the board is open, **Then** the
   card moves to "Ready to review" for every user, showing when the turn
   ended. **When** one user opens that card, **Then** it moves to "Idle" for
   that user only.
3. **Given** a member's signals stop arriving (signals disabled by its own
   settings, the session crashed, or the board was down), **When** the board is
   open, **Then** the card shows unknown, stale or ended as observed, never its
   last good state as if it were current.
4. **Given** the user opens a card, **When** the session is running, **Then**
   they reach that real session and can type into it. If Claude's own remote
   access link for the session is known, it is offered too.
5. **Given** the user is not signed in to the board, **When** they request any
   board page, live feed or terminal, **Then** access is refused, on the
   private network too.
6. **Given** the board is stopped, **When** sessions are running, **Then** the
   sessions continue unaffected, and their turns are not noticeably delayed
   (see SC-007).

---

### User Story 5 — Multilingual, RTL-ready board (Priority: P3)

A user who reads Arabic switches the board to Arabic. The whole interface is
written in Arabic and laid out right-to-left. Paths, commands and member names
stay readable left-to-right inside it, and the user can write instructions to
a session in Arabic through a path that displays Arabic correctly.

**Why this priority**: Required by Constitution XI from day one. It depends on
User Story 4.

**Independent Test**: Switch the board to Arabic and check that:

- every visible string comes from the Arabic catalogue;
- the layout mirrors;
- left-to-right islands render correctly;
- an Arabic instruction typed through the supported path arrives in the session
  unchanged.

Add a third test locale folder and confirm it appears as a choice with no code
change.

**Acceptance Scenarios**:

1. **Given** the board in Arabic, **When** any screen is shown, **Then** there
   is no English UI text, the layout is right-to-left, and paths, commands and
   names display correctly left-to-right.
2. **Given** a new locale catalogue is added, **When** the board restarts,
   **Then** the locale is offered, and a missing key in any locale fails the
   automated parity check.
3. **Given** a user wants to write an instruction in Arabic, **When** they use
   the card's composer, **Then** the text displays correctly while typing and
   arrives in the session exactly as typed.
4. **Given** a session is waiting on a permission decision, **When** the user
   opens its composer, **Then** the composer is disabled and explains that the
   decision must be made in the session itself.

---

### User Story 6 — Chat-first board (Priority: P2)

After trying the first board, the maintainer asked for a chat-first board: talk
to the lead (the room, with mentions) and to each agent in its own chat,
see at a glance what needs them, and open a terminal only on request, as an
overlay that never replaces the board. Three fresh-eyes design reviews
(two in the browser, one of the code) shaped the layout.

**Why this priority**: The functions exist, but scattered panels, a terminal
that takes over the page and buried attention items make the board hard to
use, above all on the phone.

**Independent Test**: On a phone width, open the board, see "Needs you" at the
top, open the lead thread, mention two agents, read the lead's reply; open an
agent's thread, send it a message, read its reply; open its terminal as a
sheet, close it, and be back in the same thread with the draft kept.

**Acceptance Scenarios**:

1. **Given** sessions in several states, **When** the board opens, **Then** a
   "Needs you" list shows every session waiting on the user or whose last turn
   failed, above the lead and the agent list, each with its reason and age.
2. **Given** an agent thread, **When** the user sends a message, **Then** it
   shows once with its delivery result, and the agent's reply appears in the
   same thread when its turn ends.
3. **Given** a thread, **When** the user opens the terminal, **Then** it opens
   as a drawer (wide screens) or a full-screen sheet (phones) over the board,
   and closing it returns to the same thread with focus and draft kept.
4. **Given** a session changes state, **When** the board updates, **Then** its
   row stays in place and only its status badge changes.
5. **Given** a failed last turn, **When** it is shown, **Then** it reads as a
   failure (red treatment, the error class), never as a calm success.

### Edge Cases

- **Member path problems.** A member path no longer exists, was moved or
  renamed, or has unusual characters in it (spaces, Arabic). The member is
  reported and skipped on start, and the others start.
- **Root that is also a repo.** The workspace root is itself a repo and the
  user makes it a member. Its session must not pull in nested members'
  instructions beyond what Claude Code itself loads lazily, and the user is
  told about that lazy loading.
- **Signals disabled by a member.** A member's own settings turn off all
  signals Rubban relies on. Its card is permanently "unknown" for state, and
  says why.
- **Claude Code problems.** The installed Claude Code is older than the minimum
  needed for a feature, is missing, or the user is not signed in. Start
  refuses or degrades with a clear message, and never signs in on the user's
  behalf.
- **Name collisions.** A terminal session with a Rubban-style name already
  exists but wasn't started by Rubban. Rubban does not adopt or kill it, and
  reports the clash.
- **User closes things manually.** The user closes a session or auxiliary
  window by hand. Status and the board show it as ended, and the next start
  restores it.
- **Machine sleeps, restarts or logs out.** All sessions are gone. The board
  shows them as ended, not stale-working, and start brings them back.
- **Sessions Rubban didn't start.** Claude Code sessions the user started
  outside Rubban (e.g. in a plain terminal tab) are not shown as members and
  are never controlled.
- **Message to a busy member.** The lead messages a member that is waiting on
  a permission prompt. The message queues per Claude Code's rules, and the card
  still shows "Waiting on me".
- **Parent instruction suppresses AGENTS.md.** A parent instruction file would
  stop a member's own AGENTS.md from loading. Rubban warns at init.
- **Board unreachable during a turn.** Member turns must not stall waiting for
  it.
- **Untrusted forwarded headers.** A request carries forwarded headers but did
  not come from a trusted proxy. The headers are ignored, and the request is
  still subject to sign-in.
- **Two workspaces at once.** The user tries to start a second workspace while
  one is running. The MVP refuses with a clear message; running several is a
  later feature.

## Requirements *(mandatory)*

### Functional Requirements

**Workspace definition**

- **FR-001**: The system MUST let the user create a named workspace from a
  root folder.
- **FR-002**: The system MUST detect member candidates under the root and
  report why each was detected. Detection signals are a version-control folder,
  CLAUDE.md, AGENTS.md, a Claude configuration folder, and spec-kit setup.
- **FR-003**: The system MUST NOT select a candidate without the user's
  confirmation. The user MUST be able to add members by any absolute path,
  including outside the root.
- **FR-004**: Each member MUST record:
  - a unique short name;
  - its path;
  - a role description;
  - an optional model;
  - zero or more start commands;
  - its parent-instruction inheritance choice.
- **FR-005**: The user MUST be able to add, edit and remove members after
  creation, and list the workspace definition.
- **FR-006**: The workspace definition MUST be stored in Rubban's own
  per-user configuration folder, which is the source of truth. It is never
  stored in the Rubban source repository and never in a member or root
  without opt-in.
  - On explicit opt-in, the user MAY export a copy to the workspace root for
    sharing or versioning. Rubban then tells the user to keep it out of
    version control, and does not edit the root's ignore rules itself, since
    that would be a write into a repo.
  - The Rubban repository MUST ship a commented example configuration with
    placeholder values only. A user can copy and fill it in by hand instead
    of running init.
- **FR-006a**: If Rubban needs any environment values or secrets (e.g. the
  board's credentials), the repository MUST ship a placeholder example for
  them. The real file MUST live outside version control and be ignored by
  the repository. If no environment values are needed, no such file exists.
- **FR-007**: For each member, init MUST scan for every instruction or
  configuration source that a session in that member's folder would inherit
  from parent folders or user-level locations. That includes CLAUDE.md,
  CLAUDE.local.md, AGENTS.md, files they import, and any parent-level Claude
  configuration that Claude Code actually loads.
  - Init presents these as a checklist with no default selection. The user
    ticks the ones to include, and every unticked source is excluded at
    launch.
  - **Only source types whose exclusion has been verified may be offered as
    excludable.** Today that is parent CLAUDE.md and CLAUDE.local.md (see
    plan research). Any other inherited source is listed as "inherited,
    cannot be excluded by Rubban", with its effect. Rubban never claims an
    exclusion it can't enforce.
  - The choice is saved per member and shown by status (FR-014).
  - When a parent source would change behaviour beyond adding instructions,
    the scan says so. Example: a parent CLAUDE.md stops the member's own
    AGENTS.md from loading.

**Session lifecycle**

- **FR-010**: Start MUST launch one real, unmodified Claude Code session per
  member, working in that member's folder, addressable by the member's name,
  with Claude's own remote access enabled.
- **FR-011**: Start MUST launch each member's start commands in separate
  auxiliary windows beside its session, and report each command's failure
  individually.
- **FR-012**: By default, start MUST launch the lead session from a
  Rubban-owned folder, with the workspace roster (member names, roles, paths)
  made available to it. It MUST load no member's instruction files.
- **FR-012a**: A workspace setting and a per-run option MUST let the user skip
  the lead. The lead MUST also be startable and stoppable on its own while
  members run. When no lead is running, status and the board MUST say so
  rather than show an empty or stale lead card.
- **FR-013**: Start MUST be idempotent: running it again starts only missing
  pieces.
- **FR-014**: Status MUST list every Rubban-started session and auxiliary
  window with observed state, signal source and age. It MUST show "unknown"
  where there is no signal, and MUST be able to show what each session was
  configured to load.
- **FR-015**: Attach MUST open the named member's (or the lead's) real session
  in the user's terminal. Detaching MUST leave it running.
- **FR-016**: Stop MUST end every session and auxiliary window Rubban started
  for the workspace, and nothing else.
- **FR-017**: Every Rubban-started session MUST stay reachable with standard
  terminal tools without Rubban running.
- **FR-018**: Before starting, the system MUST check the installed Claude Code
  version against the recorded minimum for each feature it uses. It MUST
  refuse or degrade with a clear explanation.

**Isolation and safety guarantees**

- **FR-020**: The system MUST NOT write, create or delete any file inside a
  member folder or the workspace root unless the user has explicitly opted in
  to that specific write.
- **FR-021**: The system MUST NOT run any git write operation in any member.
- **FR-022**: Everything Rubban adds to a session (state reporting,
  instruction exclusions, roster) MUST be supplied at launch from
  Rubban-owned locations. It MUST NOT edit members' configuration or the
  user's global Claude Code configuration.
- **FR-023**: The system MUST NOT pass any permission-bypass option by default,
  and MUST NOT answer any permission prompt on the user's behalf.
- **FR-024**: The system MUST NOT read, store or forward Claude credentials or
  tokens, and MUST NOT call Claude through any route other than launching the
  user's signed-in Claude Code.
- **FR-025**: Rubban's state reporting MUST coexist with the user's existing
  Claude Code hooks and settings, without removing or overriding them.

**Lead and messaging**

- **FR-030**: The lead MUST be able to discover and message every running
  member session by member name, using Claude Code's native cross-session
  messaging. Rubban MUST NOT add its own agent-to-agent message channel in the
  MVP.
- **FR-031**: The system MUST NOT change any member's or the user's inbound
  message policy. Where Claude Code exposes that a member refuses or holds
  messages, this MUST be visible in status and on the board. Where it doesn't,
  the policy is shown as unknown.

**Board — state**

- **FR-040**: The board MUST show one card per running session: each member,
  plus the lead.
- **FR-041**: Each card MUST show the observed state, its source and its age.
  It MUST show "unknown", "stale" or "ended" whenever the system lacks a
  current signal.
- **FR-042**: Cards MUST be grouped into lanes derived only from observed
  signals:
  - **Working**: a turn is in progress.
  - **Waiting on me**: the session asked for a permission decision, asked a
    question, or requested user input.
  - **Ready to review**: the last turn finished and *the viewing user* has not
    opened the card since. Tracked per board user.
  - **Idle**: the last turn finished and the viewing user has seen it.
  - **Offline**: the session is not running (ended, crashed, stopped, or the
    host slept).
  - **Unknown**: no trustworthy current signal (signals disabled, missing or
    stale). The card says which of these applies.
  
  When the signals conflict or don't fit any lane, the card goes to
  **Unknown**. It is never placed in a guessed lane.
- **FR-043**: The board MUST update live, without a manual refresh.
- **FR-044**: The board's absence or failure MUST NOT stop, block or
  noticeably delay any session.

**Board — reaching the real session**

- **FR-050**: Opening a card MUST reach the real running session, with read and
  type access. In-board terminal access applies when the operator has enabled
  the web terminal (FR-068). With it off, the card offers the composer and the
  Remote Control link. It MUST NOT be a re-implementation of the conversation.
- **FR-051**: Where Claude's own remote access link for a session is known, the
  card MUST offer it. Where it is not known, the card MUST NOT invent one.
- **FR-052**: The board MUST offer at least one input path that displays
  right-to-left text correctly while typing and delivers it to the session
  unchanged. Both of these are provided:
  - **Board composer.** Each card has a native text box that delivers the
    user's text into the real session as typed input. The composer MUST NOT
    be able to answer a permission prompt. While the session is waiting on
    a permission decision, the composer is disabled and says why.
  - **Remote Control link.** Where Claude's own remote access link for the
    session is known, it is offered too (FR-051).
  
  Composer rules:
  - Composer deliveries to one session are serialised, so two users' text
    can never interleave.
  - Multi-line text is delivered as one unit and can never be submitted part
    way through.
  - If measurement shows a delivery could answer a permission prompt that
    appears mid-delivery, the composer MUST ship disabled until that is
    solved. The Remote Control link then remains the RTL input path, and the
    maintainer is told.

**Access and security**

- **FR-060**: Every board page, live feed and terminal MUST require
  authentication, including on private networks and in read-only views.
- **FR-061**: Rubban MUST NOT handle TLS, VPN or public routing itself. It
  serves plain HTTP and WebSocket on a configurable listen address and port.
  The default is loopback only. The listen setting MAY name several private
  addresses, or `private`: loopback plus every private-network address the
  machine has when the service starts. A public or every-interface address
  (`0.0.0.0`, `::`) is always refused (Constitution VIII).
  - Remote access is provided by the operator's own reverse proxy and private
    network in front of it, e.g. a web server on a VPN that terminates
    HTTPS.
  - Forwarded headers (original scheme, host, client address) MUST be honoured
    only when the request comes from a configured trusted proxy address, and
    ignored otherwise.
  - When the original scheme is HTTPS, session cookies MUST be marked secure.
  - Docs MUST state which headers are read and that WebSocket upgrades must be
    passed through. They MUST NOT describe any setup that exposes the board
    to the public internet.
- **FR-062**: Board credentials and all runtime data (workspace definitions,
  state, logs, captured links) MUST live outside the Rubban source
  repository, and outside every member folder and workspace root. Rubban
  MUST refuse a config or state location that resolves (after following
  symlinks) inside any of them.
- **FR-063**: The board MUST support several named users, each with their own
  credentials and their own language and theme preferences. In the MVP, every
  user has full access: they can view every card, open every session and use
  every composer. The workspace owner adds and removes users; there is no
  self-registration.
- **FR-064**: Every access decision MUST go through a single authorisation
  point that receives the user, the action and the target. In the MVP it
  answers "allow" for any signed-in user. Adding roles, per-workspace
  permissions or a different sign-in method (e.g. SSO) MUST NOT need changes
  outside the authentication and authorisation components.
- **FR-065**: Text sent through a composer MUST be attributed to the user who
  sent it, in Rubban's own records. Who typed what stays known once several
  people share the board.
- **FR-066**: In the MVP, users sign in with a username and password.
  - Passwords MUST be stored only as salted, slow, one-way hashes.
  - Repeated failed attempts MUST be throttled.
  - A signed-in device stays signed in for a configurable period. The user
    can sign out, and the owner can end any user's sessions.
  - Sign-in MUST sit behind a pluggable method interface so passkeys, SSO or
    other methods can be added beside or instead of passwords without
    changes outside the authentication components.
- **FR-067**: Live-update and terminal connections MUST check the request's
  origin against the board's own origin, or a configured allow-list, and
  refuse anything else. Every open live or terminal connection of a user MUST
  be closed when that user signs out, their sign-in expires or is revoked,
  or the user is removed.
- **FR-068**: Web terminal access MUST be off by default. It is enabled only by
  an explicit service setting. While it is off, cards offer no terminal, and
  the terminal route refuses all requests.

**Language**

- **FR-070**: Every board string MUST come from the shared catalogue. Active
  locales are whatever catalogues exist; English and Arabic ship first.
- **FR-071**: The board MUST lay out right-to-left for RTL locales and keep
  paths, commands, names and terminal content readable left-to-right.
- **FR-072**: An automated check MUST fail when any active locale lacks a key
  that another has.
- **FR-073**: Text users or agents write MUST reach sessions unaltered: no
  reshaping, reordering, transliteration or translation.
- **FR-074**: The `rub` CLI's own messages MUST live in the shared catalogue
  (a `cli` namespace, every locale), never as prose in code. The MVP displays
  them in English; selecting another CLI language is a later feature.

**Board presentation**

- **FR-080**: The board MUST be usable at phone width (folded and unfolded
  foldables), on a laptop and on a desktop, including by touch.
- **FR-081**: The board MUST follow the system light or dark preference, with
  a manual override.
- **FR-082**: The board MUST meet WCAG 2.1 AA, and MUST NOT convey session
  state by colour alone.
- **FR-083**: When the lead runs, the board MUST show a Room panel for it
  above the member lanes: the lead's lane, a way to open its real conversation
  (the web terminal when available, and its Remote Control link), and a message
  box. The lead is not repeated as a lane card.
- **FR-084**: The room's message box MUST offer one mention per member and an
  "everyone" mention, and send `@<member> … <text>` (or `@all <text>`) to the
  lead through the composer path with all of FR-065's guards. The text is sent
  exactly as typed. When the composer is turned off, the room MUST say how to
  reach the lead instead (Claude app, or `rub attach lead`).
- **FR-085**: The lead's instructions MUST define mentions: `@<member>` passes
  the message to that member, `@all` to every member, and no mention means it is
  for the lead. The lead relays the text exactly as written, asks to be told
  when each member is idle, and reports each reply attributed by name, saying
  plainly when a member is not running, waits on permission, or does not reply.
- **FR-086**: The room MUST show a thread of the user's delivered room messages
  (author, time, mentions, text exactly as typed) and the lead's final reply
  per turn, taken only from the Stop hook's `last_assistant_message` of the
  bound lead launch, labelled as a record with the real session one action
  away. Members' text, other prompts, tool input/output and transcripts MUST
  NOT be kept or shown (Constitution VI, the room exception). Text is shown
  with its own direction (`dir="auto"`), so Arabic replies read correctly.
- **FR-087**: The thread MUST live only in Rubban's owner-only state database,
  keep at most the newest 500 messages and nothing older than 30 days per
  workspace, update live, show when the lead is working or waiting on the
  user, and offer a "clear the room" action with confirmation. A reply longer
  than 16,000 characters is shortened and says so.

- **FR-088**: The board MUST be chat-first: a list of threads (the lead's room
  pinned first, then every member in workspace order) and one open thread. On
  narrow screens the list and the thread are separate screens; on wider ones
  they sit side by side. Rows never move when a state changes; lanes become
  status badges and filters (US6).
- **FR-089**: A "Needs you" section MUST list sessions waiting on the user and
  sessions whose last turn failed, with reason and age, above the list. Its
  count shows in the header and the document title. The item names the tool
  when known and opens that session's conversation, whose action card offers
  the answer (FR-100) and the terminal.
- **FR-090**: Each member MUST have a thread holding the user's delivered board
  messages to it and its final reply per turn (Stop hook, the member's own
  secret-verified launch), under the conversation exception (Constitution VI
  v1.2.0), with FR-087's retention and a per-thread clear. A reply to a turn
  started by a message from another session is marked as such. (A turn typed
  directly in the terminal cannot be told apart from a board message by the
  hooks, so it is not marked.)
- **FR-091**: Sending MUST show an honest result per message: sending,
  delivered, not delivered (with the reason, draft kept), or left in the input
  box (dialog or state change). Nothing is queued or retried automatically.
- **FR-092**: The terminal MUST open only on an explicit action, as a drawer at
  the inline end on wide screens, a modal on medium screens and a full-screen
  sheet on phones, with a visible close control outside the terminal frame;
  Esc on the host UI and Back close it; focus returns to the opener. The board
  stays live underneath.
- **FR-093**: Hash routes MUST address the list, a thread and an open terminal
  (`#/`, `#/t/<thread>`, `#/t/<thread>/terminal`, `#/users`), so Back and
  reload keep the user's place.
- **FR-094**: The room composer MUST offer an `@` picker (typing `@` or a
  button) for members and everyone, shown as removable recipient chips; the
  message still goes to the lead exactly as typed, prefixed with the mentions.
- **FR-095**: Settings (language, theme, users, sign out) MUST live in an
  account menu; the chosen theme and language persist across reloads and
  devices (stored per user).
- **FR-096**: A failed last turn MUST be shown with an error treatment and its
  error class; offline is neutral, not an error.
- **FR-097**: New replies MUST be announced politely to screen readers; the
  thread follows new messages only when already at the bottom, otherwise shows
  a "new messages" control; times show the date when not today.
- **FR-098**: The visual design MUST follow one token set (colour, type scale,
  spacing, radii, elevation, motion) for light and dark, with at most one
  filled button per region and AA contrast for text and control boundaries.
- **FR-099**: All new text MUST be in every active locale's catalogue; message
  bodies use `dir="auto"`, and names, mentions, paths and tool names are
  isolated LTR runs in RTL.

- **FR-100**: When the owner enables `[composer] answer_permissions`, a thread
  whose session waits on a permission request MUST show an action card naming
  the tool and showing the command its PermissionRequest hook reported, which
  must match the session's dialog character for character before any answer;
  a command the screen cannot show exactly (multi-line, or anything but
  printable ASCII, e.g. Arabic text) is answered in the session (Constitution VI v1.4.0, only while pending), with "Allow once",
  "Deny" and "Terminal". When disabled, or for a command it cannot answer, the
  card still shows the command and offers the terminal, plus the Claude app
  link when the session's own Remote Control link is known.
- **FR-101**: An answer MUST be delivered only under Constitution IV's
  explicit-answer exception: the request id the user saw is still the latest
  pending one; the visible screen shows "Do you want to proceed?", the tool's
  name and "❯ 1. Yes" selected (E16, E27); one answer per request. Allow once is
  Enter; Deny is Escape (E27). Anything else refuses with a reason and sends
  nothing.
- **FR-102**: Every answer MUST be recorded (user, session, request, decision,
  outcome); a second answer to the same request is refused.
- **FR-103**: A failed last turn MUST show an action card with the error and,
  when the user's last board message to that session is known, a "Send it
  again" action (an explicit, guarded compose).
- **FR-104**: The Needs-you list MUST include sessions waiting on the user,
  failed turns, finished turns the user has not yet seen (Ready to
  review), and sessions whose state is unknown (other than just starting),
  since an unknown state may hide a wait; the list marks which.

### Key Entities

- **Workspace**: a name, a root folder, an ordered list of members and a lead
  configuration. Only one workspace runs at a time in the MVP.
- **Member**: short name (unique in the workspace), absolute path, role
  description, optional model, start commands, parent-instruction inheritance
  choice, detected-signal summary.
- **Session**: one running Claude Code process that Rubban started, either a
  member session or the lead. It has the member it belongs to, a messaging
  name, start time, and observations.
- **Auxiliary window**: a running start command attached to one member, with
  its command, start time and observed exit.
- **Observation**: one piece of evidence about a session. It records which
  signal it came from, when it arrived, and what it said: working, waiting
  for permission, waiting for input, turn ended, error, ended, or another
  value. Card state is derived from observations only.
- **Board user**: a named person allowed to use the board. Has credentials
  (held outside the repository), a language preference and a theme preference.
  It is shaped to later carry roles or an external identity (SSO), which are
  not used in the MVP. Records, per session, when the user last opened that
  session's card; this drives the per-user "Ready to review" lane.
- **Composer entry**: text a board user sent into a session. It records who
  sent it, to which session, and when. It is held in Rubban's runtime data,
  never in the repository.
- **Locale catalogue**: a set of keyed strings for one language, with its
  writing direction from locale data.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: From a root folder with 4 member candidates, the user defines a
  workspace in under 5 minutes, first time, without reading docs beyond
  built-in help.
- **SC-002**: Start brings every member session, auxiliary window and the lead
  to a running state in under 60 seconds for a 5-member workspace.
- **SC-003**: After a full init → start → work → stop cycle, **zero** files
  have changed inside any member or the workspace root, except files the agents
  themselves edited or that the user explicitly opted in to.
- **SC-004**: A cross-repo task needing work from two members is completed
  through the lead with zero prompts or replies copied by hand between sessions.
- **SC-005**: For 95% of state changes, the board reflects the change within 2
  seconds of it happening.
- **SC-006**: From a phone on the private network, the user goes from opening
  the board to typing into a chosen session in under 15 seconds, through the
  composer, or through the terminal when enabled.
- **SC-007**: With the board stopped or unreachable, a member's turn takes no
  more than 1 second longer than with Rubban absent.
- **SC-008**: In a fault-injection run (signals disabled, session killed, board
  restarted, machine slept), **zero** cards display a definite state that
  contradicts reality. Every gap shows as unknown, stale or ended.
- **SC-009**: **100%** of unauthenticated requests to the board, its live feed
  and its terminals are refused.
- **SC-010**: In Arabic, every screen passes a review for no untranslated UI
  text, correct mirroring, and no garbled left-to-right islands. Adding a new
  locale needs zero code changes.
- **SC-011**: On a 360 px phone, the "Needs you" items and the lead thread are
  reachable without scrolling past more than one screen, and the header takes
  at most 64 px.
- **SC-012**: A fresh-eyes design review in the browser (a reviewer with no
  prior knowledge) rates the redesigned board free of BLOCKER/ERROR usability
  findings.

## Assumptions

- **Single host, few trusted users.** The owner runs everything natively on
  one macOS machine, the one that holds the repos, environments and dev
  servers. A few trusted people may use the board with their own logins.
  Every device other than the host only views and types, over a private
  network.
- **Claude Code.** The user has Claude Code installed and signed in with a plan
  that includes Remote Control. The minimum version is the one recorded in
  the plan's research (R11). This spec doesn't restate it.
- **Terminal multiplexer.** A terminal multiplexer is available on the host,
  and the user may attach to sessions with it directly.
- **Private network.** The operator already runs a reverse proxy and a private
  network (VPN or overlay) in front of the host. Rubban only needs a listen
  address and a trusted-proxy list.
- **Cards are sessions.** In the MVP, cards represent sessions, not work items.
  Work-item cards are a later feature.
- **Agent-to-agent text.** The MVP board does not show the bodies of messages
  between sessions. Claude Code offers no documented signal for received
  messages, and transcripts are explicitly unstable (research §3.12, §5.2).
  The shared timeline is a later feature.
- **Fresh conversations.** Start begins fresh conversations by default.
  Resuming a member's previous conversation is optional, if Claude Code
  supports it by name.
- **Start commands are trusted.** Start commands are the user's own and are
  run as written. Rubban doesn't create environments or install
  dependencies.
- **The `rub` name is free.** No collision was found on PATH, Homebrew or PyPI
  (research §11.1).
- **Chosen stack.** The stack is recorded in `docs/decisions.md` (D-04 to
  D-06) and applied in the plan. It is not part of this spec.

## Out of Scope / Later Features

- A timeline of all messages between sessions, including member-to-member
  traffic. (The MVP room shows only the user's room messages and the lead's
  replies, FR-086.)
- Roles and permission sets (e.g. watch-only users), per-workspace access,
  SSO or other external sign-in, and partner access beyond trusted
  full-access users.
- A Telegram or other chat bridge.
- Local-model helpers.
- Spawning ad-hoc agents from the board.
- Work-item cards.
- Several workspaces running at once.
- Translating the `rub` CLI's own output.
- A desktop window for the board (macOS, then Windows).
- Linux and Windows as agent hosts (Windows needs a constitution amendment).
- A Homebrew tap.
