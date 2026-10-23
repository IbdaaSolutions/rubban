# Feature Specification: Conversations as tickets

**Feature Branch**: `011-conversation-tickets`

**Created**: 2026-10-22

**Status**: Draft

**Input**: Maintainer, 2026-10-22, with a screenshot of the board (Lead open, all eight agents
listed on the left, most "waiting for its first instruction"):

> The left pane is always the same list of agents, probably fine, but it would be good if we only
> call the agents we need for that particular conversation. Doing so means we need better
> conversation tracking: if I open conv 1083-XY, it loads all the relevant agents chosen at the
> start of that conversation. A thread needs a proper name, probably from Claude itself; if not,
> it changes after the first reply, adapts after the second or third, and then sticks. A thread
> name has an ID; if started on the Lead and a sub-agent is then called, that agent's thread name
> gets -NAME at the end, matching the one started with the Lead. Think of a conversation like a
> ticket: open it, and it loads all relevant agents' panes and their threads for it.

## Context

Since 002, a *conversation* is a durable record bound to one Claude Code session: one agent, one
thread. The work the maintainer actually does spans agents: they ask the Lead something, the Lead
brings in two members, and the answer comes back through the Lead. Today nothing ties those
threads together. The board lists every agent all the time, `rub up` starts every member whether
or not it will be needed, and the only names are the first words of the first message.

011 adds a **ticket**: one piece of work, with an ID, a title, the agents taking part (its
**roster**) and one thread per agent. Opening a ticket shows exactly its agents and their threads
for that work. Agents are started when a ticket calls them, not all at once.

Vocabulary is that of 001 to 010. New here:

- **Ticket**: one piece of work across one or more agents. On the board it is called a
  **conversation**, always shown with its ID; each agent's part is a **thread**. It owns a title, a roster and its agents' threads.
- **Ticket ID**: a short, human-friendly, per-project identifier, e.g. `RB-1083` (project prefix +
  number). Never reused within a project, except the newest number of a ticket nothing was ever
  written in, which Rubban drops (FR-002).
- **Roster**: the agents taking part in a ticket. Always includes the agent it started on.
- **Agent thread**: one agent's 002 conversation inside a ticket. Its ID is the ticket ID plus the
  agent's name, e.g. `RB-1083-backend`; the thread the ticket started on carries the bare ticket
  ID.
- **Settled title**: a title that no longer changes on its own.

## Constitution and decisions affected

- **I (official CLI only).** Rubban never calls a model to name a ticket. A title can come only
  from the user, from the sessions themselves (in their own replies or by an action they take),
  or from the user's own words.
- **III (one member, one context).** Each agent thread is still its own session in its own
  folder. A ticket groups records; it never merges contexts or shares a session between members.
- **V (truthful state).** A ticket shows each roster agent's real state, including "not started"
  and "busy in another ticket". Which ticket a reply belongs to is shown only when Rubban knows
  it; otherwise it is shown as unknown.
- **VI (conversation exception).** A ticket shows only what each agent thread already may: the
  user's board messages and each session's final replies, each in its own thread. Grouping
  threads under a ticket does not put one session's text into another's thread.
- **XI, XII.** Every new label, state, ID hint and refusal is in every locale. Ticket IDs, agent
  names and thread IDs are LTR islands, never translated. Tickets work from phone width.
- **D-23 (durable conversations).** Kept: each agent thread is a D-23 conversation. 011 adds the
  level above it.
- **D-26 (one running conversation per folder).** **Changed, by the maintainer (2026-10-22).** A
  member folder MAY hold several running conversations, each for a different ticket, up to a
  per-project limit. Rubban warns whenever more than one of them could change files there
  (FR-023). Switching an agent between tickets stays available. Needs a new decision entry
  superseding D-26 in part; Constitution III is unaffected (separate sessions, never a shared
  one).
- **D-20 (chat-first board).** The thread list on the left becomes the open ticket's roster rather
  than every configured agent. D-20 and D-23 get a follow-up decision entry when this is planned.

