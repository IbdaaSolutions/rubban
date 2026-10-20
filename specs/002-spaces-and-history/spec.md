# Feature Specification: Spaces, projects and conversation history

**Feature Branch**: `002-spaces-and-history`

**Created**: 2026-10-19

**Status**: Draft

**Input**: User description: "Take this software to the next level. At the moment it is one chat,
one set of agents, not much context. We need history, different dates, project-based or
space-based grouping of chats, plan mode, or whatever. Architect-level thinking: someone who
manages their software and repos not with one login and one session, but with full grouping via
project or space or whatever else you can think of. Take wisdom from the ChatGPT and Claude
desktop apps." (Maintainer, 2026-10-19. Ideation round: Claude Opus (author), Codex and Claude
Fable, each reading the constitution v1.4.0, `docs/decisions.md` and the 001 spec.)

## Context

After 001 the user can run **one workspace** at a time. Each member has **one** conversation, the
lead has one, and the board keeps the newest 500 messages for 30 days. When the user stops for the
night, closes a session, or switches to another product they work on, the work is gone from view:
there is no list of yesterday's conversations, no way to pick one back up, no way to see two
products at once, and no shared brief that tells every agent what the product is.

People who use ChatGPT and the Claude apps already expect:

- chats grouped by **project**, each with its own instructions and reference material;
- **history** grouped by date (Today, Yesterday, Previous 7 days, months), with search;
- **rename, pin/star, archive**;
- **branching** a conversation to try another direction;
- **planning** before acting, and reviewing the plan.

002 brings those ideas to Rubban without breaking what makes Rubban trustworthy: every
conversation is still a real, unmodified Claude Code session; Rubban keeps only the user's own
messages and each session's final replies; permissions stay in the session.

Vocabulary, extending 001:

- **Space:** an optional named group of workspaces, such as "Personal" or "Client work". It only
  organises the board. It never shares context between its workspaces.
- **Workspace** (shown to users as **Project**): unchanged from 001, a root folder plus members,
  plus, new in 002, a **brief**, and its own lead. Several can now run at once.
- **Member:** unchanged, one folder (usually a repo).
- **Conversation:** new. One durable line of work with one member or with the lead. It has a
  title, dates, a record, and the identity of the Claude Code session that holds the real
  conversation. A conversation can be **running** (a live session is attached), **stopped**
  (no live session, can be resumed when Claude Code still has it), or **archived**.
- **Record:** what Rubban keeps of a conversation: the user's board messages and the session's
  final reply per turn (Constitution VI, the conversation exception). It is a partial record,
  never the full conversation.
- **Brief:** a workspace's shared instructions and reference documents, kept by Rubban outside
  every member, given to the lead and, per member, only when the user ticks it.
- **Plan conversation:** a conversation started in Claude Code's plan mode, where the session
  investigates and proposes before it can change files.

## Clarifications

### Session 2026-10-19 (ideation round, recorded by /speckit-specify)

- Q: Which grouping nouns? → A: Keep **Workspace ⊃ Member ⊃ Conversation**, show Workspace to
  users as "Project" (the word people know from ChatGPT and Claude), and add **Space** as an
  optional folder of projects. Codex and Fable both warned against a deeper hierarchy; the real
  power-user need is several projects running at once.
- Q: Does longer history need a constitution amendment? → A: No. Principle VI requires *a*
  retention limit and a clear action; the 500 messages / 30 days figure was decision D-19. 002
  makes retention a per-workspace setting with a longer default (decision change, recorded in
  `docs/decisions.md`).
- Q: Where does the full conversation live? → A: In Claude Code, which already keeps it and can
  resume and fork it. Rubban records which Claude Code session a conversation is bound to and
  asks Claude Code to resume it. Rubban never reads Claude Code's transcripts to rebuild one.

### Session 2026-10-20 (/speckit-specify, maintainer)

- Q: Should the board show plan documents a session writes? → A: Yes. Plan-mode sessions write
  their plan documents to a Rubban-owned plans folder; the board shows them labelled as plans,
  with the conversation's retention and clear action. Constitution v1.5.0 adds "the plan
  exception" to Principle VI.
- Q: Offer parallel conversations in separate working copies? → A: Yes, as a per-member opt-in
  that is recorded in config and shown before the first use. Claude Code creates the copy;
  Rubban never deletes, merges or cleans one. Constitution v1.5.0 clarifies Principle II: a
  launch option that makes Claude Code itself write inside a member counts as a write that needs
  that opt-in.

## User Scenarios & Testing *(mandatory)*

