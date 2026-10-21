# Feature Specification: Workbench panes around a session

**Feature Branch**: `006-session-actions` (shared branch for 006–008, 2026-10-21)

**Created**: 2026-10-20

**Status**: Active (clarified 2026-10-21). US5 (Browser preview) and US6 (Ask Rubban) are
deferred (research W8, W9.11).

**Input**: Maintainer, 2026-10-20, approving the proposed additions in
`docs/design/screens/sample-*.png` and asking for a similar tool's session tabs (Snap, Terminal,
Logs, Browser, Artifacts, Partner): "Whilst we may not need all of them, just having them is
useful".

## Context

005 puts a toolbar under every thread and a context pane on the end side. This spec defines what
the toolbar's panes show. Each is **optional, off until the owner turns it on**, and absent when
off (005 FR-018). Each must respect:

- Principle II: read members, never change them;
- Principle VI: no transcripts and no tool input or output;
- Principle VIII: no new third-party traffic, and every endpoint signed in.

| Tool | What it shows | Principle to check at clarify |
|------|---------------|-------------------------------|
| Files | Files the agent named in replies (004), newest first, with versions of the same path | VI, VIII |
| Notes on a file | Pinned notes on an image, video frame or PDF page, sent to the agent as one message | IV (owner presses Send) |
| PRs & CI | Open pull requests for the member's repository, with checks and reviews, read through the owner's own `gh` on the host | VIII: `gh` talks to GitHub, which already hosts the repository; confirm |
| Memory | The member's CLAUDE.md and Claude Code's memory files for that folder, read-only | I: never near credential paths; II: read-only |
| Partner | A plain shell in the member's folder, in the board terminal | VIII: web terminals are full shell access, behind `[terminal] enabled`; II: the owner types, Rubban writes nothing |
| Browser | A preview of a dev server the member started, through the board | VIII: proxying a local port is a new route; needs research |
| Ask Rubban | A Claude Code session started in a Rubban-owned folder holding Rubban's public docs | I, III: an ordinary session, like the Lead |

"Logs" (a transcript viewer) is **not** included. The **Record** tool shows Rubban's own record of
replies and the existing timeline (Principle VI).

## Clarifications

### Session 2026-10-21

The maintainer delegated the clarify answers to Codex for this overnight run. Files build on
004 US4's file references, planned on the same branch.

- Q: How is each tool turned on? → A: One `[board.tools]` table in the project config holds a
  boolean for each tool: files, notes, prs, memory, partner (ask_rubban was later deferred). All
  are off by default.
  The owner edits them in Project settings (owner only), and each change is recorded (who and
  when). A tool that is off is absent from the toolbar, and its routes answer 404.
- Q: How are file versions known? → A: Per (conversation, path), Rubban stores one row for each
  distinct (modified time, size) seen when a reply naming the file was served, up to 20 per
  path. These rows follow the conversation's retention and clear. Rubban never copies files, so
  only the current file can be shown. An older version is listed as "missing" unless the file
  still matches it.
- Q: Where do notes live? → A: In Rubban state, per (conversation, path, version), with a
  position:
  - x% and y%;
  - plus time for video, or page for PDF.

  A note's text is at most 1,000 characters, and a file holds at most 20 notes. "Send notes to
  <name>" composes one plain-text message through the existing guarded compose route, with the
  lock, permission and state guards. Approved and Needs changes are stored and shown, and are
  never sent unless the owner adds notes and presses Send.
- Q: PRs & CI? → A: The owner's own `gh`, read only, with a fixed argv allow-list:
  - `gh pr list --json number,title,url,headRefName,updatedAt,reviewDecision,statusCheckRollup --limit 20`;
  - `gh repo view --json url`.

  It runs with cwd set to the member folder, with no token injected by Rubban, a 10 s timeout,
  at most once a minute per member, and only while the pane is open. A safety test proves that
  only the allow-listed argv can run. A missing or signed-out `gh`, and a repository with no
  GitHub remote, are each explained.
- Q: Memory? → A: Read only. It lists the member's `CLAUDE.md`, `CLAUDE.local.md`,
  `.claude/CLAUDE.md` and `AGENTS.md`, plus Claude Code's auto-memory files for that folder
  (`projects/<encoded path>/memory/*.md` under the Claude config dir, never credential files),
  with size and age. Files older than 30 days are marked stale, and the first 256 KB is shown.
  The exact memory path is measured on the host first.
- Q: Partner shell? → A: Built. It requires `[terminal] enabled` and the project's partner tool.
  It runs the owner's login shell in a separate tmux window in the member folder, served
  through the existing terminal route with the same sign-in. It is labelled "Your shell, not
  the agent's", and opening it is recorded. Rubban never types into it.
- Q: Browser preview? → A: **Deferred.** It is not in this delivery. Proxying a local port under
  the board's origin needs research on origin isolation and auth first (Principle VIII).
- Q: Ask Rubban? → A: **Deferred.** It is not in this delivery (research W9.11). The design
  below is kept for a later delivery: a Claude Code session launched like the Lead (the
  unmodified CLI, `--permission-mode=plan`), in a Rubban-owned folder under state holding a copy
  of the installed package's public docs and README, with no member folders. Its replies would
  show as a record, with the terminal one action away. The Claude app link would appear only
  when Remote Control is on and observed.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Files and notes (Priority: P1)

The owner opens **Files** and sees every file the agent named, grouped by path, with versions
(v1, v2, v3) when a later reply names the same path again after it changed. On an image, video
frame or PDF page the owner pins notes, then presses **Send notes to <name>**.

**Acceptance Scenarios**:

1. **Given** studio named `out/promo-v2.4.mp4` in two replies and the file changed between them,
   **Then** Files shows it once with "v2 of 2". Older versions are listed if the file still
   exists, and marked missing if not.
2. **Given** two notes are pinned, **When** the owner presses Send, **Then** one message goes to
   the session listing the file, the version time and each note with its position (for example
   "at 0:12, 18% from the left, 28% from the top: Logo too small here"). Nothing is sent before
   the press.
3. **Given** the owner marks a version **Approved** or **Needs changes**, **Then** this is
   recorded on the board and sent as a message only if the owner adds notes and presses Send.

---

### User Story 2 - PRs & CI (Priority: P2)

The owner sees a member's open pull requests with check status and review count, and opens one in
the browser.

**Acceptance Scenarios**:

1. **Given** `gh` is installed and signed in on the host, **Then** the pane lists open PRs for the
   member's repository: number, title, checks (passing, failing with the failing check's name,
   pending) and the review decision (approved, changes requested, review required), each with
   its age.
2. **Given** `gh` is missing or signed out, **Then** the pane says so and how to fix it on the
   host. Rubban never signs in for the owner.
3. **Given** the pane is open, **Then** it refreshes at most once a minute, and only while open.

---

### User Story 3 - Memory (Priority: P3)

The owner reads the member's instruction and memory files, read-only, with their size and age.
Stale files (older than 30 days) are marked.

---

### User Story 4 - Partner shell (Priority: P3)

The owner opens a plain shell in the member's folder from the board, next to the session's
terminal, to run a quick command.

**Acceptance Scenarios**:

1. **Given** `[terminal] enabled` and the per-project partner tool are both on, and the viewer is
   the owner, **Then** Partner opens a shell whose working folder is the member's. Otherwise
   Partner is absent. Turning the tool off ends open partner shells.
2. **Given** a Partner shell, **Then** it is labelled "Your shell, not the agent's" and is
   recorded in the project's settings history (who opened it, when; research W9.4). It never types into the agent's session.

---

### User Story 5 - Browser preview (Priority: P3)

**Deferred — not in this delivery** (research W8). Kept for a later delivery.

The owner previews a dev server the member started (for example port 5173), from a phone, through
the board.

**Acceptance Scenarios**:

1. **Given** the owner enters a port on the host, **Then** the pane shows that page through the
   board's signed-in route, sandboxed, with "Open in a new tab".
2. **Given** the port is not listening, **Then** the pane says so.

---

### User Story 6 - Ask Rubban (Priority: P3)

**Deferred — not in this delivery** (research W9.11). Kept for a later delivery.

The owner asks how to do something in Rubban. A help session that has read Rubban's own docs
answers in a sheet.

**Acceptance Scenarios**:

1. **Given** Ask Rubban is turned on, **Then** it starts like the Lead: an unmodified Claude Code
   session in a Rubban-owned folder that holds a copy of Rubban's public `docs/`, with no member
   folders and plan mode only.
2. **Given** a question, **Then** its reply shows as a record of replies, with Terminal and Claude
   app one action away (Principle VI).

### Edge Cases

- A file is deleted after it was named: Files shows "missing", never a stale preview.
- The repository has no GitHub remote: PRs & CI says so.
- A memory file is very large: show the first part and the size.
- The Browser route is requested for a port Rubban itself uses: refused.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Each tool MUST be off by default, turned on per project by the owner, and absent
  from the toolbar when off.
- **FR-002**: Files MUST take file references only from 004's detection, and MUST re-check that a
  path is inside the member's folder every time it is served.
- **FR-003**: Notes MUST be sent only by the owner's press, as one plain-text message through the
  guarded send path (006 FR-001).
- **FR-004**: PRs & CI MUST use only the owner's own `gh` on the host, read-only. It MUST never
  run `gh` commands that write, and never store GitHub tokens.
- **FR-005**: Memory MUST read only instruction and memory files for the member's folder, never a
  path that holds credentials, and MUST never write.
- **FR-006**: Partner MUST require both `[terminal] enabled` and the project's partner setting. It
  MUST be signed in like the terminal, and recorded.
- **FR-007** (*Deferred — not in this delivery*): Browser MUST serve only ports on the host's loopback, chosen by the owner, through a
  signed-in, sandboxed route that adds no public listener.
- **FR-008** (*Deferred — not in this delivery*): Ask Rubban MUST be an ordinary Claude Code session (Principles I, III), in plan
  mode, in a Rubban-owned folder.
- **FR-009**: Every new string MUST be in every locale. Paths, PR titles and branch names are LTR
  islands.

### Key Entities

- **File version**: path, member, the reply that named it, modified time, size, present or missing.
- **Note**: file version, position (and time for video, page for PDF), text, author, sent at.
- **Tool setting**: project, tool, on or off, changed by and at.

## Success Criteria *(mandatory)*

- **SC-001**: From a phone, the owner sends two notes on a video frame to an agent in under a
  minute.
- **SC-002**: With every tool off, a test finds no new route answering and no toolbar entry.
- **SC-003**: Snapshot tests show no writes under member folders from any pane.

## Assumptions

- `gh pr list` and `gh pr checks` give what PRs & CI needs (INFERRED; measure).
- Claude Code's memory files for a folder sit under the user's Claude config, outside credential
  files (INFERRED; measure and record the exact paths).
- (Deferred with US6) Ask Rubban ships Rubban's public `docs/` only. It never includes private config or state.

## Out of Scope

- A transcript or log viewer (Principle VI).
- Writing to a member's memory, CLAUDE.md or repository.
- A design canvas the agent draws on (the tool that inspired this renders agent output into a
  canvas through MCP). Revisit after Files and notes are in use.
