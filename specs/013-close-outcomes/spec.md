# Feature Specification: Say how a conversation ended

**Feature Branch**: `013-close-outcomes`

**Created**: 2026-10-30

**Status**: Draft

**Input**: Maintainer, 2026-10-30 (on the Close dialog of a finished conversation):

> 'close' action cannot properly say the conversation state on its own, as in
> resolved/cancelled/autoclosed-due-to-no-activity etc etc . Suggestions ?

Then, on the proposal (one closed state plus an outcome: Done, Dropped, Replaced by…; an outcome
the session may suggest but never sets; an opt-in auto-close for inactivity): "yes let's do this".

## Context

A conversation (a ticket, 011) is open, closed or archived. Closing it stops its running threads
after one confirmation and keeps their records (011 FR-040); reopening starts nothing unless the
user asks to resume. A closed conversation says nothing about **why** it was closed: finished work,
abandoned work and work that moved to another conversation all look the same in the list, in
history and in search, so the user cannot tell later which conversations delivered and which did
not, and nothing closes conversations that were simply left. The Lead often knows the work is done
("We're done. Everything you asked for is published"), but that knowledge stays in the reply.

This feature adds an **outcome** to closing, lets a session **suggest** one, and adds an opt-in
**auto-close** for conversations left without activity. It changes no other part of the ticket
lifecycle.

## Clarifications

### Session 2026-10-30

The maintainer gave full autonomy ("from start to finish … full autonomy"); each answer below is
the recommended option, recorded so it can be revisited.

- Q: Is an outcome required when closing from the board? → A: Yes. Nothing is chosen in advance
  unless a session suggested an outcome; the CLI and older clients may still close without one
  ("Not recorded").
- Q: Which sessions may suggest an outcome? → A: The Lead only, through a `rub` command it is told
  about in its conversation instructions, the same way it asks for agents today. Member sessions
  are not given the command.
- Q: Where is the outcome shown and filtered? → A: Wherever a conversation's closed state is shown
  today: the conversation's own heading, the "All conversations" list and `rub ticket show` /
  `list`; filtering in "All conversations" and `rub ticket list`. Search and ⌘K are out of scope
  for now.
- Q: How often is auto-close applied? → A: Within 15 minutes while Rubban runs, and at start for
  conversations that became eligible while it was not.
- Q: How long may the note be? → A: 500 characters.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Close with an outcome (Priority: P1)

The user closes a conversation and says how it ended: **Done**, **Dropped**, or **Replaced by**
another conversation of the same project, with an optional short note. The list, the conversation
itself, history and search show the outcome; the user can filter by it and change it later.

**Why this priority**: It is the request itself. Without it every closed conversation looks alike.

**Independent Test**: Close one conversation as Done, one as Dropped with a note, and one as
Replaced by another; check each shows its outcome in the list and on the conversation,
that filtering by outcome finds each, that the replacing conversation names the one it replaced,
and that the outcome can be changed while closed.

**Acceptance Scenarios**:

1. **Given** an open conversation with running threads, **When** the user chooses Close, **Then**
   the one confirmation lists the threads that will stop (as today) and asks how it ended, with
   Done, Dropped and Replaced by as the choices and an optional note; nothing is chosen in advance
   unless a session suggested an outcome (Story 2), and Close stays unavailable until one is chosen.
2. **Given** the user chooses Replaced by, **When** they pick the replacing conversation, **Then**
   only other conversations of the same project are offered, found by ID or title; after closing,
   this conversation reads "Replaced by TA-9" and TA-9 reads "Replaces TA-8", each a link.
3. **Given** a closed conversation, **When** the user changes its outcome or note, **Then** the new
   one is shown everywhere at once and the change is kept in the conversation's history with who
   made it and when.
4. **Given** a closed conversation, **When** the user reopens it, **Then** it is open again with no
   current outcome, its earlier outcome stays in history, and closing it again asks again.
5. **Given** the "All conversations" list, **When** the user filters by outcome (Done, Dropped,
   Replaced, Closed for no activity, Not recorded), **Then** only closed or archived conversations
   with that outcome are shown.
6. **Given** a conversation closed before this feature, **Then** its outcome reads "Not recorded",
   never a guess, and the user may set one.

---

### User Story 2 - The session suggests the outcome (Priority: P2)

When the work looks finished, the Lead suggests
closing it with an outcome and an optional note. The board shows the suggestion on the conversation
with its source and age and one action to close with it. Nothing closes until the user confirms.

**Why this priority**: It makes closing a one-step confirmation in the common case and puts the
session's own judgement where the user decides, without letting a session end work on its own.