### User Story 1 — Conversations that last across days (Priority: P1)

The user worked with the `app` member on Monday about pricing and on Tuesday about login. On
Thursday they open the board and see, under `app`, a list of conversations grouped as Today,
Yesterday, Previous 7 days, and by month, each with a title, when it last had activity, and
whether it is running. They open Monday's conversation and read its record: their messages and
the agent's final replies.

**Why this priority**: History is the first thing the maintainer named and the base every other
story builds on: a conversation must exist as a durable thing before it can be resumed, searched,
pinned or grouped.

**Independent Test**: Start two conversations with one member on different (simulated) days, stop
everything, restart Rubban, and confirm both are listed under the right date groups with their
records intact.

**Acceptance Scenarios**:

1. **Given** a member with three past conversations and one running, **When** the user opens that
   member, **Then** the running one is listed first and the others are grouped by the date of
   their last activity in the user's own time zone and language.
2. **Given** a conversation from last week, **When** the user opens it, **Then** its record shows
   every retained user message and final reply in order, labelled as a record of replies, with the
   real session (if running) or the resume action (if not) one action away.
3. **Given** Rubban is stopped and started again, **When** the user opens the board, **Then**
   every conversation and its record are still there.
4. **Given** a member is renamed or removed from the workspace, **When** the user looks at its
   past conversations, **Then** they remain listed (removed members under "Former members"),
   never silently deleted.
5. **Given** a conversation whose record was cut by the retention limit, **When** the user opens
   it, **Then** the board says that older messages were removed by the retention setting.
6. **Given** 001 threads exist when 002 is installed, **When** Rubban first starts, **Then** each
   001 thread becomes one conversation with its messages, and nothing is invented to fill gaps.

---

### User Story 2 — Start, resume and branch conversations (Priority: P1)

From the board the user starts a **new conversation** with a member (or the lead), choosing
"normal" or "plan first". Later they **resume** a stopped conversation and the same Claude Code
conversation comes back to life with its full context. When they want to try another approach
without losing the first, they **branch** it: a new conversation that starts with everything the
original knew, while the original stays as it was.

**Why this priority**: Without this, history is read-only. Resume and branch are what make
yesterday's work usable today.

**Independent Test**: Start a conversation, send a message, stop it, resume it from the board,
and confirm the session remembers the earlier exchange; then branch it and confirm both
conversations exist and the original is unchanged.

**Acceptance Scenarios**:

1. **Given** a member with no running conversation, **When** the user chooses "New conversation",
   **Then** a real Claude Code session starts in that member's folder with that member's own
   rules (001 behaviour), appears as running within 10 seconds, and becomes the open thread.
2. **Given** a member that already has a running conversation, **When** the user asks for a new
   one in the same folder, **Then** the board explains that only one conversation may work in a
   folder at a time and offers to stop the running one first (it is never stopped silently).
3. **Given** a stopped conversation that Claude Code still has, **When** the user chooses
   "Resume", **Then** that same Claude Code conversation restarts in the member's folder with
   Rubban's launch settings applied again, and the record continues in the same thread.
4. **Given** a stopped conversation that Claude Code no longer has (it was cleaned up or never
   bound), **When** the user looks at it, **Then** "Resume" is not offered, the board says why,
   the record stays readable, and "Start a related conversation" is offered instead.
5. **Given** a conversation, **When** the user chooses "Branch", **Then** a new conversation is
   created from it through Claude Code's own fork, titled "<title> (branch)", linked to its
   origin, and the original keeps its own identity and record.
6. **Given** a running conversation, **When** the user chooses "Stop", **Then** its session ends
   after confirmation, the conversation becomes stopped, and its record stays.
7. **Given** the CLI, **When** the user runs the conversation commands (list, new, resume, stop),
   **Then** they do the same things as the board, with the same refusals and the same outcomes.

---

### User Story 3 — Several projects at once, one board (Priority: P1)

The user maintains several products. Each is a workspace (a project), with its own repos and
lead. They start two projects in the morning. The board shows a project switcher, and a **Home**
view across every project: what needs them first (from any project), what is running, and the
latest activity. Switching the viewed project never stops another one.

**Why this priority**: The maintainer's "not one login and one session" is about several products
in parallel. Today only one workspace can run on a host.

**Independent Test**: Define two workspaces, start both, trigger a "Waiting on me" in one while
viewing the other, and confirm it appears on Home and in the switcher's badge without switching.

**Acceptance Scenarios**:

1. **Given** two workspaces, **When** the user starts both, **Then** both run at the same time
   under one Rubban service and one board address, each with its own sessions and its own lead.
