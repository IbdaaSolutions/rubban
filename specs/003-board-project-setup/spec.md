# Feature Specification: Set up and edit projects from the board

**Feature Branch**: `003-board-project-setup` (not created yet; this spec is written ahead)

**Created**: 2026-10-20

**Status**: Draft (future; not clarified, not planned)

**Input**: User description: "So I have 13 folders, I need to add the number? Isn't there a more
intuitive way, like tickboxes with a space bar maybe? Or better even, through UI!" (Maintainer,
2026-10-20, while running `rub init` on a real workspace root with `--all`.)

## Context

Today a project (a workspace) can only be created with `rub init`, in a terminal on the host.
`rub init` lists candidate folders, asks which to make members, then asks per member for a name,
a role, a model, side-window commands and which inherited instruction files to keep. Members are
edited later with `rub member …`. The terminal prompt now uses tick boxes (arrows, space, Enter)
instead of typed numbers, but it is still a long, linear interview that cannot be revisited, and it
is unavailable from a laptop or phone that reaches the board.

The board already shows every project, its members and their settings (002). 003 lets the
**owner** create a project and change its members from the board, with the same choices and the
same safeguards as the CLI. The CLI stays complete; nothing becomes board-only.

Vocabulary is that of 001 and 002. New here:

- **Scan root:** a folder the owner has allowed the board to look inside when adding a project.
  The board never lists folders outside a scan root.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Add a project from the board (Priority: P1)

The owner opens **Add project**, chooses a scan root (or a folder inside one), and sees the
candidate folders with what was detected in each (git repository, CLAUDE.md, AGENTS.md, Claude
settings, spec-kit), nested folders folded under their repository as `rub init` does. They tick the
members, then review each one on a single page: name (suggested), role, model, side-window
commands, and the inherited instruction files with nothing ticked by default and each file's
effect explained. Folders Claude Code has never opened carry the trust-dialog notice. **Save**
writes the workspace file and the project appears on Home, stopped.

**Why this priority**: it is the request. Every other story builds on a project that exists.

**Independent Test**: with one allowed scan root holding three throwaway repositories, add a
project with two members from the board at phone width; `rub status --show-config` then shows
exactly what was chosen, and nothing under the scan root changed.

**Acceptance Scenarios**:

1. **Given** a scan root with three repositories, **When** the owner ticks two and saves, **Then**
   a project with those two members exists and Home lists it as stopped.
2. **Given** a member with an inherited parent CLAUDE.md, **When** the owner saves without ticking
   it, **Then** that file is excluded at launch, exactly as with `rub init`.
3. **Given** a side-window command that skips Claude's permission prompts, **When** the owner
   saves, **Then** it is refused with the same reason the CLI gives.
4. **Given** a project name that already exists, **When** the owner saves, **Then** nothing is
   written and the name field says why.
5. **Given** a signed-in user who is not the owner, **When** they open Add project or call its
   routes, **Then** they are refused and see no folder names.

---

### User Story 2 - Edit a project's members from the board (Priority: P2)

From a project's settings the owner adds a member (from the project root or a scan root), removes
one, or changes a member's name, role, model, side windows, inherited files, brief and separate
copies opt-ins. Every change shows what it will do before it is saved.

**Why this priority**: setup is rarely right the first time; today every fix needs the terminal.