## Clarifications

### Second opinion (Codex, 2026-10-22)

Codex agreed with a ticket above existing conversations and keeping each conversation bound to one
session. Taken into this draft: opening a ticket never starts sessions (FR-017); "Needs you" stays
project-wide (FR-018); attribution only by session binding, never by reading text (FR-021); thread
IDs are references, not identities (FR-004); Lead additions need the user by default (FR-014);
threads are described as linked, not a full record (FR-022). Codex would ship titles as manual plus
first-message fallback first and add session proposals later; this draft keeps proposals at P2.
Codex recommended stop-and-switch for a busy agent.

### Session 2026-10-22

- Q: When an agent is needed by a second ticket while running for another, what should Rubban do?
  → A: Offer to switch (stop the other ticket's thread, start or resume this one, with
  confirmation). **And** allow several agents in the same working folder at once: "ideally only
  one actually writing the same stuff", with warnings that clearly say "be careful asking for
  changes here". → FR-020 to FR-024, D-26 changed.
- Q: When the Lead wants another agent in a ticket, does it join at once or wait for the user?
  → A: Ask the user by default; a config setting and a board switch can turn that off. It must not
  be confused with Claude Code's own auto / accept-edits modes. → FR-014, FR-014a.
- Q: How should a ticket's title behave after the session proposes one? → A: It may change
  after replies 1, 2 and 3, then settles; a user rename stops all changes. → FR-032, FR-033.
- Q: What should the board call a ticket? → A: "Conversation", shown with its ID; each agent's
  part is a "thread". "Ticket" stays the spec and CLI term. → Vocabulary, Assumptions.
- Q: When a project is opened on the board, what appears first? → A: The conversation the user
  had open last, or else the most recently active one, with its agents on the left. → FR-011a.

### Session 2026-10-22 (after trying the build)

- Q: The left pane still lists every agent; how should conversations and agents both be
  reachable? → A: Tabs with small icons at the top of the left pane: **Conversations** and
  **Agents**. Clicking a conversation drills into its agents (with a way back); clicking an agent
  drills into its threads across conversations. → FR-011b.
- Q: "Not sure how to make it proper if one clicks a nested tab first." → A: The pane is drawn
  from the address, never from click history: a deep link opens the right tab at the right depth
  with a way back to its list, and a refresh shows the same thing. → FR-011b, FR-005a.
- Q: Which addresses? → A: Clean paths that are the IDs the user sees, no `#`:
  `/<project>/<REF>`, `/<project>/<REF>-<agent>`, `/<project>/agents/<agent>`, `/<project>`
  (project home). Old `#/…` links redirect once. → FR-005a.
- Q: Needs you as its own tab or pinned? → A: Pinned at the bottom of both tabs, and the user may
  collapse it (to a one-line count); a new permission request opens it again. → FR-018a.