2. **Given** a session in project B starts waiting on the user, **When** the user is viewing
   project A, **Then** Home and the project switcher show it within the same time limit as 001's
   live updates, and one action opens it.
3. **Given** Home, **When** the user opens it, **Then** it lists every project with its state
   (running, partly running, stopped), its count of conversations needing the user, and its most
   recent activity, and lets them start or stop a project after confirmation.
4. **Given** one project is stopped, **When** the user stops it, **Then** no other project's
   sessions, records or board connections are affected.
5. **Given** two projects list the same folder as a member, **When** both run, **Then** the
   one-conversation-per-folder rule holds across both projects, and the board shows which
   project holds the folder.
6. **Given** a phone, **When** the user opens the board, **Then** Home, the project switcher, the
   conversation list and the open conversation are each reachable by touch in a stacked layout.

---

### User Story 4 — Find and organise: search, rename, pin, archive (Priority: P2)

The user remembers "we decided something about refunds" but not where. They search, and get
matching conversations across all projects with the matching message highlighted. They rename
conversations to meaningful titles, pin the two they come back to daily, and archive finished
ones so lists stay short.

**Why this priority**: Once history accumulates, retrieval decides whether it is useful. It
depends on US1 existing.

**Independent Test**: Seed conversations across two projects, search for a word that appears in
one retained reply, and confirm it is found in under a second; then rename, pin and archive and
confirm the list order and filters.

**Acceptance Scenarios**:

1. **Given** retained records in several projects, **When** the user searches a word or phrase,
   **Then** matching conversations are listed with project, member, date and a highlighted
   excerpt, newest first, filterable by project, member, date range and author (me / agent).
2. **Given** a search, **When** it shows results, **Then** it states plainly that it covers
   titles and Rubban's records only, not what was typed directly in a terminal or the agents'
   tool activity.
3. **Given** a new conversation, **When** the user sends the first message, **Then** the
   conversation is titled from that message (first line, shortened) until the user renames it.
4. **Given** a conversation, **When** the user renames, pins, unpins, archives or unarchives it,
   **Then** the change shows on every board the user has open within the live-update limit.
   Pins are per user; titles and archive state are shared.
5. **Given** an archived conversation, **When** the user browses lists, **Then** it is hidden
   unless the "Archived" filter is on; archiving never stops a running session (it asks to stop
   first) and never deletes the record.
6. **Given** a conversation, **When** the user clears its record, **Then** after confirmation the
   record is deleted, including from search, while the conversation entry and its Claude Code
   session (if any) remain; the board says that Claude Code's own history is unaffected.
7. **Given** the owner, **When** they set a project's retention (age and message count), **Then**
   records beyond it are removed and no longer found by search.
8. **Given** a conversation, **When** the user opens its activity timeline, **Then** they see its
   observed lifecycle (started, turns, waits, resumed, branched, stopped) with source and time,
   and never tool input, output or transcript content.

---

### User Story 5 — Plan first, then build, across repos (Priority: P2)

Before a change that spans the API, the web app and the infra repo, the user starts a **plan
conversation** with the lead. The lead asks each affected member to investigate in its own plan
conversation and returns one cross-repo plan: what changes where, in which order, the risks and
the open questions. The user reviews it, marks it reviewed, and then starts the implementation
conversations.

**Why this priority**: The maintainer asked for plan mode. It turns the lead from a relay into an
architect, but it depends on US2 (starting conversations in a mode).

**Independent Test**: Start a member conversation in plan mode and confirm the board shows the
mode the session reports; start a lead plan conversation with two members and confirm the lead's
final reply (the plan) is in the lead's record and can be marked reviewed.

**Acceptance Scenarios**:

1. **Given** "New conversation", **When** the user picks "Plan first", **Then** the session starts
   in Claude Code's plan mode, and the board shows the mode the session itself reports (never
   assumed), changing the badge when the session reports another mode.
2. **Given** the user starts a lead plan conversation and names the members to involve,
   **When** it starts, **Then** Rubban also starts a plan conversation for each named member
   (each in its own folder with its own rules), linked to the lead's conversation, and the lead
   coordinates them through native messaging. Rubban starts conversations only at the user's
   request, never because a session or message asked.
3. **Given** the lead returns its plan as a final reply, **When** the user opens it, **Then** it
   is shown in the lead's record with a "Plan" label, and the user can mark that exact reply
   "Reviewed", recorded with who and when; a later plan reply needs its own review.
