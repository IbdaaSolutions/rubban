# Feature Specification: Set up and manage projects and agents from the board

**Feature Branch**: `012-workspace-onboarding`

**Created**: 2026-10-23

**Status**: Draft

**Supersedes**: `specs/003-board-project-setup/spec.md` (written ahead in 2026-10, never planned).
Its stories, edge cases and open questions are folded in here; 003 stays as a record only.

**Input**: Maintainer, 2026-10-23:

> current onboarding and post onboarding agent management is lacking. It all goes via cli at the
> start, and when the system is up I can't see a proper way to manage agents (perhaps I have not
> seen it yet) edit/archive/delete/add, no actions.
>
> Looking for an easier way to start the system, and not just tie it to a project when we rub
> start and rub stop. Perhaps a proper web wizard that scans folders we provide. Possible?
>
> Also have a think of what else would be useful in here

## Context

Today a project (a workspace) exists only after `rub init`, a long linear interview in a terminal
on the host that cannot be revisited. Starting Rubban is tied to one project: `rub up -w <project>`
starts that project's lead and the board together, and `rub down -w <project>` stops them. Once the
board is up, the project settings page can change a member's brief, separate copies and Remote
Control, but nothing else: an agent cannot be added, renamed, given a role or model, archived or
removed from the board, and a project cannot be created, archived or removed there. Every such
change needs `rub member …` in a terminal.

The board is already one place for every project (002, 011): Home lists them, each can be started
and stopped, and one service serves them all. 012 finishes that shift. Rubban starts on its own,
without naming a project; a **setup wizard** on the board creates the first account and the first
project by scanning folders the owner chose; and every project and agent can be added, edited,
archived and removed from the board, with the same rules and safeguards as the CLI. The CLI stays
complete; nothing becomes board-only.

The maintainer plans to start the runtime database blank for this feature (old rows predate 011).
012 therefore does not need to migrate old board records; existing workspace files keep working.

Vocabulary is that of 001 to 011. On the board a member is an **agent**, as in 011. New here:

- **Setup wizard**: the board's guided flow for a first start and for every new project. Steps can
  be revisited before anything is saved.
- **Scan folder**: a folder the owner has allowed the board to look inside for candidate agents.
  The board never lists folders outside a scan folder.
- **Archived** (agent or project): kept, with its records, but out of the way: not listed in the
  normal views, cannot be started or called, and can be restored as it was.
- **Removed** (agent or project): taken out of Rubban's configuration. What happens to its records
  is FR-024.
- **Readiness check**: what Rubban can verify about the host before work starts: the tools it
  needs and their versions, the board's address, and per folder whether Claude Code has opened it
  before (the trust prompt).

## Clarifications

### Session 2026-10-23

- Q: How far may the board widen what it can scan? → A: The owner names any folder to scan. The
  board may read whatever the operating-system user running Rubban can read without a password,
  and nothing more; what the system refuses is shown as refused (FR-004, FR-005).
- Q: May the first account be created from the browser? → A: Yes, through the one-time setup link,
  and `rub user add` on the host stays as well (FR-007).
- Q: What happens to the records of a removed agent or project? → A: They stay readable, labelled
  "removed", until normal retention ends, and the confirmation offers to clear them now. Settings
  also gets a **danger zone** with "delete removed records now" and a full reset (FR-024,
  FR-031 to FR-034).
- External review (Codex, 2026-10-23) raised 16 findings; all are folded into the requirements
  (setup-link handling, reset safety, rename identity, credential paths never scanned, lifecycle
  races, board lifetime, readiness grouping, overlaps across projects, wizard project settings).
  One needed the maintainer: Principle III said the lead "MUST run from a Rubban-owned directory".
- Q: Amend Principle III so the owner can pick the lead's folder? → A: Approved; constitution
  v1.6.0 (FR-035).