**Independent Test**: Have the Lead suggest Done with a note; check the conversation shows "Lead
suggests closing: Done" with its age, that the Close dialog opens with Done and the note filled in
and labelled as suggested, that confirming closes it, and that dismissing removes the suggestion
without closing.

**Acceptance Scenarios**:

1. **Given** an open conversation, **When** the Lead suggests an outcome, **Then** the
   conversation shows who suggested what and when, with "Close as suggested" and "Dismiss";
   nothing stops or closes.
2. **Given** a suggestion, **When** the user chooses "Close as suggested", **Then** the usual Close
   confirmation opens with the suggested outcome and note filled in and marked "Suggested by
   <session>", and the user may change either before confirming.
3. **Given** a suggestion, **When** a later suggestion arrives, the user dismisses it, the
   conversation closes, or the user writes to the conversation again, **Then** it is no longer
   shown as current (it stays in history).
4. **Given** a suggestion of Replaced by, **When** the named conversation does not exist in the
   project, **Then** the suggestion is ignored, never altered.

---

### User Story 3 - Auto-close conversations left without activity (Priority: P3)

A project can opt in to closing conversations nobody has touched for a set number of days. A
conversation is closed this way only when no thread in it is running and nothing in it waits on
the user. Its outcome reads "Closed for no activity" with the period, so the user can tell it from
their own closes, and reopening works as usual.

**Why this priority**: Housekeeping for long-running projects; the list stays usable without it.

**Independent Test**: Turn on auto-close at 7 days; check a conversation idle for 8 days with no
running thread is closed with the outcome "Closed for no activity (7 days)", that one idle as long
but with a running thread, or a question waiting, stays open, and that turning the setting off stops
further auto-closing.

**Acceptance Scenarios**:

1. **Given** a project with auto-close off (the default), **Then** no conversation is ever closed
   for inactivity.
2. **Given** auto-close on at N days, **When** an open conversation has had no activity for N days,
   no running thread and nothing waiting on the user, **Then** it is closed with the outcome
   "Closed for no activity", its source shown as Rubban and the period used.
3. **Given** an open conversation idle for N days, **When** a thread in it is running, a permission
   request or question waits on the user, or a session suggestion is current, **Then** it stays
   open.
4. **Given** Rubban was not running when a conversation reached N days, **When** Rubban next runs,
   **Then** the rule is applied from the recorded last activity.
5. **Given** a conversation closed for inactivity, **When** the user reopens it, **Then** its
   inactivity clock starts again from the reopening.

---

### Edge Cases

- **Closing from the CLI.** `rub ticket close` without an outcome still works and records "Not
  recorded"; with an outcome it records that outcome. Scripts that close today keep working.
- **Archiving an open conversation directly.** Archive does not ask for an outcome; the
  conversation keeps whatever outcome it had ("Not recorded" if it never had one), and the user may
  set one afterwards.
- **Replaced by itself, or by a conversation in another project.** Refused, saying why.
- **The replacing conversation is later cleared or removed.** The link reads "Replaced by a removed
  conversation"; the outcome stays Replaced.
- **Two conversations replacing each other.** Allowed; each link is shown as recorded. Rubban does
  not judge chains.
- **A note in any language.** Kept exactly as written, direction-isolated, never read as markup; a
  note over the limit is refused with the limit stated.
- **Clearing a conversation.** Its outcome note and suggestion text are cleared with its records;
  the outcome itself stays, because the closed conversation is still listed.
- **A session suggests while the conversation is already closed.** Ignored.
- **The Lead suggests several times.** The latest is current; each is kept in history.
- **Auto-close period changed while conversations are idle.** The new period applies from the next
  check, measured from each conversation's recorded last activity.
- **A thread's state is unknown or stale.** It counts as possibly running: the conversation is not
  auto-closed (a missing signal is never treated as idle).

## Requirements *(mandatory)*

### Functional Requirements

**Outcome**

- **FR-001**: Closing a conversation from the board MUST ask for its outcome, one of **Done**,
  **Dropped** or **Replaced by** (with the replacing conversation), together with the existing
  confirmation that lists the threads that will stop; it MUST NOT be confirmable until an outcome
  is chosen.
- **FR-002**: The user MAY add a note of up to 500 characters when closing or later. Notes MUST be
  kept exactly as written and shown as plain, direction-isolated text.
- **FR-003**: A "Replaced by" outcome MUST name another conversation of the same project. The
  closed conversation MUST link to it and it MUST link back ("Replaces …").
- **FR-004**: Outcomes recorded without the user choosing one MUST be one of **Closed for no
  activity** (auto-close) or **Not recorded** (closed before this feature, closed or archived from
  a surface that did not give one). Rubban MUST NOT infer an outcome from anything else.