4. **Given** a plan waiting for approval inside a session, **When** the user looks at the board,
   **Then** the conversation shows as waiting on the user and the approval happens in the real
   session (the board never approves a plan or switches a mode on the user's behalf).
5. **Given** a reviewed plan, **When** the user chooses "Start implementation", **Then** the board
   offers to start normal conversations for the plan's members, with the plan reply attached as
   the first message the user sends, which they can edit before sending.
6. **Given** a lead plan conversation writes its plan document, **When** the user opens that
   conversation, **Then** the latest plan document is shown labelled as a plan, with its time,
   the real session one action away, and the same "Reviewed" mark as a plan reply; earlier
   versions of the document are kept within the conversation's retention. (A member plan
   conversation's document stays in Claude Code's own plans folder, because Claude Code only
   accepts a plans folder inside the member's repo; its plan is reviewed through its final reply.
   Measured 2026-10-20, research S3.)

---

### User Story 6 — Project brief: shared instructions and reference material (Priority: P2)

Each project gets a **brief**: what the product is, its vocabulary, its conventions across repos,
and a few reference documents. The lead always reads it. For each member the user ticks whether
that member's conversations get it too. The board shows, per conversation, which brief revision
it was started with.

**Why this priority**: "Not much context" was the maintainer's complaint. ChatGPT and Claude
projects show that scoped instructions are the most-used project feature. It needs US2 so new
conversations pick it up.

**Independent Test**: Write a brief, tick it for one of two members, start a conversation with
each, and confirm only the ticked member's session was given the brief and that `rub status` and
the board say so.

**Acceptance Scenarios**:

1. **Given** a project, **When** the owner edits its brief (instructions text and reference
   documents) on the board or with the CLI, **Then** it is saved in Rubban's own config, never
   inside a member or the source repository, and gets a new revision number.
2. **Given** a member with the brief ticked, **When** a new conversation starts, **Then** the
   session is given the brief's instructions and access to its reference documents, and the
   conversation records the brief revision it started with.
3. **Given** a member with the brief not ticked, **When** a conversation starts, **Then** it gets
   nothing from the brief, and no member ever receives another member's rules.
4. **Given** a conversation started with brief revision 3 and the brief is now at revision 5,
   **When** the user opens it, **Then** the board shows "started with an older brief" and explains
   that resuming may keep the older instructions until the session compacts its context.
5. **Given** `rub status` with the context option, **When** run, **Then** it lists for each
   member the brief choice next to the inherited-instruction choices from 001.

---

### User Story 7 — Spaces: group projects (Priority: P3)

The user groups projects into spaces — "Personal", "Client work", "Open source" — and filters
the board, Home and search by space. A project belongs to at most one space.

**Why this priority**: Useful once there are many projects; pure organisation, so it can come
after the projects themselves work.

**Independent Test**: Create two spaces, move projects into them, and confirm the switcher, Home
and search filter by space, and that nothing about any session changes.

**Acceptance Scenarios**:

1. **Given** the board, **When** the owner creates, renames or deletes a space, or moves a
   project into or out of one, **Then** the switcher groups projects by space (unassigned
   projects last), and deleting a space never deletes its projects.
2. **Given** a space filter, **When** the user views Home or searches, **Then** only that space's
   projects are shown, and "Needs you" counts are per space.
3. **Given** two projects in one space, **When** their sessions run, **Then** they share nothing:
   no brief, no record, no messaging beyond what each lead does today.

---

### User Story 8 — Parallel conversations in separate working copies (Priority: P3)

For a big change the user wants two conversations in the same repo at once — one fixing a bug,
one trying a refactor — without them overwriting each other. Claude Code can start a session in
its own working copy of the repo. Rubban offers that per member, only after the user turns on a
recorded opt-in for that member (Constitution II, v1.5.0).

**Why this priority**: High value for heavy users, but it is the only story that makes anything
write inside a member folder, so it comes last and stays behind its own opt-in.

**Independent Test**: With the opt-in on for one member, start two conversations in separate
working copies and confirm both run, each bound to its own copy, and that the member's main
folder has no running conversation conflict.

**Acceptance Scenarios**:

1. **Given** a member without the opt-in, **When** the user starts a second conversation, **Then**
   the separate-copy option is not offered (US2 scenario 2 applies).
2. **Given** a member with the opt-in, **When** the user starts a conversation "in its own copy",
   **Then** the board shows, before starting, exactly where the copy will be created and that
   Claude Code creates it, and the conversation lists its copy.