- Q: (screenshot) The shared-folder warning? → A: Dismissable; and before anything starts a
  thread in a folder where others run, a proper modal that waits for the user's click. The lead's
  own folder (Rubban's) never warns. → FR-023a.
- Q: (screenshot) Message layout? → A: The user's own messages on the other side of the thread
  (inline end), like a chat. → FR-022a.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Open a ticket and see only its agents (Priority: P1)

The maintainer starts a new piece of work on the Lead. The board creates a ticket with an ID and
shows only the Lead in the left pane. When the work brings in `backend` and `frontend`, they
appear in the left pane under that ticket, each with its own thread. Later the maintainer opens
the ticket from the conversation list, and the same three agents and their threads are there.

**Why this priority**: This is the core of the request: the left pane reflects the work, not the
configuration. Everything else builds on a ticket existing.

**Independent Test**: Start a ticket on the Lead, add one member to it, stop everything, reopen
the ticket from history, and check that exactly those two agents and their threads are shown.

**Acceptance Scenarios**:

1. **Given** a project with eight members, **When** the user starts a new conversation on the
   Lead, **Then** a ticket with a new ID is created and the left pane lists only the Lead.
2. **Given** an open ticket whose roster is Lead, `backend` and `frontend`, **When** the user
   opens it from the conversation list a day later, **Then** the left pane lists exactly those
   three agents, each with that ticket's thread and its real current state.
3. **Given** an open ticket, **When** the user chooses "Show all agents", **Then** every
   configured agent is listed, roster agents first and marked as part of the ticket.
4. **Given** a ticket started directly on a member (not the Lead), **Then** that member is the
   ticket's first agent and its thread carries the bare ticket ID.

---

### User Story 2 - Bring an agent into a ticket only when needed (Priority: P1)

Agents are no longer all started up front. When the user mentions an agent in a ticket, or the
Lead asks for one, that agent joins the ticket's roster and its thread starts for that ticket.

**Why this priority**: The maintainer's first point. Starting only the agents a piece of work
needs keeps the board readable and avoids idle sessions.

**Independent Test**: Start a ticket on the Lead, mention `@backend` in a message, and check that
`backend` joins the roster, starts a thread named `<ID>-backend`, and no other member starts.

**Acceptance Scenarios**:

1. **Given** a ticket whose roster is the Lead only, **When** the user sends a message mentioning
   `@backend`, **Then** `backend` joins the roster and a thread `<ID>-backend` starts for it
   before the message is delivered.
2. **Given** a ticket with "Lead may add agents" off (the default), **When** the Lead asks Rubban
   to bring in `frontend`, **Then** a request appears in "Needs you" and `frontend` joins only
   after the user confirms; with it on, `frontend` joins at once. Either way the ticket shows who
   asked, who allowed it and when.
3. **Given** a project brought up with `rub up`, **Then** only the Lead is started; a member
   starts only when a conversation calls it or the user starts a conversation on it.
4. **Given** the user removes `frontend` from a ticket's roster, **Then** its thread stops (its
   record is kept), it leaves the left pane for that ticket, and it can be brought back later,
   resuming the same thread.

---

### User Story 3 - A ticket gets a proper name that settles (Priority: P2)

A new ticket starts with a provisional title from the user's first message. After the first reply
it gets a proper title proposed by the session working on it. Over the next two replies the title
may be refined, then it settles and stops changing. The user can rename at any time, and a user's
name always wins.

**Why this priority**: Names make history usable, but tickets are useful with an ID and a
provisional title.

**Independent Test**: Start a ticket, exchange three replies, and check the title went
provisional → proposed → settled; rename it and check no later reply changes it.

**Acceptance Scenarios**:

1. **Given** a new ticket, **When** the first message is sent, **Then** the title is the start of
   that message, marked as provisional.
2. **Given** the first final reply arrives with a title proposed by the session, **Then** the
   ticket takes that title.
3. **Given** the second or third final reply proposes a different title, **Then** the ticket takes
   it; **after** the third reply, proposals are ignored and the title is shown as settled.
4. **Given** the user renamed the ticket, **Then** no session proposal changes it again.
5. **Given** no session ever proposes a title, **Then** the provisional title stays and the user
   can rename it; nothing is invented.
6. **Given** agent threads in the ticket, **Then** each shows the ticket's title with its own
   thread ID (`RB-1083-backend`), and the title changes everywhere at once.

---

### User Story 4 - Find and reopen any ticket by ID (Priority: P2)

The conversation list, search and ⌘K palette list tickets, not separate agent threads. Typing an
ID (`1083`, `RB-1083` or `RB-1083-backend`) opens that ticket, and with a thread ID, that agent's
thread within it.

**Why this priority**: The "open conv 1083-XY" request. It makes tickets addressable from the
board, the CLI and messages between people.

**Independent Test**: Create two tickets, search each by full ID, by number and by a thread ID,
and check each opens the right ticket and thread.

**Acceptance Scenarios**:

1. **Given** ticket `RB-1083`, **When** the user types `1083` in ⌘K, **Then** it is the top result.
2. **Given** `RB-1083-backend`, **When** opened, **Then** the ticket opens with `backend`'s thread
   in front.
