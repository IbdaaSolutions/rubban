# Feature Specification: Follow and use the agents' work from the board

**Feature Branch**: `006-session-actions` (shared branch; US3–US5 only, 2026-10-21)

**Created**: 2026-10-20

**Status**: Partly active: US3–US5 clarified and planned 2026-10-21. US1 and US2 parked until the
maintainer approves the Principle VI amendment and the D-26 change.

**Input**: Maintainer, 2026-10-20, using 002 on a real workspace: "I want to be able to have
multiple different conversations with the lead … all AI desktop apps allow many sessions with
the same agents even on the same folders"; "nothing shows in the conversation here, but in reality
the session … is doing stuff"; "The video link is text in here, unusable … should be possible to
click the video to open it natively on the OS or inside the same browser window".

## Context

002 gave each agent a thread holding the user's board messages and the agent's final reply per
turn (Constitution VI, the conversation exception). On a real workspace that proved too thin:

- Work the lead hands to a member is invisible on the member's thread until the member finishes.
  The thread says "No messages yet" while the agent is busy for minutes.
- A reply that names a file the agent made (a video, an image, a report) is plain text. Nothing
  can be opened from the board.
- Replies are Markdown, but the board shows the raw marks (`**`, backticks).
- Only one lead conversation can run at a time: decision D-26 allows one running conversation
  per folder, and the lead's Rubban-owned folder is included. Desktop AI apps allow many.

Already delivered on the 002 branch, and not repeated here:

- an Interrupt button (Escape, refused while a permission request is pending);
- an "Open in Claude app" link (the session's Remote Control address);
- who a working agent is answering ("Working on a request from the lead", "… your message"), and
  replies labelled with their sender ("Reply to the lead"), from the turn origin already recorded.
  The request text itself is this spec's US1;
- the live terminal over the board, behind `[terminal] enabled`.

Vocabulary is that of 001 to 003. New here:

- **Handoff**: one message one session sent another through Claude Code's native messaging, as
  that session's own hook reported it.
- **Progress**: the names of the tools a working session has run in its current turn, and how
  many. Never their input or output.
- **File reference**: a path in a reply that resolves to an existing file inside the replying
  member's own folder.

## Constitution and decisions affected

User Stories 1 and 2 are not possible under constitution v1.5.0 and D-26 as written. They need
the amendments below, approved by the maintainer **before** planning. Each story says whether it
depends on one.

| Story | Rule today | Change needed |
|-------|------------|---------------|
| US2 Several lead conversations | D-26: at most one running conversation per folder, the lead's included | D-26 amended: the lead's Rubban-owned folder is exempt, up to a limit. Members keep the rule |
| US1 Handoffs in the member's thread | VI: "MUST NOT show or keep … one session's text in another's thread" | VI gains a **handoff exception**: the text a session received from another, from the receiver's own secret-verified prompt hook, shown in the receiver's thread, labelled with the sender |
| US3 Progress | VI forbids tool input and output, not names. The card already shows the hook event | None expected. Confirm at clarify |
| US4 Files in replies | VI covers threads, not files. II allows reads | None expected. VIII applies to the new file route |
| US5 Markdown | XI: conversation text is never reshaped or reordered | None expected: rendering marks changes no characters. Confirm at clarify |

## Clarifications

### Session 2026-10-21

The maintainer delegated clarify answers to Codex for this overnight run, after noting that the
board "still shows raw markdown". Each answer below was Codex's choice among proposed options.

- Q: Scope now? → A: Deliver US3 (progress), US4 (files) and US5 (Markdown) on the shared branch.
  US1 (handoffs) and US2 (several lead conversations) stay parked. They need the Principle VI
  amendment and the D-26 change, which only the maintainer can approve.
- Q: Markdown renderer? → A: `react-markdown` with `remark-gfm`. It renders React elements, never
  `innerHTML`; raw HTML is not rendered; links are restricted to http, https and mailto. Versions
  are checked at plan time, and licences are recorded.
- Q: Which text is rendered as Markdown? → A: Agent replies only. The owner's own messages stay
  plain text, exactly as typed.
- Q: How are file references found and served? → A: Detected when a reply is shown, never
  stored. They come from path-like tokens (absolute, or relative to the member folder, inside
  backticks too) that are existing regular files inside the replying member's folder or its separate
  copy. Links below the folder are refused, not followed (plan research P5.1, a narrower and
  safer rule than "after following links"). One signed-in route re-checks on every request and
  supports Range, with CSP, nosniff and no-store. Only video, audio, raster images, PDF and
  plain text are served inline, with text previews capped at 1 MB. Everything else downloads.
- Q: Open on this computer? → A: Included. It is offered and accepted only when the request's
  peer is loopback (never from a forwarded header). It runs macOS `open` with the path as one
  argument, with no shell, after the same checks.
- Q: Where does progress come from? → A: The tool hook observations Rubban already stores (tool
  names only): the current tool, the count this turn and the turn's elapsed time. It is stale
  after the existing threshold, and shows on the thread, the rail row and the deck tile. Nothing
  new is stored.
- Q: Where do files open? → A: In 005's context-pane viewer on wide screens, and in a full-screen
  sheet on phones, with Download and Open in a new tab.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - See what a member was asked (Priority: P1)

**Parked — not in this delivery.** It needs the Principle VI handoff exception, which only the
maintainer can approve. Delivered here: US3–US5.

The lead sends a media member a request. The member's thread shows it at once, labelled
**From the lead** (or the sending member's name), with the time. When the member replies, the
reply sits under it. The lead's thread shows a link to the member's thread. Handoffs between two
members show the same way in both threads.

**Why this priority**: a member busy for ten minutes on work nobody can see on the board is the
complaint that started this spec.

**Independent Test**: with the fake agent, the lead sends a member a message. Before the member
replies, its thread shows the handoff labelled with the lead. After the reply, both appear in
order. The database holds only the handoff text and the reply.

**Acceptance Scenarios**:

1. **Given** the lead sends a member a message, **When** the member's thread is open, **Then**
   the handoff appears within 2 seconds, labelled with its sender and marked as sent by another
   session, not by the user.
2. **Given** a handoff whose sender cannot be proven (no secret-verified launch), **When** it
   arrives, **Then** it is not shown.
3. **Given** a thread is cleared or its retention ends, **When** that happens, **Then** its
   handoffs go with it.
4. **Given** a handoff longer than the reply limit, **When** it is shown, **Then** it is cut
   and marked as cut, like a reply.

---

### User Story 2 - Several conversations with the lead (Priority: P1)

**Parked — not in this delivery.** It needs the D-26 change, which only the maintainer can
approve. Delivered here: US3–US5. **Delivered later by 011** (conversations as tickets, D-29 and
D-30): each conversation has its own lead thread, several can run at once.

The owner starts a second lead conversation from **New conversation** while the first is still
running. The sidebar shows the lead's running conversations under Lead, each with its title.
Sending to the lead goes to the conversation that is open. A handoff from the lead says which
lead conversation sent it. Members are unchanged: one running conversation per folder. Starting
a second one on a busy member still offers a separate copy (Claude Code's worktree) or switching.

**Why this priority**: separate lines of work (a video, a bug, a release) need separate lead
conversations. Today starting one means stopping the other.

**Independent Test**: start two lead conversations. Each sends a different member a request.
Each member's thread names the lead conversation that sent its handoff. Stopping one leaves the
other running.

**Acceptance Scenarios**:

1. **Given** a lead conversation is running, **When** the owner starts another, **Then** both
   run and both appear under Lead.
2. **Given** the limit of running lead conversations (default 3) is reached, **When** the owner
   starts another, **Then** it is refused, and the refusal names the running ones.
3. **Given** two lead conversations hand work to the same member, **When** the second handoff
   arrives while the member is working, **Then** the member's thread shows both handoffs with
   their senders. Claude Code's own messaging decides the order of delivery. Rubban does not
   queue or merge them.
4. **Given** a member conversation is running, **When** the owner starts another on that member
   without a separate copy, **Then** it is refused as today, and the refusal offers a separate
   copy or a switch (stop the running one, then start or resume the chosen one).

---

### User Story 3 - Progress while an agent works (Priority: P2)

While an agent works, its thread and card show live progress: the tool now running, and how many
tools this turn has run. For example: "Last: Bash · 7 tools · 3 min" (the board's progress line;
it names the last observed tool and does not claim it is still running, research P5.5). It clears
when the turn ends. Nothing about progress is kept after the turn.

**Why this priority**: it answers "is it stuck?" without opening the terminal.

**Independent Test**: the fake agent runs five tools. The thread shows each tool name in turn
and a count of 5. After Stop, the progress line is gone, and the database holds no tool names
for that turn beyond the observations it already kept.

**Acceptance Scenarios**:

1. **Given** a working agent, **When** a tool starts, **Then** the progress line shows its name
   and the updated count within 2 seconds.
2. **Given** no event for longer than the stale threshold, **When** the thread is open, **Then**
   progress is shown as stale with its age, never as still running (Principle V).
3. **Given** an MCP tool name, **When** it is shown, **Then** it is shown as reported,
   direction-isolated and untranslated.

---

### User Story 4 - Open files an agent made (Priority: P2)

A reply that names `content/2026-10-20-reel/final.mp4` shows that path as a file chip. Tapping
it opens a side panel (a sheet on a phone) that plays the video. Images, audio and PDF open the
same way, except a PDF, which opens in a new browser tab. Text files open as read-only text. Anything else offers a download. When the board is
opened on the same machine, an **Open on this computer** button opens the file in the operating
system's own application.

**Why this priority**: agents make media and documents. Today the owner copies a path into
Finder.

**Independent Test**: the fake agent replies naming a video inside its folder, a file outside it,
a symbolic link pointing outside it, and a path that does not exist. Only the first becomes a
chip. It plays at phone width. A direct request for the other three is refused, and the response
names none of their paths.

**Acceptance Scenarios**:

1. **Given** a reply naming an existing file inside the member's folder, **When** the thread is
   shown, **Then** the path is a chip with the file's type and size.
2. **Given** a path outside the member's folder after resolving links, or one that does not
   exist, **When** the thread is shown, **Then** it stays plain text, and the file route refuses
   it.
3. **Given** an HTML or SVG file, **When** the owner opens it, **Then** it is shown as text or
   downloaded, never rendered inside the board's page.
4. **Given** a browser that reached the board over a private address rather than loopback,
   **When** the panel opens, **Then** **Open on this computer** is not offered.
5. **Given** a user without read access to that project, **When** they request the file route,
   **Then** they are refused.

---

### User Story 5 - Replies read as written (Priority: P3)

Replies show their Markdown as formatting: headings, lists, emphasis, code, quotes, tables and
links. Links open in a new tab. Raw HTML in a reply is shown as text. Code blocks and paths stay
left-to-right inside right-to-left text.

**Why this priority**: every reply today shows `**` and backticks.

**Independent Test**: a reply with each Markdown element, a `<script>` tag and Arabic text
renders correctly in both locales at phone width, the script stays inert text, and copying the
reply gives back exactly the original characters.

**Acceptance Scenarios**:

1. **Given** a reply with raw HTML, **When** it is shown, **Then** the HTML is text and nothing
   runs.
2. **Given** a link with a `javascript:` or `data:` address, **When** it is shown, **Then** it is
   not a link.
3. **Given** an Arabic reply with English code inside it, **When** it is shown, **Then** each
   paragraph takes its own direction, and code stays left-to-right.

---

### Edge Cases

- A handoff arrives for a member whose thread belongs to an older conversation: it goes to the
  conversation the receiving session belongs to.
- Two lead conversations name the same member at the same moment: both handoffs are shown.
  Rubban never decides which one wins.
- A lead conversation is stopped while a member is still working on its request: the member's
  reply still appears in the member's thread, and in that lead conversation's record, marked as
  arriving after it stopped.
- A reply names a file that is later deleted or replaced: the chip says so when opened, and
  never shows a stale copy (nothing is cached).
- A very large file (several GB): streamed with range requests, never read into memory.
- A path with Arabic or other non-Latin characters, or spaces: found, and shown as written.
- A reply naming the same file twice: one chip.
- A member with a separate copy (worktree): files resolve inside that copy's folder.

## Requirements *(mandatory)*

### Functional Requirements

*FR-001 to FR-004 and FR-012 are **parked, not in this delivery** (they belong to US1 and US2).*

- **FR-001** (*parked*): A handoff MUST be taken only from the receiving session's own secret-verified
  `UserPromptSubmit` hook: the prompt Claude Code delivers there starts with the sender's marker,
  which 002 already resolves to the sending session (the marker names a socket path ending in
  the sender's process id, matched to its tmux pane; 002 research) and records as the turn's
  origin (`message:lead`, `message:<member>`), and carries the message text. Rubban MUST NOT send, route, reorder or rewrite messages between
  sessions. [NEEDS CLARIFICATION: re-measure on the installed Claude Code that the full message
  text, not just the marker, is in that prompt, and how the sender's lead conversation can be
  told apart when several run (US2).]
- **FR-002** (*parked*): Handoffs MUST be labelled as from another session, with the sender's name and its
  conversation's title. They follow the receiving thread's retention and clear action, and are
  never spooled to disk.
- **FR-003** (*parked*): Up to `lead.max_conversations` lead conversations (default 3, range 1 to 10) MAY run
  at once. Each MUST have its own session, its own record and its own Remote Control name. The
  one-per-folder rule MUST still apply to every member folder.
- **FR-004** (*parked*): Every lead conversation MUST be instructed (lead template) that other lead
  conversations may be working with the same members, and to say which one it is when it hands
  off work.
- **FR-005**: Progress MUST show only tool names, a count and elapsed time for the current turn.
  It is derived from hook events Rubban already receives. It MUST NOT show or keep tool input or
  output, and it is never kept past the turn.
- **FR-006**: File references MUST be found only in a reply's text. A file is offered only if it
  is an existing regular file inside the replying member's folder, reached without following any
  link below that folder (research P5.1),
  (or its separate copy).
- **FR-007**: The file route MUST require sign-in and read access to the project. It MUST re-check
  the path on every request, serve only what is read from disk at that moment, and support range
  requests. It MUST send a restrictive content-security policy and `nosniff`, and serve inline
  only video, audio, raster images, PDF and plain text. Everything else MUST be an attachment.
  Responses MUST NOT be cached by the browser.
- **FR-008**: **Open on this computer** MUST be offered and accepted only when the request comes
  from loopback. It MUST open the file with the operating system's default handler, with the path
  as one argument and no shell. It MUST apply FR-006's checks again.
- **FR-009**: Nothing in this feature writes under a member folder (Principle II).
- **FR-010**: Markdown MUST be rendered by a library with raw HTML disabled and link addresses
  restricted to http, https and mailto. The characters of the reply MUST be unchanged
  (Principle XI).
- **FR-011**: Every new string MUST be in every locale. Paths, tool names, commands and sizes are
  direction-isolated (Principle XI). Every new view works at phone width by touch (Principle XII).
- **FR-012** (*parked*): A non-owner MUST NOT start a lead conversation unless the project's settings allow
  them to start conversations (002 `board.start_conversations`).

### Key Entities

- **Handoff**: sender launch, receiving session, the receiving thread's conversation, text
  (limited like a reply), time. It lives in the state database with the thread.
- **Lead conversation**: a conversation of the lead with its own launch. Several may be running.
- **Progress**: in memory only, per running launch: current tool name, count, turn start.
- **File reference**: computed when a reply is shown. Never stored.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001** (*parked, with US1*): A handoff appears in the receiving thread within 2 seconds of being sent, in 20 out
  of 20 runs with the fake agent.
- **SC-002** (*parked, with US2*): Three lead conversations run at once and each hands work to a different member,
  with every handoff labelled with the right lead conversation.
- **SC-003**: Fifty crafted paths (traversal, links, encoded separators, absolute paths, other
  members' folders, device files) are all refused by the file route, and none is named in a
  response.
- **SC-004**: A 2 GB video starts playing on a phone within 3 seconds over the private network,
  with service memory growing by less than 50 MB.
- **SC-005**: An accessibility scan finds no issues on the thread with Markdown, file chips and the
  side panel, in both locales, at every width.

## Assumptions

- Claude Code's hooks report enough to prove who sent a handoff. If they do not (FR-001), US1
  shrinks to "the lead's thread links to the member it messaged", and the spec returns to clarify.
- The owner reaches the board over loopback or a private address with sign-in (Principle VIII).
- Members' separate copies (002) stay Claude Code's own worktrees.

## Out of Scope

- Rubban routing, queuing or rewriting messages between sessions.
- Showing tool input or output, transcripts or thinking.
- Editing, moving or deleting files from the board.
- Previews for formats browsers cannot play (no server-side transcoding).
- Streaming a reply as it is written. Claude Code's hooks report only the final reply; the text as
  it streams exists only in the session's transcript, which Rubban must not read (Principle VI)
  and whose format is undocumented (Principle VII). Live progress (US3), the terminal and the
  Claude app cover "what is it doing now". Revisit if Claude Code documents a streaming hook.
- The board's overall layout (thread width, use of wide screens): being explored separately from
  design proposals; it may become its own spec.
- Several running conversations on the same member folder without a separate copy.