3. **Given** a conversation in its own copy, **When** it is stopped or archived, **Then** Rubban
   never deletes, merges or cleans the copy itself; the board tells the user it is theirs to keep
   or remove.

---

### Edge Cases

- **Claude Code no longer has the conversation** (cleaned up after its own retention, or the
  binding was never observed): Resume is not offered; the record remains; the reason is shown.
  Resumability is shown as unknown when Rubban cannot tell.
- **Resume or branch fails to start** (folder missing, version too old, trust dialog): the
  conversation stays stopped, the failure and its cause are shown, nothing is retried silently.
- **Two board users start a conversation in the same folder at the same moment**: exactly one
  succeeds; the other is told which conversation now holds the folder.
- **A session started outside Rubban** is working in a member's folder: the board warns that it
  sees another session there (when Claude Code reports it) but does not claim a lock it cannot
  enforce.
- **A conversation's session ends on its own** (crash, `/exit`, machine sleep): it becomes stopped
  with the observed reason; it is never shown as running from old data (Constitution V).
- **The user uses `/clear` inside a session**: Claude Code starts a new conversation in the same
  session; Rubban starts a new conversation entry linked to the previous one, rather than mixing
  two conversations in one record.
- **Project config changes while running** (member removed, path changed): running conversations
  continue until stopped; new conversations use the new config; removed members' history stays
  under "Former members".
- **Retention removes messages that a search result points to**: the result disappears; a link
  to a removed message opens the conversation with the "removed by retention" notice.
- **A project's lead is not running**: lead conversations are listed as stopped; "needs you"
  counts still come from members.
- **Very large histories** (thousands of conversations): lists are paged by date group and stay
  responsive (SC-004).
- **Clock or time-zone changes**: date groups follow the viewer's current time zone; stored times
  stay UTC.
- **RTL and mixed text in titles and search**: titles and excerpts keep paths, commands and names
  as isolated left-to-right islands; search matches Arabic text as typed, without normalising it
  away (no reshaping or transliteration).
- **A space or project is deleted while a conversation from it is open**: the open view says so
  and returns to Home.

## Requirements *(mandatory)*

### Functional Requirements

#### Conversations and history (US1)

- **FR-001**: Rubban MUST keep each conversation as a durable entry with a stable identity that
  does not depend on member names, session names or process lifetimes.
- **FR-002**: Each conversation MUST record its project, member (or lead), title, created time,
  last-activity time, state (running, stopped, archived), mode at start, origin (new, resumed,
  branched from another conversation, migrated) and the Claude Code session it is bound to, when
  that binding was observed.
- **FR-003**: Each conversation's record MUST keep only the user's board messages and the
  session's final reply per turn from that session's own verified launch (Constitution VI). It
  MUST NOT keep tool input or output, transcripts, or another session's text; a reply is attributed
  by the Claude session that produced it, so a late reply from before a `/clear` never enters the
  conversation that followed.
- **FR-004**: Conversation lists MUST group by Today, Yesterday, Previous 7 days, Previous 30 days
  and then by month, computed in the viewer's time zone with locale-correct names, and list
  running and pinned conversations first.
- **FR-005**: Conversations of members that were renamed or removed MUST remain listed (removed
  ones under "Former members") until the user archives or clears them.
- **FR-006**: Retention MUST be a per-project setting with an age limit and a per-conversation
  message limit (defaults: 365 days, 2,000 messages), applied on write, on read and by a periodic
  sweep, and the board MUST say when a record was shortened by it. The owner MUST be able to change
  it from the board and the CLI.
- **FR-007**: On first start after upgrade, Rubban MUST turn each existing 001 thread into one
  conversation with its retained messages, marked as migrated, without inventing missing data.
- **FR-008**: When a session reports a new conversation within the same session (for example after
  `/clear`), Rubban MUST start a new conversation entry linked to the previous one.

#### Starting, resuming, branching, stopping (US2)

- **FR-010**: A signed-in user MUST be able to start a new conversation with any member or the lead
  of a running or stopped project, choosing the start mode (normal or plan first).
- **FR-011**: A new conversation MUST start exactly like a 001 member or lead session: the member's
  own folder and rules, the inherited-instruction choices, Rubban's launch settings and hooks, no
  permission bypass (Constitution III, IV).
- **FR-012**: At most one running conversation MAY use a given folder at a time, across all
  projects. A request that would break this MUST be refused with the conversation that holds the
  folder, and an offer to stop it after confirmation.