3. **Given** the CLI, **When** the user runs a ticket command with `RB-1083`, **Then** it acts on
   that ticket (show, rename, add or remove an agent, stop, close).

---

### User Story 5 - Close, stop and resume a ticket as one (Priority: P3)

When the work is done the user closes the ticket: its running agent threads stop together and it
leaves the active list. Reopening resumes the threads that can be resumed.

**Why this priority**: Useful housekeeping; until it exists, threads can be stopped one by one.

**Independent Test**: Close a ticket with three running threads, check all stop and the ticket is
shown as closed; reopen it, check each thread is resumed or shown as not resumable.

**Acceptance Scenarios**:

1. **Given** a ticket with running threads, **When** the user closes it and confirms, **Then**
   every running thread in it stops, records are kept, and the ticket is shown as closed.
2. **Given** a closed ticket, **When** the user reopens it, **Then** it is open again and nothing
   starts; **When** the user chooses "Reopen and resume", **Then** each roster agent's latest
   thread is resumed when resumable (002 rules), and each one that is not is shown as such, one by
   one. Older threads of the same agent stay in history.

---

### Edge Cases

- **Agent busy in another ticket.** `backend` is running for `RB-1083` and is needed in
  `RB-1090`. The user chooses: switch it (stop `RB-1083-backend`, start or resume
  `RB-1090-backend`), or run a second `backend` thread alongside, with the shared-folder warning.
- **Two threads in one folder both changing files.** Both are shown with a warning on each, in
  both tickets; Rubban never blocks or pauses either (the agents' work is the user's business,
  Principle II), it only makes the overlap visible.
- **Folder limit reached.** Starting another thread there is refused, naming the threads holding
  it; switching is still offered.
- **The Lead messages "backend" while two `backend` threads run.** Each running thread is
  addressed by its thread ID, so the message goes to the one for the Lead's own ticket, never to
  the other ticket's.
- **Lead relays to a member outside the roster.** The Lead tries to message a member that is not
  running for this ticket. The message cannot be delivered (the member has no running session, or
  is running for another ticket). The Lead is told, and the user sees it.
- **Resume inside a session.** The user resumes another conversation from a session's own
  terminal (`/resume`). Rubban cannot prevent it: the reply goes to the conversation that session
  now is (by session, as always), the move is shown on both tickets, and if it leaves two running
  threads of one agent in a ticket or a folder over its limit, that is shown, not hidden.
- **Attribution.** A member's final reply belongs to the ticket its running thread was started
  for. Rubban never guesses attribution from text. A reply arriving after the member was moved to
  another ticket goes to the thread it was sent from, by session, not by current roster.
- **`/clear` in an agent thread.** 002 splits the conversation; the new conversation stays in the
  same ticket and gets the next thread suffix (`RB-1083-backend-2`).
- **Branch or related.** Branching an agent thread, or starting a related conversation, starts a
  new ticket linked to the old one (the link is shown on both).
- **Start implementation after a plan.** The new conversations that replace the plan
  conversations stay in the same ticket, as further threads of their agents.
- **Member renamed or removed.** The thread keeps its ID; the agent shows under "Former members"
  in that ticket's roster (002 behaviour).
- **Two members with names that collide after the suffix** (e.g. `backend` and `backend-2`).
  Thread IDs stay unique: the suffix rule is applied to the member's slug, and a clash adds a
  further number.
- **Titles in Arabic or any language.** A proposed or user title is kept exactly as written,
  shown with its direction isolated.
- **Proposed title is empty, overlong or contains markup.** It is ignored or trimmed to the limit;
  never interpreted.
- **Existing conversations (before 011).** Each becomes a one-agent ticket with a new ID; a lead
  plan with linked member plans (002 `plan_member`) becomes one ticket with all of them.

## Requirements *(mandatory)*

### Functional Requirements

**Tickets and IDs**

- **FR-001**: Rubban MUST create a ticket for every new conversation started from the board or the
  CLI, on the Lead or on a member.
