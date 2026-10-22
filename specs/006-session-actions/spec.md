# Feature Specification: Session actions the owner presses

**Feature Branch**: `006-session-actions`

**Created**: 2026-10-20

**Status**: Active (branch opened 2026-10-21; clarified 2026-10-21)

**Input**: Maintainer, 2026-10-20, approving the proposed additions drawn in
`docs/design/screens/sample-*.png`: "I approve of your suggestions so have at it". The additions
were inspired by a similar desktop tool's command buttons, image paste, rate-limit watchdog and
session toolbar.

## Context

Today the board can send the owner's typed text to a session (Constitution IV and VI: only what
the owner sends). This spec adds shortcuts for things the owner already does by hand:

- re-sending common prompts;
- sharing a screenshot;
- retrying after a rate limit;
- compacting;
- restarting.

It also adds a lock, so a session can be made read-only from the board.

Every action here is something the owner presses. **Rubban never sends any of them on its own,
on a timer, or because a message, hook or other session asked** (Principle IV). Each action goes
through the same guarded send path as the message box: not while a permission waits, not while
working (unless stated), and never with control characters.

Layout slots are in 005 (toolbar, status bar, composer). This spec owns the behaviour.

## Clarifications

### Session 2026-10-21

The maintainer delegated the clarify answers to Codex (an external reviewer) for this run.
Each answer below was Codex's choice among proposed options, with its reason.

- Q: What does a lock apply to? → A: The **conversation** (durable, D-23). It survives stop,
  resume, restart and Rubban restarts, and covers the Lead's conversation too.
- Q: Which board routes does a lock refuse? → A: Everything that types into the session:
  messages (thread and Lead room), saved prompts, attachments, Retry, Compact, permission
  answers, Interrupt, and Remote Control on and off. Lifecycle actions (Stop, Restart, Resume)
  stay allowed. The web terminal and the Claude app stay available (Principle VI).
- Q: Who may lock and unlock? → A: Any signed-in user may lock, and any may unlock (D-11). Both
  are recorded with who and when, and shown.
- Q: Who sees and edits saved prompts, and what are the limits? → A: Shared by every user of the
  board. Any user may create, edit or delete one; the creator is recorded. At most 50 prompts
  per scope; label at most 80 characters; text at most the message limit (8,000 characters).
- Q: In which states may Restart run? → A: Any running state except while a permission request
  is pending. When the session is Working, the confirmation says the current turn will be cut
  off.
- Q: Retry depends on a reset time that nothing observes today. → A: The reset-time condition is
  dropped from 006 (008 may add one). While Rate-limited, Retry always shows, with the note that
  the limit may still apply.
- Q: Which images, how many, and are they shown in the record? → A: PNG, JPEG, GIF and WebP,
  checked by their content. At most 10 MB each and 5 per message. Allowed in every message box,
  the Lead room included. The thread record shows a thumbnail chip for each image the owner sent,
  served only to signed-in users. Files go with retention and the clear action.
- Q: May Compact carry focus instructions? → A: No. Only plain `/compact`, from the Compact
  button or a saved prompt whose whole text is `/compact`.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Saved prompts (Priority: P1)

The owner keeps short prompts they send often ("Run the tests", "Summarise what changed") per
project, per member or for the Lead. Tapping one fills the message box. The owner presses Send.

**Independent Test**: save a prompt and tap it. The box fills; nothing is sent until Send.

**Acceptance Scenarios**:

1. **Given** saved prompts exist, **Then** they show as chips above the message box. The member's
   own come first, then the project's, then "+ New".
2. **Given** a chip is tapped, **Then** the text replaces an empty box or is inserted at the
   cursor. Nothing is sent.
3. **Given** the owner creates a prompt, **Then** they give a label and text, and choose the
   Lead, this member or the whole project. It is saved in Rubban's state, never in a member's
   folder.
4. **Given** a prompt is a slash command, **Then** it is accepted only if it is on the allowlist
   (FR-003).

---

### User Story 2 - Attach an image (Priority: P1)

From a phone or desktop the owner attaches a screenshot or photo to a message. The agent
receives the message with the image's path.

**Independent Test**: attach a PNG from a phone and send. The file exists in Rubban's attachments
folder, and the message the session received contains its absolute path on the host.

**Acceptance Scenarios**:

1. **Given** the owner picks or pastes an image, **Then** a thumbnail chip (name, size, remove)
   shows in the message box.
2. **Given** Send, **Then** the image is stored in Rubban's own state folder under the
   conversation, and the message gets one line per image naming its path. Nothing is written
   under a member folder (Principle II).
3. **Given** an image over the size limit, or not an image, **Then** it is refused with the
   reason.

---

### User Story 3 - Retry after a rate limit (Priority: P2)

When a member is Rate-limited (observed per 005 R4), its thread and tile offer **Retry**. Pressing
it sends a fixed continue message to that session. A Rate-limited session's turn has ended, so
it is not Working: Retry follows the same send rules as a message (refused while a permission
waits, or once a new turn has started).

**Acceptance Scenarios**:

1. **Given** Rate-limited, **Then** Retry shows with the line "Retry sends “continue” to <name>
   when you press it. Rubban never retries on its own."
2. **Given** Rate-limited, **Then** Retry is allowed at any time and says the limit may still
   apply. No reset time is shown unless one has been observed (008).
3. **Given** Retry is pressed while the owner has a draft, **Then** the draft is kept and not
   sent.

---

### User Story 4 - Compact and Restart (Priority: P3)