- **FR-013**: A stopped conversation MUST offer "Resume" only when Rubban has a bound Claude Code
  session for it, the installed Claude Code supports resuming, and Claude Code's stored conversation
  is present (a non-empty file at its documented place, checked without reading it). This is shown
  as "available", not as a guarantee; otherwise the board MUST show why it cannot be resumed, or
  that this is unknown. A resume that fails MUST be shown as failed with its cause, and Resume is
  then no longer offered.
- **FR-013a**: Where Resume is not offered, the board MUST offer "Start a related conversation": a
  new conversation with the same member, linked to the old one, carrying nothing over but the
  link.
- **FR-014**: Resume MUST restart the same Claude Code conversation in the conversation's folder,
  re-applying Rubban's launch settings, and MUST continue the same record.
- **FR-015**: "Branch" MUST create a new conversation from an existing one through Claude Code's
  own fork, linked to its origin, leaving the origin's identity and record unchanged.
- **FR-016**: "Stop" MUST end a conversation's session only after confirmation and MUST leave the
  conversation and its record in place.
- **FR-017**: Starting, resuming, branching and stopping MUST each be recorded with who, when,
  which conversation and the outcome, and MUST be available from the CLI with the same rules.
- **FR-018**: The owner MUST be able to turn off starting conversations from the board (CLI only),
  per project. Default: on, consistent with D-11 (all signed-in users have full access). When off,
  every board action that would launch a session (new, resume, branch, related, project start,
  implementation, lead plan with members) MUST be refused the same way.
- **FR-019**: Launch presets (P2): the owner MAY save named start settings per project (mode,
  model, brief on/off, side windows), shown in full before a conversation starts with one. A
  preset MUST NOT be able to include a permission bypass.

#### Several projects at once (US3)

- **FR-020**: Several projects MUST be able to run at the same time on one host, served by one
  Rubban service and one board address.
- **FR-021**: Starting, stopping or switching the viewed project MUST NOT affect another project's
  sessions, records or connections.
- **FR-022**: The board MUST offer Home: every project with its state, its count of conversations
  needing the user, and its most recent activity, plus a combined "Needs you" list across
  projects.
- **FR-023**: Live updates (state, needs-you, new replies) MUST reach Home and the project switcher
  within the 001 live-update limit, regardless of which project is in view.
- **FR-024**: A project MUST be startable and stoppable from Home after confirmation, and from the
  CLI.
- **FR-025**: The CLI MUST list every project and its state, and every conversation of a project
  (with filters), in human and machine-readable form.

#### Search and organisation (US4)

- **FR-030**: Users MUST be able to search conversation titles and retained records across all
  projects, filtered by space, project, member, date range and author.