- **FR-002**: Every ticket MUST have an ID made of a per-project prefix and a number that increases
  within the project and is never reused, even after a ticket is cleared. The one exception: a
  ticket nothing was ever written in (no message or reply, no user title, no roster change,
  nothing pinned, attached or captured) is dropped once no session works in it, and when it held
  the newest number that number goes to the next ticket, so `rub up` restarts leave no gaps.
- **FR-003**: The project prefix MUST be settable per project, default derived from the project
  name, and never shared: a prefix in use by one project, now or in the past (old refs keep
  working), cannot be taken by another.
- **FR-004**: The agent thread the ticket started on MUST carry the bare ticket ID; every other
  agent thread MUST carry the ticket ID followed by `-` and the agent's slug; a further thread for
  the same agent in the same ticket MUST add `-2`, `-3`, and so on. A thread ID is a reference for
  people, fixed when the thread is created; it is not the thread's identity, which stays the 002
  conversation.
- **FR-005**: A ticket and an agent thread MUST be openable by ID from the board (address, list,
  ⌘K) and the CLI. A bare number MUST resolve within the current project.
- **FR-005a**: Board addresses MUST be clean paths made of the IDs shown: `/<project>` (project
  home), `/<project>/<REF>` (a conversation, its first thread), `/<project>/<REF>-<agent>[-N]`
  (that thread), `/<project>/agents/<agent>` (an agent across conversations). A refresh or a
  shared link MUST show the same conversation, thread and left-pane depth. Old `#/…` addresses
  MUST redirect once to their clean form. Project names that would shadow the service's own paths
  (`api`, `term`, `i18n`, `console`, `assets`) are refused.

**Roster and agents on demand**

- **FR-010**: Each ticket MUST record its roster: which agents take part, who added each, when,
  and how (started there, user mention, user choice, Lead request).
- **FR-011**: When a ticket is open, the board's agent list MUST show only its roster by default,
  with a way to show every configured agent.
- **FR-011a**: Opening a project on the board MUST open the conversation that signed-in user had
  open last on that device, or, failing that, the project's most recently active one; with no
  conversations yet, an empty new conversation on the Lead. The conversation list MUST be one
  action away. Opening it this way MUST NOT start any session (FR-017).
- **FR-011b**: The left pane MUST have two tabs with icons, **Conversations** (open
  conversations: reference, title, their agents, what needs the user) and **Agents** (every
  member, with the conversations it runs in). Choosing a conversation shows its roster; choosing
  an agent shows its threads; each with a way back to its list. Which tab and depth are shown
  follows the address (FR-005a), so a deep link or refresh never depends on earlier clicks.
- **FR-012**: The user MUST be able to add an agent to a ticket by mentioning it in a message or by
  choosing it, and remove an agent from a ticket, which stops its thread and keeps the record.
- **FR-013**: Adding an agent MUST start (or resume) that agent's thread for the ticket before any
  message for it is delivered.
- **FR-014**: The Lead MUST be able to ask Rubban to bring an agent into its ticket. By default the
  request waits in "Needs you" ("Lead wants to bring in backend") and the agent joins only after
  the user confirms. A setting **"Lead may add agents"** lets requests go through without
  confirmation: a project default in configuration (off by default) and a switch on the board per
  ticket that overrides it. Either way every request and who allowed it is shown in the ticket.
- **FR-014a**: That setting MUST be named, placed and shown so it cannot be mistaken for Claude
  Code's own permission modes (auto, accept edits, plan, bypass): it never uses their words or
  their badge, never changes a session's permission mode, and turning it on lets the Lead start
  agents only, never answer their prompts (Principle IV).
- **FR-015**: `rub up` MUST start only the Lead. A member MUST start only when a ticket calls it
  or the user starts a ticket on it (`rub up --only MEMBER` starts a new ticket on that member).
- **FR-018a**: The pinned "Needs you" section MAY be collapsed by the user (per device) to a
  one-line count; it MUST open again when a new permission request arrives.