- **FR-005**: The user MUST be able to change the outcome and note of a closed or archived
  conversation. Every outcome set or changed MUST be kept in the conversation's history with its
  source (user, session suggestion confirmed by the user, Rubban auto-close, CLI) and time.
- **FR-006**: Reopening MUST clear the current outcome (it stays in history); closing again MUST ask
  again.
- **FR-007**: The CLI MUST accept an optional outcome, replacing conversation and note when closing,
  and MUST allow changing the outcome of a closed conversation. Closing without an outcome MUST
  keep working and record "Not recorded".

**Suggestion**

- **FR-010**: The Lead session of a conversation MUST be able to suggest closing it with an
  outcome and optional note, through a documented `rub` command it is told about in its
  conversation instructions, answered with one machine-stable line. A suggestion MUST NOT close,
  stop or change anything by itself.
- **FR-011**: The current suggestion MUST be shown on the conversation with the suggesting
  session, its age, "Close as suggested" and "Dismiss". "Close as suggested" MUST open the normal
  Close confirmation with the suggested outcome and note filled in and labelled as suggested.
- **FR-012**: A suggestion MUST stop being current when a newer one arrives, the user dismisses it,
  the conversation closes, or the user writes to the conversation again. Every suggestion MUST be
  kept in history with its source and whether it was taken, dismissed or replaced.
- **FR-013**: A suggestion that is malformed, over the note limit, names an outcome other than Done,
  Dropped or Replaced by, names a conversation outside the project, or arrives while the
  conversation is closed MUST be ignored, never altered.

**Auto-close**

- **FR-020**: Each project MUST have an auto-close setting, off by default, with a period from 1 to
  365 days, changeable in project settings and from the CLI.
- **FR-021**: With auto-close on, Rubban MUST close an open conversation when all of these hold: no
  activity for the period (measured from its recorded last activity or its last reopening, whichever
  is later), no thread running or in an unknown or stale state, nothing waiting on the user, and no
  current suggestion. It MUST record the outcome "Closed for no activity" with the period and the
  source Rubban.
- **FR-022**: Auto-close MUST be applied while Rubban is running, within 15 minutes of a
  conversation becoming eligible, and at start for conversations that became eligible while it was
  not.

**Surfaces**

- **FR-030**: The outcome MUST be shown with the closed state wherever it is shown today: the
  conversation's own heading, each of its threads in "All conversations", and `rub ticket show` /
  `list`.
- **FR-031**: "All conversations" and `rub ticket list` MUST filter by outcome.
- **FR-032**: Every new board and CLI string MUST be in every locale in the same change;
  conversation IDs MUST be shown as direction-isolated, untranslated text.
- **FR-033**: Everything above MUST be usable at phone width.

### Key Entities

- **Close outcome**: how a conversation ended: Done, Dropped, Replaced by (with the replacing
  conversation), Closed for no activity (with the period) or Not recorded; with an optional note,
  its source and when it was set. A conversation has at most one current outcome, only while
  closed or archived.
- **Outcome history**: every outcome set, changed or cleared on a conversation, with source and
  time, kept with the conversation's other history.
- **Close suggestion**: an outcome and optional note offered by a session in the conversation,
  with the session and time; current until taken, dismissed, replaced or made stale.
- **Auto-close setting**: per project, on or off, and the period in days.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: For every closed conversation, the user can tell how it ended from the list without
  opening it (100% show an outcome, "Not recorded" included).
- **SC-002**: Closing a conversation with an outcome takes at most one more choice than closing it
  today; closing as suggested takes one action plus the existing confirmation.
- **SC-003**: Filtering by any outcome returns exactly the conversations with that outcome.
- **SC-004**: No conversation is ever closed by a session, and no conversation with a running,
  unknown or stale thread, or anything waiting on the user, is ever auto-closed.
- **SC-005**: With auto-close on, every eligible conversation is closed within 15 minutes of
  becoming eligible while Rubban runs.
- **SC-006**: Every new string is present in every locale, and every flow above works at phone
  width.

## Assumptions

- The three user outcomes (Done, Dropped, Replaced by) cover resolved, cancelled, won't do,
  duplicate and follow-up; custom outcomes per project are out of scope for now.
- "Activity" is what 011 already records as a conversation's last activity (messages, replies,
  roster changes, starts and stops); viewing a conversation is not activity.
- Search and ⌘K do not show or filter outcomes in this feature.
- Only the owner-level user who may close a conversation today may set or change outcomes and the
  auto-close setting; no new roles are added.
- The outcome note follows the conversation's retention and clear rules (011 FR-041); the outcome
  value itself is kept while the conversation is listed.
- Builds on 011 (tickets, close and reopen, title proposals) and 012 (project settings on the
  board).