- **FR-031**: Search results MUST state their scope (titles and Rubban's records only) and MUST
  stop finding text as soon as it is cleared or removed by retention.
- **FR-032**: A conversation MUST be titled from the first line of the user's first message until
  a user renames it. Rubban MUST NOT generate titles with a model.
- **FR-033**: Users MUST be able to rename, archive and unarchive conversations (shared) and pin
  and unpin them (per user).
- **FR-034**: Archiving a running conversation MUST require stopping it first, with confirmation.
- **FR-035**: Users MUST be able to clear one conversation's record, after confirmation; the board
  MUST say that Claude Code's own history is not affected.
- **FR-036**: Each conversation MUST offer an activity timeline of observed lifecycle events with
  source and time, never content.
- **FR-037**: The board MUST offer a keyboard command palette (search, switch project, new
  conversation, open needs-you), with every palette action also reachable by touch.

#### Plan mode (US5)

- **FR-040**: A conversation MAY start in Claude Code's plan mode; the board MUST show the
  permission mode the session itself reports and its age, never an assumed one.
- **FR-041**: When the user starts a lead plan conversation naming members, Rubban MUST start a
  plan conversation for each named member, linked to the lead's conversation. Rubban MUST NOT
  start, resume or stop a conversation because a session, hook or message asked; only a user's
  board or CLI action does.
- **FR-042**: A user MUST be able to mark one specific final reply as "Reviewed plan", recorded
  with who and when; a newer reply MUST NOT inherit the mark.
- **FR-043**: Approving a plan or switching a session's mode MUST happen only in the real session;
  the board MUST NOT do either (Constitution IV).
- **FR-044**: From a reviewed plan, the board MUST offer to start normal conversations for the
  members the user picks, pre-filling (not sending) the first message with the plan text. When a
  member's plan conversation still holds its folder, the board MUST list it and, after one
  confirmation, stop it (keeping its record, plans and reviews) before starting the normal one,
  reporting each member's outcome separately.
- **FR-045**: A lead plan conversation's plan documents MUST be written to a Rubban-owned plans
  folder (never a member folder), kept as versions of that conversation, and the board MUST show the
  latest one labelled as a plan, with its time and the "Reviewed" mark of FR-042. Plan versions
  expire by the project's age limit even when no new message arrives, are capped in number, and
  are removed by the conversation's clear action (Constitution VI, the plan exception). Rubban MUST
  NOT keep any other tool input or output.

#### Project brief (US6)

- **FR-050**: Each project MUST have an optional brief (instructions text and reference documents)
  stored in Rubban's own config, never in a member or the source repository, with a revision
  number that increases on each change.
- **FR-051**: The lead MUST receive its project's brief. A member MUST receive it only when the
  user has ticked the brief for that member; the tick is recorded in config and shown in
  `rub status` and on the board.
- **FR-052**: Each conversation MUST record, unchangeably, the brief revision it started with, and
  each launch the revision it was given. The board MUST show when a newer revision exists, with a
  plain explanation that a resumed conversation may keep following its first instructions until it
  compacts, and MUST NOT claim which instructions are in effect.
- **FR-053**: Giving the brief to a session MUST NOT write into the member's folder, merge another
  member's rules, or change the user's global Claude Code config (Constitution II, III).

#### Spaces (US7)

- **FR-060**: The owner MUST be able to create, rename and delete spaces and assign each project
  to at most one space. Deleting a space MUST NOT delete projects.
- **FR-061**: The project switcher, Home and search MUST group and filter by space.
- **FR-062**: Spaces MUST NOT share briefs, records, or messaging between their projects.

#### Separate working copies (US8)

- **FR-070**: Separate working copies MUST be offered only for members whose opt-in is on, recorded
  in config, and shown on the board and in `rub status`.
- **FR-071**: Before the first conversation in a separate copy starts, the board and CLI MUST show
  where Claude Code will create the copy and that it is created inside the member's folder.
- **FR-072**: Rubban itself MUST NOT run git operations or create, delete, merge or clean any
  working copy; it only asks Claude Code to start a session in one (Constitution II). Stopping or
  archiving such a conversation MUST tell the user the copy is theirs to keep or remove.
- **FR-073**: The one-conversation-per-folder rule (FR-012) MUST treat each separate copy as its
  own folder.

#### Cross-cutting

- **FR-080**: Every new view MUST meet 001's board rules: sign-in required, every locale with key
  parity and RTL layout, phone through desktop, WCAG 2.1 AA, state never by colour alone
  (Constitution VIII, XI, XII).
- **FR-081**: Every state the board shows about a conversation (running, stopped, resumable, mode,
  brief revision) MUST carry its source and age, and unknown MUST be shown as unknown
  (Constitution V).
- **FR-082**: Conversation records, search data, briefs and space definitions MUST live only in
  Rubban's owner-only config and state folders (Constitution X).
- **FR-083**: Every Claude Code capability 002 relies on (resume by id, fork, plan mode, giving
  extra instructions and folders at launch, listing live sessions) MUST have its minimum version
  recorded and checked; if the installed version lacks one, that action MUST be refused clearly,
  not attempted (Constitution VII).

#### Follow-ups added after delivery (maintainer, 2026-10-20)

- **FR-084** (D-27): Sessions MUST start without Claude Code's Remote Control unless the owner chose
  it: for one launch, else per member or the lead, else per project (unset follows the project),
  with an optional session title for that launch. A running session's Remote Control state MUST
  come only from what Claude Code itself reports to the session's verified hooks (the connection
  id in their environment, research F-rc): on or off as the latest such hook said, with that hook
  and its time, unknown before any hook, and "requested" after the board asked for a change until
  a later hook answers (Constitution V). A hook without the id MUST be read as "off" only on a
  Claude Code version measured to send it; otherwise the state stays unknown (Constitution VII).
  Rubban MUST start every session without an inherited
  Remote Control id. Contracts: `service-api.md` (Remote Control), `hook-ingest.md`, `cli.md`;
  research F-rc.
- **FR-085**: Owners and members who may type into sessions MAY interrupt a working session's turn
  from the board with one Escape, sent only while the session's own working line is on screen, no
  permission request is pending and no dialog or numbered choice is showing, and never twice
  within the cooldown (Constitution IV). It is off whenever writing from the board is off. When
  Rubban sees the turn stopped, the turn MUST end on the card (no Stop hook follows an interrupt). Contract: `service-api.md`
  (Cards: interrupt); research F-esc.