- **FR-016**: The board MUST show each roster agent's real state for this ticket: not started,
  starting, running (with its 001 lane), stopped, busy in another ticket (naming it), or unknown.
- **FR-017**: Opening a ticket MUST NOT start or resume any session by itself; it restores the
  roster and records. Starting, resuming and switching are explicit actions.
- **FR-018**: "Needs you" MUST stay project-wide: a permission request or question from an agent
  MUST be shown whatever ticket is open, naming the ticket it belongs to.

**Attribution and isolation**

- **FR-020**: An agent MUST have at most one running thread per ticket. When a ticket needs an
  agent already running for another ticket, Rubban MUST offer two choices, each confirmed:
  **switch** (stop the other ticket's thread, record kept, then start or resume this ticket's) or
  **run alongside** (start this ticket's thread in the same folder, with the FR-023 warning).
- **FR-020a**: A folder MUST NOT hold more running threads than the project's limit (default 3,
  owner-settable, the Lead's Rubban-owned folder included). A start over the limit is refused,
  naming the threads holding the folder.
- **FR-021**: A final reply MUST be recorded in the agent thread whose session produced it. Rubban
  MUST NOT move or copy a reply between threads or tickets.
- **FR-022**: Each thread MUST keep only what 002 keeps (the user's board messages and final
  replies). A ticket view MAY show its threads side by side, each labelled with its agent and
  thread ID; it MUST NOT merge them into one stream. The board MUST describe them as the
  ticket's linked threads, not as a full record of what happened: what the Lead and members say
  to each other through native messaging is not seen by Rubban.
- **FR-023**: Whenever a folder holds more than one running thread, Rubban MUST show a
  shared-folder warning on each of them, in every ticket, in the roster and next to the message
  box: which other tickets' threads work there and whether each may change files. The warning
  MUST be stronger when more than one of them may change files ("be careful asking for changes
  here"), and shown before a message is sent to such a thread.
- **FR-023a**: The shared-folder warning MAY be dismissed (per device, per thread); it MUST show
  again when the set of other threads or their write states change. Before any start that would
  put a thread in a folder other threads already run in, the board MUST show a modal naming them
  and start nothing until the user confirms. The lead's own (Rubban-owned) folder never warns.
- **FR-024**: "May change files" MUST come only from what Rubban observes: a thread started in
  plan mode, or last reported in plan mode, is read-only; a thread seen running a file-changing
  tool this turn (004 progress, tool names only, in memory) is shown as **changing files now**;
  anything else is shown as **may change files**. Rubban MUST NOT claim a thread is read-only
  without that evidence, and MUST NOT block, pause or answer for any thread because of overlap.
- **FR-025**: Every running thread MUST be addressable on its own, both from the board (by its
  thread ID) and by the Lead through native messaging (by its session address: the ticket ref
  plus the agent, e.g. `RB-1083-backend`, shown beside it), so two threads of the same member in
  different tickets are never confused. A thread ID is a fixed label; the address is the one the
  running session actually has.

- **FR-022a**: In a thread, the user's own messages MUST sit on the inline-end side and agents'
  replies on the start side (direction from the locale, never a language check). A reply's last
  line `[[title: …]]` MAY be drawn as a small "proposed title" tag; its characters stay in the
  reply as received (Copy copies them).

**Titles**

- **FR-030**: A new ticket's title MUST start as the beginning of the user's first message,
  marked provisional.
- **FR-031**: A session working on the ticket MUST be able to propose a title. Rubban MUST accept
  a proposal only from the thread the ticket started on, through a documented route that does not
  require Rubban to call a model or read a transcript.
- **FR-032**: Proposals MUST be applied after the first, second and third final reply of that
  thread and ignored afterwards; the title is then shown as settled.
- **FR-033**: A title set by the user MUST win over and stop all proposals, from then on.
- **FR-034**: A title MUST be kept exactly as written (any language, directional marks included),
  never interpreted as markup, and changed everywhere it is shown at once. A user title over 200
  characters is refused; a session proposal over 200 characters or containing control characters
  is ignored, never altered (only the spaces around the marker's text are not part of it).
- **FR-035**: Where the title came from (first message, session proposal, user) MUST be visible.

**Lifecycle**

- **FR-040**: The user MUST be able to close a ticket, which stops its running threads after one
  confirmation that lists them, and reopen it. Reopening alone starts nothing (FR-017); "reopen
  and resume" resumes each roster agent's latest thread under 002's resume rules and reports each
  outcome separately.
- **FR-041**: Archive, clear, retention and search MUST work on tickets: clearing a ticket clears
  all its threads' records; retention applies per thread as in 002.
- **FR-042**: Existing conversations MUST be migrated into tickets once, without losing records:
  one ticket per conversation, except that a lead plan and its linked member plans become one
  ticket.

**Surfaces**

- **FR-050**: The conversation list, history, Home's "Needs you" and ⌘K MUST show tickets, each
  with ID, title, roster and the state of its agents; a thread needing the user names its ticket.
- **FR-051**: Every new board string MUST be in every locale in the same change; IDs and agent
  names MUST be shown as direction-isolated, untranslated text.
- **FR-052**: Everything above MUST be usable at phone width.

### Key Entities

- **Ticket**: one piece of work in one project. ID (prefix + number), title, title source and
  whether it is settled, state (open, closed, archived), the agent it started on, created and last
  activity times.
- **Roster entry**: an agent's membership in a ticket: agent, added by (user, Lead), how, when,
  removed when.
- **Agent thread**: an existing 002 conversation, now belonging to one ticket, with its thread ID
  suffix.
- **Title proposal**: a title offered by a session; recorded as a ticket event with the reply
  count at which it arrived and whether it was applied (never the reply text itself).
- **Project ticket counter**: the project's prefix and next ticket number.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Opening a ticket shows exactly its roster agents and their threads, with no other
  agent listed by default, in 100% of tickets tested, including after a host restart.
- **SC-002**: After `rub up` on a project with eight members, only the Lead is running until a
  ticket calls another.
- **SC-003**: Any ticket or agent thread can be opened from its ID in under 5 seconds from the
  board, by number alone within the current project.
- **SC-004**: In a test of 20 tickets with three replies each, every ticket whose session proposed
  a title has a non-provisional title after its first reply, and no title changes after the third
  reply or after a user rename.
- **SC-005**: No final reply ever appears in a thread other than the one whose session produced it
  (0 misattributions in the test suite, including busy-agent and `/clear` cases).
- **SC-007**: With two threads running in one folder, the shared-folder warning is shown on both,
  in both tickets, within one board refresh, in 100% of tests; with one of them in plan mode the
  warning says only one may change files.
- **SC-006**: Every existing conversation is still reachable after migration, with its records
  intact.

## Assumptions

- **Word on the board** (clarified): "conversation" + ID for a ticket, "thread" for an agent's
  part. "Ticket" is the term in specs and the CLI. Board strings never say "ticket".
- **ID format.** `PREFIX-NUMBER` (e.g. `RB-1083`) rather than a random code like `1083-XY`: short,
  readable aloud, sortable, and unique per project. A random suffix can be added later if IDs need
  to be unique across hosts.
- **Where a title proposal comes from** is decided in planning, among documented routes only
  (e.g. a Rubban-supplied tool the session can call, or a marked line in the final reply the Stop
  hook already delivers). Claude Code's own session naming is researched, not assumed.
- **Addressing two threads of one member** (FR-025) needs each thread's session name to be its
  thread ID rather than the member name; how this meets 001's launch binding and the Lead's native
  messaging is researched in planning (MEASURED before relied on).
- **Only the starting thread names the ticket.** Members joining later do not rename it.
- The number of agents in a project stays small (tens, not hundreds); the "show all agents"
  toggle covers the rest.
- Out of scope: assignees, due dates, priorities, labels or any issue-tracker workflow; syncing
  with external trackers; locking files or coordinating writes between threads in one folder
  (Rubban warns, it does not arbitrate).
