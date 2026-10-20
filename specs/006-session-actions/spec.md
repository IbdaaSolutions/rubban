# Feature Specification: Session actions the owner presses

**Feature Branch**: `006-session-actions` (not created yet; this spec is written ahead)

**Created**: 2026-10-20

**Status**: Draft (future; not clarified, not planned)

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

When a member is Rate-limited (detected per 008), its thread and tile offer **Retry**. Pressing
it sends a fixed continue message to that session.

**Acceptance Scenarios**:

1. **Given** Rate-limited, **Then** Retry shows with the line "Retry sends “continue” to <name>
   when you press it. Rubban never retries on its own."
2. **Given** the reset time has not passed, **Then** Retry is still allowed and says the limit
   may still apply.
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
   settings. If Claude Code cannot resume it, the existing "not resumable" reason shows.

---

### User Story 5 - Lock a session (Priority: P2)

The owner locks a session so the board cannot send anything to it: not messages, saved prompts,
Retry, Compact or permission answers. Watching, the terminal, and the Claude app still work.

**Acceptance Scenarios**:

1. **Given** a locked session, **Then** its message box, Retry, Compact and permission buttons
   are disabled with "Locked from the board by <user> at <time>", and a lock mark shows on its
   row, tile and tab.
2. **Given** a locked session, **When** any send route is called directly, **Then** it is
   refused (tested on every route).
3. **Given** Unlock, **Then** it is recorded with who and when.

### Edge Cases

- A saved prompt longer than one message is refused at save time.
- An attachment is still uploading when Send is pressed: Send waits, or is disabled until upload
  finishes.
- An attached image's conversation is cleared: its files go with the record, and retention
  applies.
- Retry or Compact is pressed while a permission is waiting: refused like any send.
- Rubban restarts while a session is locked: the lock survives, because it is stored.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Every action in this spec MUST be sent only by the owner's own press, through the
  existing guarded send path. Nothing here may run on a timer, on an event, or on another
  session's request.
- **FR-002**: Saved prompts MUST be stored in Rubban's state with their scope (Lead, member or
  project), owner-editable, and limited in count and length.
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
- **FR-008**: A lock MUST block every board send route for that session, including permission
  answers. It MUST be stored, recorded (who, when), and shown on every surface.
- **FR-009**: Every new string MUST be in every locale.

### Key Entities

- **Saved prompt**: label, text, scope (lead, member or project), who created it and when.
- **Attachment**: file in Rubban's state, conversation, size, media type, uploaded by and at.
- **Lock**: session, locked by, at; unlocked by, at.

## Success Criteria *(mandatory)*

- **SC-001**: A saved prompt reaches a session in two taps (chip, Send) from a phone.
- **SC-002**: A phone screenshot reaches an agent as a readable path in under 10 seconds on a
  home network.
- **SC-003**: Tests prove that no action in this spec is ever sent without a press, and none
  reaches a locked session.
- **SC-004**: A scan before and after every action finds no change under any member folder.

## Assumptions

- Claude Code reads an image when its absolute path appears in a prompt. This is INFERRED;
  measure it at plan time, per Principle VII.
- `/compact` sent as text is handled as Claude Code's command. This is INFERRED; measure it.
- Image size limit 10 MB, at most 5 per message. These are defaults for clarify.

## Out of Scope

- Standing approvals or "don't ask again" (Principle IV).
- Retrying automatically, and watchdogs that type.
- Sending files other than images (later, if asked).