- **FR-086**: The board MUST say whom a running turn or a reply answers (the user on the board, the
  session's own terminal, the lead, another member, or another session Rubban cannot name:
  `other`), from the turn's recorded origin, never its text (Constitution VI). Contract:
  `service-api.md` (`turn_from`).

### Key Entities

- **Space**: name, order, member projects. Organisation only.
- **Project (workspace)**: 001 workspace plus space, brief, retention setting, presets, and the
  "start from board" switch.
- **Brief**: project, instructions text, reference documents, revision, updated by/at.
- **Member**: 001 member plus "receives brief" choice and (if US8 is accepted) the separate-copy
  opt-in.
- **Conversation**: id, project, member or lead, title, state, start mode, origin and link
  (resumed / branched from / plan of / continued after clear / migrated), bound Claude Code session
  and when it was observed, brief revision at start, created and last-activity times.
- **Launch**: 001 launch record, now belonging to a conversation (a conversation can have many
  launches over its life: start, resumes).
- **Record entry**: 001 thread message, now belonging to a conversation.
- **Pin**: user, conversation.
- **Plan review**: conversation, reply, reviewer, time.
- **Lifecycle event**: conversation, kind, source, time (from 001 observations and the new
  start/resume/branch/stop/archive actions).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A user finds a three-week-old conversation by browsing date groups or searching a
  word from it in under 15 seconds, in 9 of 10 attempts.
- **SC-002**: Resuming an eligible conversation takes at most two actions, and the session shows as
  running within 10 seconds.
- **SC-003**: After a Rubban restart and a member rename, 100% of conversations and their retained
  records are still listed.
- **SC-004**: With 20 projects, 200 members and 5,000 conversations, the conversation list and Home
  open in under 1 second and search over 50,000 retained messages returns in under 1 second on the
  maintainer's machine.
- **SC-005**: A "needs you" event in a project not in view appears on Home within 2 seconds at the
  95th percentile (the 001 live-update target).
- **SC-006**: In a fault test of 100 concurrent start requests on the same folder, zero cases end
  with two running conversations in that folder.
- **SC-007**: Zero conversations are offered Resume across a test set of never-bound, expired,
  deleted, empty, directory-valued and unreadable cases, and every failed resume in a fault test
  ends shown as failed, never as running.
- **SC-008**: Zero files are written inside member folders by any 002 action (brief, presets,
  history, spaces), verified by the 001 safety test extended to the new actions (US8, if accepted,
  is measured separately against its own opt-in).
- **SC-009**: Every new board string exists in every active locale; the Arabic board passes the
  same RTL and accessibility checks as 001 for every new view.
- **SC-010**: In a hallway test, the maintainer can start a plan conversation across three members
  and turn the reviewed plan into implementation conversations without leaving the board or
  reading documentation.

## Assumptions

- The maintainer's machine remains the single host (macOS, Apple silicon); several projects run on
  it, not across machines.
- Claude Code keeps conversations it can resume for its own retention period (by default about a
  month, set by the user); Rubban's record can outlive it, which is why resumability is checked,
  not assumed. (Platform facts: docs/research.md, to be re-measured in the plan.)
- The installed Claude Code (2.1.304, measured 2026-10-19) offers resume by session id or name,
  fork on resume, a fixed session id at start, plan mode at start, extra instructions and extra
  folders at start, separate working copies, and a documented listing of live sessions. Exact
  flags and minimum versions are a plan concern (FR-083).
- Resumed sessions restore the conversation and its mode but not every launch setting, so Rubban
  re-applies its own settings on each launch (measured by the Fable research, to be confirmed in
  the plan's spike).
- "Project" is the user-facing word; "workspace" stays the config and CLI term for compatibility.
- All signed-in users keep full access (D-11); roles are still out of scope.
- Retention default (365 days / 2,000 messages per conversation) is a decision change from D-19,
  not a constitution amendment.

## Out of Scope / Later Features

- **Memory**: no automatic extraction of facts from conversations and no model-written summaries;
  the brief is user-written (Constitution I, VI).
- **Scheduled or recurring prompts** (ChatGPT tasks, Claude desktop scheduled tasks): unattended
  sending is a later feature with its own safety review.
- **Push notifications** to phones through vendor push services (Constitution VIII); 002 keeps
  in-board attention, badges and the installable board.
- Reading or importing Claude Code transcripts, or listing past sessions Rubban did not start.
- Usage and cost figures (no documented, permitted source).
- Answering plan approvals from the board.
- Rubban creating, cleaning or merging working copies itself.
- Roles, per-project access, SSO; several hosts; cloud sync.
- Model-generated titles.