- Maintainer addition (2026-10-23, with screenshots of approving a Lead's request): answering
  something that needs you sends the owner to Home's queue, and after approving they had to find
  their way back to the conversation. Needs-you items are answered in place, as overlays within
  the conversation or page the user is on (User Story 9, FR-040 to FR-044).
- Maintainer addition: the lead's folder is chosen in the wizard, for example a project root whose
  CLAUDE.md already acts as a lead for the repositories under it, instead of always living in
  Rubban's own state folder. A clash with an agent's folder is warned about (FR-035 to FR-039).

### Session 2026-10-27

- Maintainer addition (with screenshots on a 13–14" laptop): the conversation was cramped. Its
  header, a toolbar, a status bar, a five-row composer and the live session pane together left the
  messages about a third of the screen, and showed the terminal three times and the session's facts
  in three places. Amends 010 FR-006, FR-008 and FR-017 beside a pane: one place for each thing
  (FR-045 to FR-048).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Start Rubban without choosing a project (Priority: P1)

The owner runs `rub up` with no project. Rubban starts the board only and prints its address. No
project and no agent starts. From Home the owner starts whichever project they want, or several,
and stops them again, without the terminal. `rub up <project>` and `rub down <project>` keep
working as today.

**Why this priority**: it is the first thing the maintainer asked for, and every other story
happens on a board that is up before any project is chosen.

**Independent Test**: with two projects defined and nothing running, run `rub up`; the board is
reachable, nothing else runs; start one project from Home; `rub status` shows only that one.

**Acceptance Scenarios**:

1. **Given** two projects and nothing running, **When** the owner runs `rub up` with no project,
   **Then** the board starts, its address is printed, and no lead or agent starts.
2. **Given** no project exists at all, **When** the owner runs `rub up`, **Then** the board starts
   and Home leads to the setup wizard instead of the command failing.
3. **Given** the board is up, **When** the owner starts project A and then project B from Home,
   **Then** both run, each shows as running on Home, and stopping A leaves B running.
4. **Given** the board is up and one project runs, **When** the owner runs `rub down` with no
   project, **Then** Rubban lists what is running and stops nothing unless the owner names a
   project or asks for all; stopping the board alone never stops an agent (Principle VI).
5. **Given** `rub up <project>`, **When** it runs, **Then** it behaves as before 012 (that project's
   lead, and the board if not already up).

---

### User Story 2 - First start: the setup wizard (Priority: P1)

On a host where Rubban has never been set up, the owner runs `rub up`. The terminal prints the
board address and a one-time setup link. The link opens the wizard, which walks through:

1. **Owner account**: choose a user name and a password (the link works once, only for a short
   time, and only to create this first account). The account is saved at once and the owner is
   signed in; everything after this step needs that sign-in.
2. **Readiness check**: each tool Rubban needs, found or missing, with its version against the
   minimum; the board's listening address; what is not known is shown as not known.
3. **Folders**: the owner adds one or more scan folders (FR-004) and sees the candidate folders in
   each, with what was found there (git repository, CLAUDE.md, AGENTS.md, Claude settings,
   spec-kit), nested folders folded under their repository as `rub init` does.
4. **Agents**: the owner ticks the folders that become agents, then reviews each on one page: name
   (suggested from the folder), role, model, side windows, and inherited instruction files with
   nothing ticked by default and each file's effect explained. Folders Claude Code has never opened
   carry the trust-prompt notice.
5. **Lead**: whether the project has a lead and, if so, its folder: Rubban's own folder for it
   (as before 012), or a folder the owner picks, such as the project root whose CLAUDE.md already
   coordinates the repositories under it (User Story 7).
6. **Project**: name (suggested) and a summary of everything that will be written.
7. **Create**: Rubban writes the project file. The owner can start the project now or later.

**Why this priority**: it is the "proper web wizard that scans folders" the maintainer asked for,
and the first impression of Rubban.

**Independent Test**: on a fresh config with no account and no project, and one folder holding
three throwaway repositories, complete the wizard at phone width without another terminal command;
`rub status --show-config` then shows exactly what was chosen, and nothing under the scanned folder
changed.

**Acceptance Scenarios**:

1. **Given** no account exists, **When** `rub up` runs, **Then** it prints a setup link that works
   once, expires after 15 minutes, and is printed nowhere but that terminal.
2. **Given** a used or expired setup link, **When** anyone opens it, **Then** it is refused, says
   how to get a new one (`rub up` again, on the host), and creates nothing.
3. **Given** an account already exists, **When** anyone opens any setup link, **Then** no account
   is created; the wizard's later steps are reached only by a signed-in owner.
4. **Given** `claude` is missing or older than the minimum, **When** the readiness check runs,
   **Then** it says which, the wizard still lets the owner define the project, and starting it is
   refused with the same reason the CLI gives.
5. **Given** a scan folder with three repositories, **When** the owner ticks two and creates the
   project, **Then** a project with those two agents exists and Home lists it as stopped.
6. **Given** an agent with an inherited parent CLAUDE.md, **When** the owner creates the project
   without ticking it, **Then** that file is excluded at launch, exactly as with `rub init`.
7. **Given** a side window that skips Claude's permission prompts, **When** the owner creates the
   project, **Then** it is refused with the same reason the CLI gives.
8. **Given** a project name that already exists, **When** the owner creates, **Then** nothing is
   written and the name field says why.
9. **Given** the owner closes the browser at step 4, **When** they come back on the same device,
   **Then** after signing in the wizard resumes at step 4 with their choices; nothing about the
   project was written before Create.

---

### User Story 3 - Manage agents from the board (Priority: P1)

From a project's **Agents** page the owner sees every agent with its folder, role, model, what it
loads, and whether it is running. Each agent has the actions **Edit**, **Archive** and **Remove**,
and the page has **Add agent** (from the project's root, its scan folders, or another allowed scan
folder). Edit covers everything `rub member` can change: name, role, model, side windows, inherited
instruction files, brief, separate copies, Remote Control and the permission setting. Every change
shows what it will do before it is saved. The project's lead has its own settings here (on or off,
model).

**Why this priority**: it is the other half of the request ("edit/archive/delete/add, no
actions"); setup is rarely right the first time, and today every fix needs the terminal.

**Independent Test**: from the board, add an agent, change another's role and inherited files,
archive a third; `rub status --show-config` shows each change, the next conversation with the
edited agent launches with it, and the archived one cannot be called.

**Acceptance Scenarios**:

1. **Given** an agent with a running thread, **When** the owner edits its role or inherited files,
   **Then** the change is saved, the running thread keeps what it started with and says so, and new
   threads use the change.
2. **Given** an agent with a running thread, **When** the owner archives or removes it, **Then** it
   is refused, the reason names the running conversations, and the owner can stop them from there
   first.
3. **Given** an archived agent, **When** a conversation or the lead asks for it, **Then** it is
   refused as archived; **When** the owner restores it, **Then** it is callable again with every
   setting it had.
4. **Given** the owner renames an agent with no live thread, **When** it is saved, **Then** its earlier conversations
   and threads stay attached to it under the new name, and old links to them still open.
5. **Given** the CLI changed the project file after the board loaded it, **When** the owner saves,
   **Then** the save is refused as out of date and the current settings are shown.
6. **Given** a user who is not the owner, **When** they open the Agents page, **Then** they see the
   agents read-only, without the actions, and every change route refuses them.
7. **Given** the owner removes the last remaining agent of a project with a lead, **When** they
   confirm, **Then** it is allowed and the project keeps its lead alone.

---

### User Story 4 - Add, archive and remove projects from the board (Priority: P2)

From Home the owner adds another project at any time (the wizard without the account step). From a
project's settings they can **Archive** it (gone from Home and the project switcher, kept, can be
restored) or **Remove** it (FR-024). Both need the project stopped first.

**Why this priority**: with Rubban no longer tied to one project, the set of projects is managed
where they are shown.

**Independent Test**: add a second project from Home, archive it, see it under Archived, restore
it, then remove it; at each step Home and `rub status` agree.

**Acceptance Scenarios**:

1. **Given** a running project, **When** the owner archives or removes it, **Then** it is refused
   until it is stopped, with a Stop action in the refusal.
2. **Given** an archived project, **When** anyone opens Home, **Then** it is not listed, Archived
   shows it, and `rub up <project>` refuses it as archived.
3. **Given** a project in a space (002), **When** it is archived, **Then** it leaves the space's
   normal view and returns to it when restored.

---

### User Story 5 - Keep agents in step with their folders (Priority: P2)

Folders change: a repository is moved, a CLAUDE.md appears in a parent folder, spec-kit is added.
The Agents page shows, per agent, what changed since it was set up, observed on each visit, and
offers the fitting action: **Relocate** a missing folder, **decide** on a newly found inherited
instruction file (kept or excluded, nothing kept by default), and **refresh** what was detected.

**Why this priority**: an agent whose folder silently moved fails at start; a new parent CLAUDE.md
silently changes what a nested agent loads unless it is decided (Principle III).

**Independent Test**: move a member's folder; the Agents page marks it missing; relocate it from
the board; it starts again. Add a CLAUDE.md in its parent; the page asks for a decision, and until
one is made the file is excluded.

**Acceptance Scenarios**:

1. **Given** an agent whose folder no longer exists, **When** the Agents page is opened, **Then**
   it shows the folder as missing (not as empty), starting it is refused with that reason, and
   Relocate lets the owner choose its new place inside an allowed scan folder.
2. **Given** a new inherited instruction file above an agent's folder, **When** it is found,
   **Then** the agent shows it as undecided and launches exclude it until the owner keeps it.
3. **Given** an agent whose folder the service cannot read, **When** the page is opened, **Then**
   it is shown as unreadable, never as empty.

---

### User Story 6 - Readiness at a glance after setup (Priority: P3)

The readiness check from the wizard stays available from Settings, so the owner can re-run it after
upgrading Claude Code or tmux, or when a project will not start. Each line says what was checked,
the result, and when.

**Why this priority**: most "it doesn't start" moments are a missing or old tool, or a folder
Claude Code was never trusted in; today they surface only as a CLI error.

**Independent Test**: rename the `tmux` binary out of the path; the readiness check shows tmux as
missing with when it was checked; restore it; re-running shows it found with its version.

**Acceptance Scenarios**:

1. **Given** every tool present, **When** the check runs, **Then** each line shows found, its
   version and the minimum, and the time of the check.
2. **Given** a folder Claude Code has never opened, **When** the check runs for its project,
   **Then** that agent carries the trust-prompt notice and the way to answer it once in its
   terminal.

---

### User Story 7 - Choose the lead's folder (Priority: P1)

In the wizard, and later from the Agents page, the owner chooses where the lead runs. **Rubban's
own folder** keeps today's behaviour: a folder in Rubban's state that loads no project
instructions. **A folder I choose** runs the lead there, so it loads that folder's own CLAUDE.md
and settings, as when the owner opens Claude Code there themselves. The roster Rubban gives the
lead (who the agents are, how to call them, the brief) reaches it without Rubban writing anything
into that folder.

**Why this priority**: the maintainer already keeps a CLAUDE.md at a project root that works as a
lead for the repositories below it; a lead that cannot use it duplicates that work.

**Independent Test**: create a project whose lead folder is a throwaway folder with its own
CLAUDE.md; start the lead; it follows that CLAUDE.md and knows the roster; the folder's contents
are byte-for-byte unchanged; `rub status --show-config` shows the lead's folder and what it loads.

**Acceptance Scenarios**:

1. **Given** the owner picks a folder for the lead, **When** the lead starts, **Then** it runs in
   that folder, loads its instructions, receives the roster, and nothing in the folder is created
   or changed.
2. **Given** the picked folder is also an agent's folder, **When** the owner chooses it, **Then**
   the wizard warns that the lead and that agent would load the same instructions and share the
   folder's thread limit, and offers: keep both (confirmed), drop that agent, or pick another
   folder. Nothing is saved without one of them.
3. **Given** the picked folder contains agents' folders below it, **When** the owner chooses it,
   **Then** the wizard says the lead may load those agents' instruction files when it reads their
   files (as `rub init` says for a root member), and asks for confirmation (Principle III).
4. **Given** the picked folder is inside another agent's folder, or is one of Rubban's own folders,
   **When** the owner chooses it, **Then** the warning names that agent, or the choice is refused
   for Rubban's own folders.
5. **Given** a project created before 012, **When** it loads, **Then** its lead stays in Rubban's
   own folder until the owner changes it.
6. **Given** the lead runs, **When** the owner changes its folder, **Then** the change applies to
   the lead's next conversation and the running one says it runs with the earlier folder.

---

### User Story 8 - Danger zone: delete removed records and reset (Priority: P3)

Settings has a **danger zone**, owner only. **Delete removed records now** permanently deletes the
kept records of every removed agent and project. **Reset Rubban** stops every project and
permanently deletes everything Rubban stores (projects, agents, conversations, tickets, threads,
plans, attachments, change records, scan folders and every account), returning Rubban to its
first-start state, where `rub up` prints a new setup link. Each says exactly what will be deleted
and what will not, and asks for the password and a typed confirmation.

**Why this priority**: removal keeps records by default (Q3), so a way to really delete them is
needed; and starting blank is something the maintainer does now by hand.

**Independent Test**: remove an agent, then Delete removed records now; its records are gone and
everything else is unchanged. Then Reset Rubban; the next `rub up` prints a setup link, and every
agent folder is byte-for-byte unchanged.

**Acceptance Scenarios**:

1. **Given** removed agents with kept records, **When** the owner confirms Delete removed records
   now, **Then** only those records are deleted and the result says how many.
2. **Given** a running project, **When** the owner confirms Reset, **Then** every project is
   stopped first, and the reset reports what it deleted.
3. **Given** a wrong password or a mistyped confirmation, **When** submitted, **Then** nothing is
   deleted.
4. **Given** a reset, **When** it finishes, **Then** no file inside any agent's or lead's chosen
   folder was touched, and Claude Code's own data and credentials are untouched.
5. **Given** a signed-in user who is not the owner, **Then** the danger zone is not shown and its
   routes refuse them.

---

### User Story 9 - Answer what needs you where you are (Priority: P2)

When the Lead asks to bring an agent in, a session waits on a permission or question, a plan is
ready to review, or a session has stopped with an error, the user answers it without leaving the
page. In the conversation the item belongs to, it appears there, above the message box, as soon as
it arrives. Pressed from the left pane's **Needs you**, the header's count or the command palette,
it opens as an overlay on top of the current page. After the answer the overlay closes and the
user is exactly where they were; the item's conversation is one action away when it is another
one. Home's queue stays as the overview of everything waiting.

**Why this priority**: today approving a Lead's request goes to Home's queue, and after approving
the user has to dig their way back to the conversation they were in; the more agents a
conversation brings in, the more often this happens.

**Independent Test**: in a conversation, make the Lead ask for an agent; the request appears in
the conversation; approve it there; the agent's thread starts and the page has not changed. From
another conversation, press the item in Needs you; an overlay opens; approve; the overlay closes
and the first conversation is still shown.

**Acceptance Scenarios**:

1. **Given** the user is in conversation TA-19, **When** the Lead of TA-19 asks to bring in an
   agent, **Then** the request appears in TA-19 above the message box with Approve and Decline
   (and, when the agent is busy elsewhere, the switch / alongside choice), and nothing navigates.
2. **Given** the user is in conversation TA-20, **When** they press a TA-19 request in Needs you,
   **Then** it opens as an overlay over TA-20, naming TA-19; after Approve the overlay closes and
   TA-20 is still shown; **Open the conversation** goes to TA-19 instead.
3. **Given** an item that can only be answered in the session (a permission the board may not
   answer, Principle IV), **When** it is opened in place, **Then** the overlay says so and opens
   that session's terminal in place (the existing terminal sheet), never a new page.
4. **Given** an overlay is open, **When** the item is answered elsewhere (another device, the
   terminal) or expires, **Then** the overlay says it no longer needs you and closes on
   acknowledgement, returning to the page underneath.
5. **Given** several items wait, **When** one is answered in the overlay, **Then** the overlay
   offers the next one (with "1 of N"), or closes when none remain.
6. **Given** a phone, **Then** the overlay is a full-height sheet that closes with Back, and the
   page underneath is unchanged after it closes.

### Edge Cases

- The operating system refuses Rubban a folder (on macOS, privacy-protected folders such as
  Desktop, Documents, Downloads, iCloud Drive, or a removable or network volume, may be refused to
  the process Rubban runs as): shown as refused by the system, with what to change, never as
  empty. Rubban never asks for or uses a password to get past it.
- A scan folder or candidate is a symbolic link, or a link inside it points outside: never followed
  out of the scan folder.
- A very large scan folder (thousands of folders, network mounts): the scan is bounded in depth,
  count and time, and says when it stopped early.
- A folder disappears or is renamed between scan and save: save re-checks every path and refuses
  with the path named.
- The same folder is already an agent of another project: allowed, with a note naming that project;
  the per-folder thread limit of 011 still applies across projects.
- The project root itself is ticked as an agent: the lazy-loading notice from `rub init` is shown.
- Folder and file names in Arabic or other non-Latin scripts: shown as they are, direction-isolated.
- A scan folder that contains Rubban's own config or state folders (e.g. the home folder): allowed;
  Rubban's own folders are never offered as candidates or as the lead's folder.
- The lead's chosen folder is moved or deleted: shown as missing, like an agent's (FR-018);
  starting the lead is refused with that reason until it is relocated or set back to Rubban's own
  folder.
- A reset is started while the board is open on another device: that device is signed out and
  shows the first-start state.
- Two owners' browsers edit the same agent: the second save is refused as out of date (FR-016).
- The wizard is open on two devices at once: the second Create of the same name is refused; drafts
  are per device.
- `rub up` is run again while the board is already up and no account exists: a new setup link
  replaces the old one; only one is valid at a time.
- An agent is archived while a ticket's roster lists it (011): the ticket keeps the agent's past
  thread readable; asking it for new work is refused as archived.
- A removed agent's name, or a renamed agent's old name, is wanted for another agent: refused while
  kept records or old links still use it, saying why and how to free it (delete the removed
  records); once freed, the new agent starts with no history.

## Requirements *(mandatory)*

### Functional Requirements

**Starting Rubban**

- **FR-001**: `rub up` with no project MUST start only the board (and its service) and print its
  address. It MUST NOT start a lead or an agent, and MUST NOT pick a project on its own, even when
  only one exists. Starting the board MUST NOT require `claude`, tmux or ttyd, so the readiness
  check can report them missing.
- **FR-002**: The board MUST start and serve when no project exists, and Home MUST then lead to the
  setup wizard.
- **FR-003**: The board MUST keep running until it is stopped explicitly. `rub down <project>` MUST
  stop only that project and never the board, even when it was the last one running. `rub down`
  with no project MUST stop nothing and say what is running; `rub down --all` stops every project
  and then the board; a board-only stop MUST exist and MUST NOT stop agents (Principle VI). `rub
  serve` MUST also work without a project.

**Setup and scan folders**

- **FR-004**: The owner MUST be able to add and remove scan folders from the board and from the
  CLI, naming any folder. Rubban MUST read only what the operating-system user it runs as can read
  without a password; it MUST NOT ask for, store or use a password or elevated rights to read a
  folder. A folder the system refuses MUST be shown as refused, with what to change for the
  process Rubban actually runs as, and a way to try again; Rubban MUST NOT claim it can obtain a
  privacy grant on its own.
- **FR-005**: The board MUST NOT list, scan or accept a folder outside a scan folder the owner
  added, after resolving symbolic links, and MUST re-check the resolved path when it reads, so a
  link swapped after the listing is not followed. A project's own root, its agents' folders and
  its lead's folder are always allowed for that project.
- **FR-005a**: A scan MUST NOT enter Rubban's own folders, and MUST NOT read, open or list the
  contents of paths known to hold Claude credentials or other secrets (Claude Code's credential
  files, the keychain, SSH and cloud-provider credential folders); they are skipped silently as
  candidates (Principle I). A scan reads folder names and only the files `rub init` reads to
  detect signals and inherited instructions.
- **FR-006**: Discovery MUST be the same as `rub init`: same candidates, signals, folding (with a
  way to show folded folders) and suggested names. A scan MUST be bounded in depth, count and time
  and say when it stopped early.
- **FR-007**: When no account exists, `rub up` MUST print a one-time setup link to the host
  terminal only. The link's secret MUST be long and random, MUST NOT be logged by Rubban, sent to
  another site or kept in readable form, and is checked only when the account form is submitted
  (opening the link consumes nothing). It MUST create only the first owner account, work once,
  expire after 15 minutes, and be replaced each time `rub up` prints a new one. First-owner
  creation MUST be atomic: if `rub user add` or another browser created the owner first, the link
  is refused. `rub user add` on the host MUST keep working.
- **FR-007a**: Creating the owner account is its own step and is saved at once; the owner is then
  signed in, and every later wizard step needs that sign-in. The setup link grants nothing but the
  account form.
- **FR-008**: The wizard MUST let every project step be revisited before Create, keep its project
  draft only in the browser on that device (never a password or the setup link), and write nothing
  about the project before Create.
- **FR-009**: Create MUST write only Rubban's own project file. Nothing MUST be written under a scan
  folder or an agent's folder (Principle II).
- **FR-010**: A project created from the board and the same choices made with `rub init` MUST
  produce the same project file, apart from generated agent identities.
- **FR-010a**: The wizard MUST set the project root (suggested: the nearest folder holding every
  chosen agent, editable), the ticket prefix (suggested, checked unique among projects, including
  removed projects whose records are kept), and show, with their defaults, the settings that change
  how the project runs: per-folder thread limit, whether the lead may bring in agents, Remote
  Control. Everything else stays in project settings.

**Agents**

- **FR-011**: The owner MUST be able, from the board, to add an agent, edit every setting the CLI
  can (name, role, model, side windows, inherited instruction files, brief, separate copies, Remote
  Control, permission setting), archive and restore it, and remove it.
- **FR-012**: Every validation of the CLI MUST apply on the board (names, reserved names, role
  length, side-window names, the permission-bypass refusal and its notice, separate-copies notice,
  duplicate names), with the same reasons. The one change for 012, in both: a project MAY have no
  agents when it has a lead; a project with neither an agent nor a lead MUST be refused, and so
  must a change that leaves it so (removing or archiving the last agent of a project without a
  lead).
- **FR-013**: Inherited instruction files MUST be shown per agent with each one's effect. Every
  file that can be excluded MUST be excluded unless the owner keeps it, including one found after
  setup; a file that cannot be excluded (for example one set by the organisation's managed policy)
  MUST be shown as loaded and why (Principle III).
- **FR-014**: Archiving or removing an agent MUST be refused while it has a live thread (starting,
  running or resuming), a side window, a pending request to bring it into a conversation, or a
  start in progress; the refusal names them, with a way to stop them first. The check and every
  start MUST be serialised, so a start cannot slip in between. Edits to a running agent MUST apply
  to new threads only, and the running thread MUST say it runs with the earlier settings.
- **FR-015**: An archived or removed agent MUST NOT be started, resumed, branched, called by the
  lead, added to a ticket or mentioned into one, or used by a plan's implementation; every launch
  path MUST re-check this at the moment of launch. An archived agent keeps its settings and records
  and is restorable as it was.
- **FR-016**: Saves MUST be refused when the project file changed since it was loaded, and MUST be
  serialised with CLI writes to the same file.
- **FR-017**: Each agent MUST have an identity that does not change when it is renamed. A rename
  MUST keep its conversations, threads, ticket references and settings attached to it under the
  new name; old links MUST still open them. This replaces 011's "Former members" for renames
  (removed agents still show as former). A name still used by a removed agent's kept records or by
  a renamed agent's old links MUST NOT be given to another agent in that project; a name that is
  free starts with no history. A rename MUST survive an interruption at any point: Rubban finishes
  it the next time it runs, never leaving the project file and the records under different names.
  A rename MUST be refused while the agent has a live thread, as in FR-014 (a running
  session's address is its name).
- **FR-018**: The Agents page MUST show per agent, as observed with its time: folder present,
  missing or unreadable; detected signals changed since they were last accepted (at setup, or by
  the owner's **refresh**, which records the current signals; viewing never accepts a change);
  undecided inherited files. A missing
  folder MUST be relocatable to a folder inside an allowed scan folder. After a relocation, its
  inherited files MUST be decided again (a decision carries over only for the same file path), and
  earlier conversations stay readable; one Claude Code can no longer resume from the new place MUST
  be shown as not resumable, not fail on start.
- **FR-018a**: Folder overlaps MUST be checked by the resolved folder, on add, relocate, restore and
  every change of a lead's folder, across all projects: the owner is told which agents or leads in
  which projects use the same folder, or a folder inside or around it. When projects share a
  folder, the lowest per-folder thread limit among them applies to threads in it.
- **FR-019**: The lead's settings (on or off, model, folder, inherited files) MUST be editable from
  the board with the same rules as the CLI.

**Projects**

- **FR-020**: The owner MUST be able to add a project from Home at any time through the wizard
  (without the account step).
- **FR-021**: The owner MUST be able to archive and restore a project. An archived project MUST NOT
  be listed on Home, in the project switcher or in a space's normal view, MUST NOT start from the
  board or the CLI, and MUST be listed under Archived.
- **FR-022**: Archiving or removing a project MUST be refused while any of its sessions is live or
  starting (lead, agents, side windows), with the same serialisation as FR-014.
- **FR-023**: The CLI MUST offer the same actions with the same rules: `rub project
  archive|restore|rm`, `rub member rename|archive|restore|relocate|rm`, `rub lead folder`, `rub
  folders add|rm|list`, `rub doctor`, `rub purge-removed`, `rub reset`.
- **FR-024**: Removing an agent or a project MUST take it out of Rubban's configuration after a
  confirmation that says what happens to its records: they stay readable, labelled "removed",
  until normal retention ends (a removed project keeps the retention it had, and its records are
  browsable under Removed projects), and the confirmation offers to delete them now (FR-031
  rules).
  A removed project's name and ticket prefix stay reserved while its records are kept.

**Readiness**

- **FR-025**: The readiness check MUST report each tool as found (with version and minimum), too
  old, or missing, grouped by what needs it: nothing (the board), starting agents (`claude`,
  tmux), the web terminal (ttyd). It MUST report the board's listening address, and per agent and
  lead folder whether Claude Code has run there before, as **seen before**, **not yet** or
  **unknown**, with the source of that answer (never presented as "trusted"). Each line MUST show when it was checked; what could
  not be checked MUST be shown as unknown (Principle V). The check MUST NOT read Claude's
  credentials (Principle I).
- **FR-026**: The readiness check MUST be available in the wizard and from Settings, owner only.

**Danger zone**

- **FR-031**: Settings MUST offer, to the owner only, **Delete removed records now**, which
  permanently deletes the kept records of every removed agent and project and nothing else. For a
  removed agent: its threads, with their messages, replies, plans and the attachments and notes
  made in them; a ticket in which it was the only agent goes with it; a ticket shared with other
  agents stays, with the removed agent shown as a removed participant and nothing of its thread
  left, including in search. For a removed project: everything recorded for it.
- **FR-032**: Settings MUST offer, to the owner only, **Reset Rubban**, which stops every project
  and permanently deletes everything Rubban stores (project and agent definitions, conversations,
  tickets, threads, plans, attachments, change records, scan folders, accounts and sign-ins),
  leaving Rubban in its first-start state. Rubban's host settings (listening, terminal, console)
  are kept and listed as kept. `rub` MUST offer the same reset on the host.
- **FR-032a**: A reset MUST first put Rubban in a reset state that refuses every start, change and
  scan; stop every session Rubban launched and verify each has stopped; and delete nothing if any
  did not stop, saying which. Work already under way (a start, a save, a scan) MUST finish or be
  refused before the reset checks sessions, and none may begin until the reset ends. Every device
  is then signed out. After a reset from the board, the board keeps running and shows the
  first-start state; `rub reset` stops the board first and leaves it stopped. A reset interrupted part-way MUST be finished, or reported, the next time
  Rubban starts, never left half-applied in silence.
- **FR-033**: Both MUST state exactly what will and will not be deleted. On the board they MUST
  require the owner's password and a typed confirmation; `rub` on the host asks for the typed
  confirmation only (running as that user on the host is the authority, as for `rub user add`). A
  wrong password or confirmation deletes nothing.
- **FR-034**: Neither MUST touch anything outside Rubban's own folders: no agent's or lead's
  chosen folder, no Claude Code data or credentials (Principles I, II).

**The lead's folder**

- **FR-035**: A project's lead MUST run either in Rubban's own folder for it (the default, and the
  setting for every project created before 012) or in a folder the owner chose explicitly in the
  wizard or the Agents page. The choice MUST be recorded and shown by `rub status --show-config`
  and on the board (Principle III). Allowed by Principle III as amended in v1.6.0.
- **FR-036**: Rubban MUST give the lead its roster, brief, plan instructions and ticket
  instructions together, in one delivery that does not depend on the chosen folder, without
  creating or changing any file in it (Principle II). Files Rubban keeps for the lead MUST stay in
  Rubban's own folders, and plan documents MUST NOT be directed into the chosen folder; where
  Claude Code cannot be pointed at a Rubban folder for them, the board MUST say that plan
  documents are not shown for that lead (plan replies still are). A running lead MUST say when the roster has changed
  since it started; the next conversation gets the new one.
- **FR-036a**: A chosen lead folder's inherited instruction files MUST be decided as for an agent
  (FR-013); its own CLAUDE.md and settings are loaded, as the owner chose.
- **FR-037**: When the chosen lead folder is also an agent's folder, the owner MUST be warned that
  both load the same instructions and share that folder's thread limit (011), and MUST choose to
  keep both, drop the agent, or pick another folder before anything is saved.
- **FR-038**: When the chosen lead folder contains agents' folders, or lies inside one, the owner
  MUST be warned which agents, and that the lead may load their instruction files when it reads
  their files, and MUST confirm.
- **FR-039**: A missing or unreadable lead folder MUST be shown as such and refuse the lead's start
  with that reason, as for agents (FR-018).

**Needs you, in place**

- **FR-040**: An item that needs the user (a Lead's request to bring in an agent, a session waiting
  on a permission or question, a plan ready to review, a session stopped with an error) MUST be
  answerable from where the user is, without navigating: in its own conversation, shown there
  above the message box as soon as it arrives; from anywhere else, as an overlay opened from Needs
  you, the header's count or the command palette.
- **FR-041**: After an item is answered in place, the user MUST remain on the page they were on,
  with its scroll position and draft message unchanged; the item's conversation, when it is
  another, MUST be one action away (Open the conversation).
- **FR-042**: An overlay MUST show what Home's queue shows for the item (what it asks, its
  conversation reference and title, its age) and the same actions with the same rules; actions the
  board may not take (Principle IV) MUST be offered as opening that session's terminal in place.
- **FR-043**: An item answered elsewhere, or expired, while shown in place MUST be shown as no
  longer needing the user, and MUST NOT accept an action.
- **FR-044**: With several items waiting, the overlay MUST offer the next after an answer (with
  its position, e.g. "1 of 3"); Home's queue MUST stay as the overview of every item.

**The conversation's room (2026-10-27)**

- **FR-045**: Under a thread's name, at every size, one session strip MUST carry the session's
  pulse: the context meter, the model, a stale or unknown flag (never folded away, Principle V)
  and, where it fits, effort, cost where the project shows it, and the conversation's age. Beside
  a pane its tools (Record, the workbench tools, Lock) sit at its end; the terminal is the
  header's alone. Pressing the strip MUST unfold in place every reading with its source and age,
  the session's own facts (this turn, started, session, path) and Compact and Restart; a phone
  keeps the sheet (amends 010 FR-006 and FR-017, which kept a full status bar and toolbar on a
  desktop).
- **FR-046**: The message box MUST be one row at every size (saved prompts as a sheet, Attach as
  an icon, the box growing with its text); beside a pane, @ Mention and its chips share that row.
  The keyboard shortcut is said by Send (hover and `aria-keyshortcuts`), not by a line of its own
  (amends 010 FR-008, which was phone-only).
- **FR-047**: Beside a wide thread the live session pane MUST be hidden unless the viewer shows it
  (the header's "Live session"); the choice is kept on the device. A file or workbench tool still
  opens it.
- **FR-048**: The conversations pane MUST be hideable beside a page (split and wide) from a header
  button, kept on the device; never on the list's own screen. The "In this conversation"
  explanation (FR-022 of 011) is one press away behind an ⓘ, and in the thread's ⓘ, not six lines
  on every visit.

**Cross-cutting**

- **FR-027**: Adding, editing, archiving, restoring and removing projects, agents and scan folders,
  scanning, the readiness check and the danger zone MUST be owner-only on every route, and MUST be
  refused to other users without revealing any folder name. The setup routes are the only ones a
  caller may use without signing in, and only with a valid setup link. Other signed-in users MAY
  see projects and agents read-only, as today.
- **FR-028**: Every change MUST be recorded with who made it, when, and from where (board or CLI),
  and shown in the project's change list.
- **FR-029**: Every new string MUST be in every locale, composed per language; folder paths,
  commands and model names are direction-isolated and untranslated (Principle XI). Every new view
  MUST work at phone width by touch and meet WCAG 2.1 AA (Principle XII).
- **FR-030**: Setting up, editing, archiving, removing, scanning, the readiness check and the
  danger zone MUST NOT create, clone or initialise a repository, run a git write command, or create
  or change a file inside a scan folder, an agent's folder or a chosen lead folder. This is about
  Rubban's own actions: what agents do in their folders is their work, and separate copies stay a
  per-agent opt-in under Principle II.

### Key Entities

- **Scan folder**: a folder path the owner allowed for discovery; who added it, when and from where.
- **Setup link**: a one-time secret for creating the first owner account; when it was issued and
  when it expires; whether it was used. Never stored readable.
- **Project draft**: the wizard's project choices so far, kept in the browser on one device until
  Create; never written to disk before Create, never holding a password or setup link.
- **Project file** (workspace file): unchanged format from 001 to 011, now also written from the
  board, with a revision used to refuse stale saves; gains an archived state per project and per
  agent, the lead's folder, and a lead-only project.
- **Agent** (member): gains an identity kept across renames, and an archived state with its time.
- **Folder observation**: per agent and lead folder, present / missing / unreadable / refused by the
  system, detected signals and inherited files found, with the time observed.
- **Readiness result**: per check, what needs it, the result, the version found and needed, its
  source, and when it ran.
- **Lead folder**: Rubban's own, or a chosen folder path; who chose it and when; the warnings
  confirmed; its inherited-file decisions.
- **Kept record of a removed agent or project**: its earlier records, labelled removed, with when
  it was removed; deleted when retention ends, when cleared, or from the danger zone.
- **Reset**: its state (running, done, interrupted), what it stopped and deleted, and when.
- **Change record**: what changed, the earlier and new value, who, when, from where.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: On a fresh host with the tools installed and the folders readable, the owner goes
  from `rub up` to a created three-agent project in under 5 minutes, using the terminal once (`rub
  up`), from a phone or a laptop, typing at most one path (the first scan folder).
- **SC-002**: An owner adds an agent from an existing scan folder, edits another and archives a
  third from the board in under 2 minutes, without typing a path.
- **SC-003**: A test that diffs every scan folder, agent folder and chosen lead folder before and
  after every board add, edit, archive, remove, scan, readiness check, lead start and danger-zone
  action finds zero changes.
- **SC-004**: Every new route refuses a non-owner and an unauthenticated caller, except the setup
  routes, which refuse every caller without a valid link (tests); a used, expired or replaced setup
  link creates nothing, and a race between the link and `rub user add` creates exactly one owner
  (tests).
- **SC-005**: A scan of a folder with 10,000 sub-folders returns or stops early within 3 seconds,
  saying which.
- **SC-006**: A project created from the board and the same choices made with `rub init` produce
  identical project files once generated agent identities are set aside (test).
- **SC-007**: After `rub up` with no project, no lead or agent process exists until the owner starts
  one; after `rub down <project>` of the last running project, the board is still up (tests).
- **SC-008**: A reset in which one session cannot be stopped deletes nothing and names it; a
  completed reset leaves the next `rub up` printing a setup link and the board in the first-start
  state (tests).
- **SC-009**: After an agent is renamed, every earlier link to its threads opens them; giving its
  old name to another agent is refused while those links exist; a rename interrupted between the
  project file and the records is finished on the next run (tests).
- **SC-010**: A scan of a folder holding Claude Code's and SSH's credential folders never opens a
  file in them (test).

- **SC-011**: Approving a Lead's request, from its conversation or from Needs you in another
  conversation, takes one press after it appears and leaves the user on the same page, with the
  same scroll position and draft (test).

## Assumptions

- The board is reached only over loopback or a private address with sign-in (Principle VIII); 012
  does not change listening. The setup link is as private as the address it is printed with.
- Scanning follows the operating-system rights of the user Rubban runs as (Q1). Anyone signed in as
  the owner can therefore list what that user can read; owner-only routes and private listening
  are the guard, and the maintainer accepts that.
- `rub init`, `rub member` and `rub user add` stay, and keep their tick-box prompts.
- Starting conversations from the board still follows each project's `board.start_conversations`
  setting (002), and agents start on demand (011).
- The runtime database may be started blank for this feature; old board records need no migration.
  Existing project files load unchanged.
- One wizard run creates one project; more are added by running it again.
- "Model" is a free choice among the names Claude Code accepts; Rubban does not validate it beyond
  what the CLI does today.

## Out of Scope

- Creating, cloning or initialising repositories, or any git command.
- Editing an agent's own files (CLAUDE.md, `.claude/`, AGENTS.md).
- Starting Rubban automatically at login, or keeping it running across reboots.
- Creating accounts other than the first owner from the setup link (other users are added as
  today).
- Changing how conversations, tickets or threads work (011), except where an agent is renamed,
  archived or removed (FR-015, FR-017, FR-031).