The status bar offers **Compact** (sends `/compact` to an idle session) and **Restart** (stops
this conversation and resumes it, using 002's existing stop and resume).

**Acceptance Scenarios**:

1. **Given** the session is Idle or Ready to review, **When** Compact is confirmed, **Then**
   `/compact` is sent. In other states it is disabled, saying why.
2. **Given** Restart is confirmed, **Then** the conversation stops and resumes with the same
   settings. If Claude Code cannot resume it, the existing "not resumable" reason shows, and
   Restart is disabled up front with that reason when it is already known.
3. **Given** a permission request is pending, **Then** Restart is disabled, saying why. **Given**
   the session is Working, **Then** the confirmation says the current turn will be cut off.

---

### User Story 5 - Lock a session (Priority: P2)

The owner locks a session so the board cannot send anything to it: not messages, saved prompts,
Retry, Compact or permission answers. Watching, the terminal, and the Claude app still work.

**Acceptance Scenarios**:

1. **Given** a locked session, **Then** its message box, saved prompts, Attach, Retry, Compact,
   Interrupt, Remote Control and permission buttons are disabled with "Locked from the board by <user> at <time>", and a lock mark shows on its
   row, tile and tab.
2. **Given** a locked session, **When** any send route is called directly, **Then** it is
   refused (tested on every route).
3. **Given** Unlock, **Then** it is recorded with who and when.
4. **Given** a locked session, **Then** Stop, Restart, Resume, the terminal and the Claude app
   still work, and the lock stays on the conversation across them.

### Edge Cases

- A saved prompt longer than one message is refused at save time.
- An attachment is still uploading: Send is disabled until the upload finishes, saying why.
- An attached image's conversation is cleared: its files go with the record, and retention
  applies.
- Retry or Compact is pressed while a permission is waiting: refused like any send.
- Rubban restarts while a session is locked: the lock survives, because it is stored.
- The owner types `/clear` in the terminal of a locked session, which starts a new conversation
  in the same session: the lock carries over to the new conversation, so the board never
  silently unlocks.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Every action in this spec MUST be sent only by the owner's own press, through the
  existing guarded send path. Nothing here may run on a timer, on an event, or on another
  session's request.
- **FR-002**: Saved prompts MUST be stored in Rubban's state with their scope (Lead, member or
  project) and be editable from the board (limits in FR-010).
- **FR-003**: A saved prompt or action that is a slash command MUST be on an allowlist. At first
  only `/compact` is allowed. Anything that changes permission mode, permission rules, or answers
  a dialog MUST be refused (Principle IV).
- **FR-004**: Attachments MUST be stored only in Rubban's owner-only state folder, follow the
  conversation's retention and clear action, be served only to signed-in users with access to
  that project, and be checked to be images by their content, not their name.
- **FR-005**: The message delivered to the session MUST name each attachment by absolute path
  on the host, one per line, after the owner's text.
- **FR-006**: Retry MUST send a fixed, translated-for-display but English-on-the-wire text
  ("continue"), and only while Rate-limited.
- **FR-007**: Restart MUST use the existing stop and resume, and MUST keep the conversation's
  permission mode exactly. It MUST NEVER add a bypass flag.
- **FR-008**: A lock MUST be held on the conversation and MUST block every board route that types
  into its session: messages (thread and Lead room), saved prompts, attachments, Retry, Compact,
  Interrupt, Remote Control on and off, and permission answers. It MUST NOT block Stop, Restart,
  Resume, the terminal or the Claude app. It MUST be stored, recorded (who, when, for lock and
  unlock), and shown on every surface. Any signed-in user may lock or unlock.
- **FR-009**: Every new string MUST be in every locale.
- **FR-010**: Saved prompts MUST be shared by all board users. At most 50 per scope, a label of
  at most 80 characters and text within the message limit; the creator is recorded.
- **FR-011**: Attachments MUST be PNG, JPEG, GIF or WebP by content, at most 10 MB each and 5 per
  message, accepted in every message box, and shown in the thread record as thumbnails served
  only to signed-in users.
- **FR-012**: Restart MUST be refused while a permission request is pending, and its
  confirmation MUST warn that a Working turn will be cut off.
- **FR-013**: The saved-prompt editor is a way to type to a session (Constitution XI). Its
  fields MUST lay out RTL text correctly (direction from the text itself), and a prompt MUST
  reach the session byte for byte as saved.
- **FR-014**: Attach and Compact MUST be offered only when the installed Claude Code is at least
  the version they were measured on, and refused with the reason otherwise (Principle VII).

### Key Entities

- **Saved prompt**: label, text, scope (lead, member or project), who created it and when.
- **Attachment**: file in Rubban's state, conversation, size, media type, uploaded by and at.
- **Lock**: conversation, locked by, at; unlocked by, at.

## Success Criteria *(mandatory)*

- **SC-001**: A saved prompt reaches a session in two taps (chip, Send) from a phone.
- **SC-002**: A phone screenshot reaches an agent as a readable path in under 10 seconds on a
  home network.
- **SC-003**: Tests prove that no action in this spec is ever sent without a press, and none
  reaches a locked session.
- **SC-004**: A scan before and after every action finds no change under any member folder.

## Assumptions

- Claude Code reads an image when its absolute path appears in a prompt. MEASURED (host,
  2026-10-21, Claude Code 2.1.306; research R1).
- `/compact` sent as text is handled as Claude Code's command. MEASURED (host, 2026-10-21,
  Claude Code 2.1.306; research R2). An older or unknown CLI refuses with `too_old`.
- Image size limit 10 MB, at most 5 per message (confirmed at clarify).

## Out of Scope

- Standing approvals or "don't ask again" (Principle IV).
- Retrying automatically, and watchdogs that type.
- Sending files other than images (later, if asked).