**Independent Test**: change a member's role and inherited files from the board; `rub status
--show-config` shows the change and the next conversation launches with it.

**Acceptance Scenarios**:

1. **Given** a member with a running conversation, **When** the owner tries to remove it, **Then**
   it is refused until that conversation is stopped (the record stays).
2. **Given** the CLI changed the workspace file after the board loaded it, **When** the owner
   saves, **Then** the save is refused as out of date and the current settings are shown.
3. **Given** a change to a member's inherited files, **When** it is saved, **Then** running
   conversations keep what they started with and say so; new ones use the change.

---

### User Story 3 - Begin without the terminal after the first account (Priority: P3)

After `rub user add` (the owner account is always created on the host), `rub serve` starts the
board with no project at all. Home shows an empty state that leads to Add project, and to adding a
scan root if none is allowed yet.

**Why this priority**: it removes the last required step that is not the account itself.

**Independent Test**: on a fresh config with one user and no workspace, start the service, sign
in, add a project and start it, without another terminal command.

**Acceptance Scenarios**:

1. **Given** no workspace exists, **When** the service starts, **Then** it serves the board and
   Home shows the empty state instead of failing.
2. **Given** no scan root is allowed, **When** the owner opens Add project, **Then** the board
   explains how a scan root is allowed and lists none.

---

### User Story 4 - Start several members at once (Priority: P3)

Added 2026-10-20 (maintainer approved the proposed additions; screen
`docs/design/screens/sample-deck-1440.png`). On the project deck the owner presses **Select**,
ticks members, and presses **Start N**. Each ticked member gets a new normal conversation, as if
started one by one.

**Independent Test**: tick three stopped members and start them. Three conversations start. A
member whose folder is in use is reported by name and skipped. Nothing else changes.

**Acceptance Scenarios**:

1. **Given** Select is on, **Then** each tile shows a tick box and a bar shows "N selected",
   Cancel and Start N.
2. **Given** a ticked member already has a running conversation in its folder, **When** the owner
   presses Start, **Then** that member is skipped with the existing "folder in use by
   <conversation>" reason. The others start.
3. **Given** `board.start_conversations` is off for the project, **Then** Select is absent and
   the reason is shown.

### Edge Cases

- A scan root or candidate is a symbolic link, or a link inside it points outside the root: never
  followed out of the root.
- A very large scan root (thousands of folders, network mounts): the scan is bounded in depth,
  count and time, and says when it stopped early.
- A folder disappears or is renamed between scan and save: save re-checks every path and refuses
  with the path named.
- The same folder is already a member of another project: allowed (as today), and the folder
  claim rule of 002 still limits running conversations to one per folder.
- The workspace root itself is ticked as a member: the lazy-loading notice from `rub init` is shown.
- Paths with Arabic or other non-Latin names: shown as they are, direction-isolated.
- The owner adds a folder the board can see but the service user cannot read: shown as unreadable,
  never as empty.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Adding a project, editing members and managing scan roots MUST be owner-only on every
  route, and MUST be refused to other users without revealing any folder name.
- **FR-002**: The board MUST NOT list, scan or accept a folder outside an allowed scan root, after
  resolving symbolic links; the workspace's own root and existing members are always allowed for
  that project. [NEEDS CLARIFICATION: default scan roots — none until the owner adds one with the
  CLI (recommended), or the user's home folder?]
- **FR-003**: Scan roots MUST be added and removed only from the CLI on the host (`rub project
  roots add|rm|list`), so a stolen board session cannot widen what the board may see.
  [NEEDS CLARIFICATION: confirm CLI-only, or allow the owner to add roots from the board too.]
- **FR-004**: Discovery MUST be the same as `rub init`: same candidates, signals, folding (with a
  way to show folded folders) and suggested names.
- **FR-005**: Adding or editing MUST write only Rubban's own workspace file. Nothing MUST be
  written under a scan root or a member (Principle II); the scan reads only what `rub init` reads.
- **FR-006**: Every validation of the CLI MUST apply unchanged (names, reserved names, role length,
  side-window names, the permission-bypass refusal, duplicate project names), with the same reasons.
- **FR-007**: Inherited instruction files MUST be shown per member with nothing kept by default,
  each with its effect, and files that cannot be excluded shown as such (Principle III).
- **FR-008**: Saves MUST be refused when the workspace file changed since it was loaded, and MUST be
  serialised with CLI writes to the same file.
- **FR-009**: Removing a member with a running conversation MUST be refused; the error names the
  conversation.
- **FR-010**: The service MUST start and serve the board when no workspace exists.
- **FR-011**: Every change MUST be recorded with who made it, when, and from where (board or CLI).
- **FR-012**: Every new string MUST be in every locale; folder paths, commands and model names are
  direction-isolated and untranslated (Principle XI). Every new view works at phone width by touch
  (Principle XII).
- **FR-013**: The board MUST NOT create the owner account or any other account. [NEEDS
  CLARIFICATION: confirm; a one-time setup link printed by the CLI is the alternative.]

- **FR-014**: Starting several members MUST be the same as starting each one alone: the same
  checks and the same refusals, reported per member, in one action. It MUST NOT start a
  plan-mode conversation, and MUST NOT stop any running conversation to make room.

### Key Entities

- **Scan root**: a folder path the owner allowed for discovery; who added it and when.
- **Project draft**: what the owner has chosen so far on the board, kept in the browser until
  saved; never written to disk before Save.
- **Workspace file**: unchanged format from 001/002, now also written from the board, with a
  revision used to refuse stale saves.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: An owner adds a four-member project from a phone in under two minutes without typing
  a number or a path.
- **SC-002**: A test that diffs every scan root and member before and after a board add or edit
  finds zero changes.
- **SC-003**: Every new route refuses a non-owner and an unauthenticated caller (tests).
- **SC-004**: A scan of a root with 10,000 folders returns or stops early within 3 seconds, saying
  which.
- **SC-005**: A project created from the board and the same choices made with `rub init` produce
  identical workspace files.

## Assumptions

- The owner account is created on the host with `rub user add`, as today.
- The board is reached only over loopback or a private address with sign-in (Principle VIII); 003
  does not change listening.
- `rub init` and `rub member` stay, and keep the tick-box prompt.
- Starting conversations from the board still follows the per-project `board.start_conversations`
  setting of 002.

## Out of Scope

- Creating, cloning or initialising repositories, or any git command.
- Editing a member's own files (CLAUDE.md, `.claude/`, AGENTS.md).
- Deleting a project's records; removing a project from the board.
  [NEEDS CLARIFICATION: should the board also remove a project (its workspace file), keeping
  conversation records until retention ends?]
