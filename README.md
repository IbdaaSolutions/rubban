# Rubban

Rubban (CLI: `rub`) orchestrates a team of real Claude Code agents across the repos of a
workspace: one agent per repo or folder, each the official, unmodified `claude` CLI running in
tmux. A lead agent coordinates them through Claude Code's built-in cross-session messaging. Work
is organised as conversations, one per topic, and a small web board shows what every agent is
doing. You can open the board from a desk, a laptop or a phone.

Rubban is a personal, local-first tool. It does not replace Claude Code, and its agents are not
sub-agents: each one is a full Claude Code, started from the `claude` CLI you are already signed
in to, and Rubban stays out of its way.

## Screenshots

These are taken from the demo service (`tests/fixtures/board_demo.py`), whose sessions are
stand-ins that give canned replies.

![A project on the board](docs/screenshots/project.png)

A project (harbour): the lead's conversation beside what needs you and the team's cards, with
the sidebar of what needs you, spaces, conversations and their agents.

![A conversation, dark theme](docs/screenshots/conversation-dark.png)

A conversation (HA-3) with the lead, in the dark theme: one thin session head, the conversation
and terminal switch, and the request from site that needs you.

![The rub console docked in the board](docs/screenshots/console-browser.png)

The rub console docked in the board, after `status` and `ticket list`.

![rub in a terminal](docs/screenshots/cli.png)

`rub status`, `rub ticket list` and `rub ticket show` in a terminal.

<img src="docs/screenshots/phone.png" alt="A conversation on a phone" width="300">

The same conversation on a phone.

## What it does

- **`rub init`** scans a workspace root for candidate folders: git repositories, `CLAUDE.md`,
  `AGENTS.md`, `.claude/` and spec-kit setups. You pick the members. Instruction files a member
  would inherit from parent folders are listed, and you choose which ones to keep.
- **`rub up`** starts the Rubban service and the board, nothing else: no agent starts until you
  start a project. On a fresh host it prints a one-time link that creates your owner account.
  **`rub up -w <project>`** starts that project's lead; members start when a conversation calls
  them (cwd = the member folder, so each loads only that member's rules), with their side windows
  (a dev server, for example).
- **`rub status`**, **`rub attach <member>`** and **`rub down`** do what they say. Plain
  `tmux attach` also works, because these are ordinary tmux sessions.
- **The board** opens on what needs you across every project (permission questions first, then
  what is running, then what is quiet). A project is a deck of its agents beside the lead's room;
  a conversation takes most of the screen beside one collapsible sidebar (needs you, spaces and
  projects, agents with the lead first), under one thin session head. Phones get one screen at a
  time, with the sidebar as a drawer behind the head's menu button and a badge when something needs
  you. Usage, versions, settings and the rub console are one menu or the command palette away.
  Write to one session, or to the lead
  with `@member` / `@all` mentions; each session's final replies are kept in its thread. A
  session's state (Working, Waiting on me, Ready to review, Idle, Stopped, Offline, Stale,
  Rate-limited, Unknown, Starting) comes from Claude Code hooks, liveness checks and Rubban's own
  record of what it stopped, always with where it came from and how old it is. The real session
  opens on request: its terminal (if you turn it on), one switch from the conversation, or, while the session's
  latest hook says Claude Code's Remote Control is connected, its Claude app link. Remote Control
  is off unless you turn it on, per project, member or conversation, or from the board in a
  running conversation.
- **Multilingual** from the start: English and Arabic (full right-to-left layout) ship today.
  All text lives in a shared catalogue under `i18n/`.

## Projects, conversations and history

(Added by the 002 branch. Decisions: [D-23 to D-27](docs/decisions.md). Platform facts, each
labelled MEASURED / INFERRED / GUESSED: [specs/002-spaces-and-history/research.md](specs/002-spaces-and-history/research.md).
Command details: [contracts/cli.md](specs/002-spaces-and-history/contracts/cli.md).)

**Projects.** Several workspaces ("projects" on the board) can run at once under one service and
one board address. **Home** lists every project with its state and how many sessions need you; a
**switcher** moves between them. `rub up`, `rub down` and `rub status` act on one project, or on
all with `--all`; `rub project list` shows them. At most one running conversation holds a folder,
across all projects (exit code 4 otherwise). Projects share no context.

**Spaces** group projects on Home and in the switcher, for organising only. They live in
`<config>/spaces.toml` (see [examples/spaces.example.toml](examples/spaces.example.toml)); manage
them with `rub space list|add|rename|rm|move`. Removing a space never removes a project.

**Conversations are durable records.** Each one is bound to a Claude Code session id that Rubban
chooses at launch (MEASURED: `--session-id` honoured, Claude Code 2.1.304, 2026-10-20). From a
member or the lead you can:

- see the **history by date**, newest first, across stops and restarts;
- **resume** one (`rub conv resume`): Claude Code restores the conversation, model and permission
  mode (MEASURED, same run). Resumable is checked, never assumed: Rubban only looks that Claude
  Code's transcript file exists (it never opens it), and shows `available` as a candidate, not a
  promise. A failed resume is shown as failed;
- **branch** one (`rub conv branch`) through Claude Code's own fork (MEASURED);
- start a **related** conversation with the same member (`rub conv new --related CONV`);
- **stop** one (`rub conv stop`). The record stays.

Rubban keeps only your messages and each session's final replies as its record. It never reads
Claude Code's transcripts.

**Search and organise.** Rename, pin, archive (a running conversation must be stopped first) and
clear a conversation; `rub conv rename|archive|unarchive|clear`. The board adds a timeline and a
**⌘K palette** (Ctrl+K elsewhere) that searches titles and Rubban's records, including Arabic
(MEASURED: SQLite FTS5, 2026-10-20). It does not search Claude Code's own history, and says so.
Clearing removes Rubban's record only; Claude Code's history is untouched.

**Presets and project settings.** A preset (`[[presets]]` in the workspace file) is a saved set
of start settings (mode, model, brief, side windows), shown in full before use. There is no
permission setting in a preset. The owner sets, per project, how long the record is kept
(`max_age_days`, default 365; `max_messages` per conversation, default 2,000) and whether the
board may start conversations (`board.start_conversations`; when off, start, resume and branch
only from the CLI): `rub project set --max-age-days N --max-messages N --board-start on|off`.

**Plan mode.** "Plan first" starts a conversation with Claude Code's `--permission-mode plan`
(MEASURED). A badge shows the mode last reported by a hook, with its source and age. Plan
documents are shown on the board **for the lead only**: Claude Code's `plansDirectory` setting
works only inside the project root, and a path outside it falls back to `~/.claude/plans`
(MEASURED: docs and host test, 2.1.304, 2026-10-20). The lead's folder is Rubban's, so the lead
(including every cross-repo plan) gets documents. A member's plan conversation shows its plan
through the session's final replies and the review mark; Rubban does not read `~/.claude/plans`.
You can mark a plan or reply **reviewed**. Approval itself stays in the session. **Start
implementation** is offered once a plan is reviewed: it lists, per member, the plan conversation
holding that folder, asks for one confirmation, stops those plan conversations (records kept) and
starts normal ones with the reviewed plan as an unsent draft. Each member's outcome is reported
separately. `rub conv new --lead --plan --with MEMBER` starts the lead's plan and linked member
plans from the CLI.

**The project brief.** Instructions plus reference documents for the lead and for the members
you choose. Every save is a new **revision**; `rub brief show|edit|add-doc|rm-doc`. The brief is
**ticked per member** (`rub member set MEMBER --brief on|off`, shown by `rub status
--show-config`), delivered with `--append-system-prompt-file` and `--add-dir` (MEASURED); nothing
is written into a member folder. A conversation records the revision it started with and shows an
**older-brief notice** when the brief has moved on. A resumed conversation may keep its first
instructions until Claude Code compacts its context (MEASURED), and Rubban can't tell which it
follows now.

**Separate copies.** A member can opt in (`rub member set MEMBER --worktrees on`, an explicit,
recorded choice shown with what it allows). A conversation may then run in a separate working
copy. **Claude Code makes the copy** (`--worktree <slug>`, created under the member's
`.claude/worktrees/`; MEASURED), so the member repo shows an untracked `.claude/` folder, and
Rubban never edits `.gitignore`. Before the first use you see where the copy will go and confirm.
**Rubban never creates, cleans, merges or deletes a copy**, and stopping or archiving says where
it stays: it is yours to keep or remove. Branching a copy conversation runs in that same copy, which must be free; branching into a
*new* copy is refused (not measured, so not offered).
Rubban runs no git commands.

## Conversations as tickets

(Added by the 011 branch. Decisions: [D-29 and D-30](docs/decisions.md). Command details:
[specs/011-conversation-tickets/contracts/cli.md](specs/011-conversation-tickets/contracts/cli.md).)

**One piece of work, one conversation.** Every conversation now has a reference such as `XY-12`
(the project's prefix and a number) and the agents taking part in it. Each agent's part is a
**thread** with its own reference (`XY-12-<member>`), and each runs as its own Claude Code
session. Opening a conversation on the board shows only its agents; "Show all agents" lists the
rest. `rub ticket list|show|new|add|remove|rename|close|reopen|archive|clear` do the same from the
CLI, and `rub conv` takes a thread reference too.

**Agents start when called.** `rub up` starts the lead only (`--only <member>` or
`--all-members` start members now). A member joins a conversation when you mention it, add it,
or approve the lead's request. By default the lead asks you first (a request in Needs you); turn
on **Lead may add agents** for a project (`rub project set --lead-may-add-agents on`) or one
conversation (`rub ticket set <ref> --lead-may-add-agents on`) to let it bring free members in
itself. A member busy in another conversation always waits for your choice. The lead asks by
running `rub ticket request-agent <member>` through its Bash tool, under your own permission
rules: Rubban adds no allow rule, so you may allow `Bash(rub ticket request-agent:*)` yourself.

**Several conversations in one folder.** A member busy elsewhere can **switch** (its other
threads stop) or **run alongside** in the same folder, up to `[tickets] folder_limit` running
conversations per folder (default 3). Each shows a warning naming the others and whether each may
change files, from what Rubban saw (plan mode, or a file-changing tool now); it says "be careful
asking for changes here" when two or more may.

**Titles that settle.** A conversation is titled from your first message, then by its first
thread's own replies (each of its first three may end with a `[[title: …]]` line, kept in the
reply as written), then the title stays. Renaming it yourself always wins.

## Starting without a project, and onboarding

(Added by the 012 branch. Decisions: [D-31 to D-34](docs/decisions.md). Command details:
[specs/012-workspace-onboarding/contracts/cli.md](specs/012-workspace-onboarding/contracts/cli.md).)

**Start and stop.** `rub up` (or `rub serve`, in the foreground) starts the board only and prints
its address; no agent starts and `claude` and tmux are not needed yet. Start a project from Home,
or with `rub up -w <project>`. `rub down -w <project>` stops that project and leaves the board up;
`rub down --board` stops the board and leaves agents running; `rub down --all` stops everything
(`--keep-service` keeps the board); plain `rub down` only lists what runs.

**Setup link.** With no account yet, `rub up` prints a one-time link,
`http://127.0.0.1:<port>/-/setup#<secret>`, to the terminal only. Open it within 15 minutes to
create the owner account (it works once); a wizard then walks you through your first project.
`rub user add <name>` still works. Like the rest of the board, the link is for your own machine or
private network: never expose it to the public internet.

**Folders to scan.** `rub folders add|rm PATH` and `rub folders list` name the folders the
wizard scans for candidate agents. Rubban reads only what your own user can read, and never
credential folders.

**Readiness.** `rub doctor [-w <project>] [--json]` (and Settings) reports which tools are found,
too old or missing, grouped by what needs them (the board, starting agents),
the board's listening address, and per folder whether Claude Code **has run there before** (seen
before / not yet / unknown, with its source and when it was checked). It reports; it never
blocks.

**Agents and the lead.** `rub member rename|archive|restore|relocate|refresh|rm` and
`rub project archive|restore|rm` act only on what is stopped. Removing keeps the records readable,
labelled "removed". The lead runs in Rubban's own folder by default; choose another with
`rub lead folder PATH` (`--rubban` to go back, or `rub init --lead-folder`). Rubban warns about a
clash with an agent's folder and writes nothing into the chosen one. The lead's roster travels in
its appended prompt. Plan documents are not shown for a lead in a chosen folder.

**Danger zone.** `rub purge-removed` deletes the kept records of removed agents and projects.
`rub reset` stops everything and deletes everything Rubban stores, back to first start; your
folders and Claude Code's data are never touched. Each asks you to type a confirmation word (on
the board, also your password).

## Session actions

(Added by the 006 branch. Platform facts, each labelled MEASURED / INFERRED / GUESSED:
[specs/006-session-actions/research.md](specs/006-session-actions/research.md).)

**Saved prompts.** Reusable prompts, shared per project, member and the lead. Tapping one fills
the box; nothing is sent until you press Send. The only slash command allowed is `/compact`.

**Images.** Attach PNG, JPEG, GIF or WebP files, 10 MB each, up to 5 per message. They are kept
in Rubban's own state folder, never in a member's folder. The message names each image's
absolute path, so the agent may ask your permission to read it (MEASURED, Claude Code 2.1.306,
2026-10-21). Images follow the conversation's retention and are removed when it is cleared.

**Retry.** While a session is Rate-limited, **Retry** sends "continue", only when you press it.
Rubban never retries on its own.

**Compact.** Types `/compact` into an idle session. Refused if something is already typed in the
session's input box.

**Restart.** Stops the session and resumes it with the same settings. Refused while a permission
request waits, and refused before stopping if the conversation could not come back.

**Session lock.** A lock is per conversation. While it is on, every board route that types into
the session is blocked, including permission answers, interrupt and Remote Control. Stop,
Restart, Resume, the terminal and the Claude app still work. The board shows who locked or
unlocked it, and the timeline records it. A `/clear` in the terminal carries the lock to the new
conversation.

## Following the agents' work

(Added by the 004 branch. Platform facts, each labelled MEASURED / INFERRED / GUESSED:
[specs/004-follow-agent-work/research.md](specs/004-follow-agent-work/research.md).)

**Progress line.** While an agent works, its tile shows "Last: <tool> · N tools · elapsed". It
names tools only, never a tool's input or output. If the data has stopped arriving, the line is
shown as stale rather than as live.

**Replies as Markdown.** An agent's reply is rendered with headings, lists, code, tables and
links; links open in a new tab. Raw HTML is shown as text and images are never loaded: they appear
as their alt text or link. Your own messages stay plain text. **Copy** copies the reply exactly
as written.

**File chips.** A file an agent names inside its own folder (or its separate copy) becomes a
chip. It opens in the side pane, or in a sheet on a phone. Video, audio, images and text preview
inline, PDFs open in a new tab, and everything else downloads. Rubban never serves a file outside
that folder, one reached through a link, or a hidden or credential file. It always serves the file
as it is now, never a cached copy.

**Open on this computer.** Offered only when the board is opened on the same machine as the
service and you turned on `[board] open_locally` in the service config. If a local reverse proxy
sits in front of the board, list it in `trusted_proxies`.

Handoffs between sessions and several lead conversations are waiting for a maintainer decision.

## Workbench tools

(Design and platform facts: [specs/007-workbench/research.md](specs/007-workbench/research.md).)

The workbench is a set of optional panes around a session on the board (files the agent named,
pull requests, memory files and a partner shell), opt-in per project through the `[board.tools]`
table in the project's config.

Each tool is off by default. The project owner turns it on, per project, in **Project settings →
Tools**, and every change is recorded. A tool that is off is absent from the session head's menu.

**Files.** The files an agent named, with their versions. Rubban never copies a file, so only the
current version opens; older ones are shown as missing.

**Notes.** Pin notes on an image, a video frame, a text preview or a PDF page. **Send N notes**
sends one plain message through the normal guarded message path; nothing is sent before you press
it. The Approved and Needs changes marks are never sent.

**PRs & CI.** The owner's own `gh`, read only, run with one fixed command. Rubban passes no token,
and refreshes at most once a minute while the pane is open.

**Memory.** Read only: `CLAUDE.md`, `CLAUDE.local.md`, `.claude/CLAUDE.md`, `AGENTS.md` and Claude
Code's auto-memory for the folder. Credential files are never read, and content that looks like
credentials or a symlinked or hard-linked file is not shown. If the folder can't be told apart
from another, only the instruction files are listed.

**Partner shell.** Owner only, and needs `[terminal]` enabled. Your own login shell in the member
folder, on a separate tmux server: "Your shell, not the agent's". Rubban never types into it, and
`rub down` ends it.

Browser preview and Ask Rubban are waiting for a maintainer decision.

**rub console.** Owner only, and needs both `[console] enabled` and `[terminal] enabled` in the
service config. The sidebar's foot menu (or, anywhere, the command
palette) opens a terminal at a `rub>` prompt for the project
you are viewing: type rub commands without `rub` (`status`, `member set web --brief on`), with
Tab completion and `help`. It is not a shell: pipes, `;`, `$`, globs and anything that is not a rub
command are refused before they run. `use PROJECT` switches project, `use -` clears it. Each line
is recorded without its output: `rub console log`. It ends after the terminal's idle time, when
you sign out, when the service stops or restarts, or with `exit`.

## Usage and status

(Added by the 008 branch. Platform facts, each labelled MEASURED / INFERRED / GUESSED:
[specs/008-usage-status/research.md](specs/008-usage-status/research.md).)

The session head's menu, the agent tiles, the sidebar's foot popover and the **Usage** page show,
per session: context
used, lines added and removed, Claude Code's own cost estimate, the model and effort, the 5-hour
and weekly plan windows with their reset times, and the reset time of a Rate-limited session.
The cost estimate is **off by default** per project; turn it on with **Show cost** in the
project's settings. Days are attributed to when Claude Code reported them.

**Where it comes from.** Claude Code's documented status-line input (fields MEASURED on 2.1.306,
2026-10-21), read through a small Rubban wrapper added to each session's launch settings. The
owner's own status line still runs and shows exactly as before. If the owner turned the status
line off, uses a kind Rubban can't pass through, or managed settings set one, Rubban adds
nothing and the board shows "—".

**What it never does.** It reads no transcripts, calls no Anthropic API, runs no git commands,
keeps no price tables and fetches nothing from a third party. The owner's own status-line
command is the owner's own code and sits outside Rubban's network guarantee.

`rub status --show-config` shows the outcome and which settings layer decided it, never the
command text.

## Desktop app

(Added by the 015 branch. Full guide: [docs/desktop.md](docs/desktop.md).)

On macOS, `Rubban.app` (Apple silicon) shows the board in its own window, with a Server menu and
a menu-bar icon that start, stop and restart the board's server and can start it when you sign
in. On Ubuntu 26.04 a `.deb` installs a tray icon that shows the server's state; clicking it starts
the server if needed and opens the board in your browser (no tray menu yet: the rest is
`rub server` and `rub autostart`). Quitting the app or stopping the server never stops your agents. Its pieces also work
from the command line:

- **`rub server`** `show | listen | trust | untrust | block | unblock | public-url |
  require-https | access | restart | reset-network` edits what the board's owner-only **Server settings** page edits
  (listening address, trusted proxies, access mode). A proxy on another machine:
  [deploy/README.md](deploy/README.md#a-reverse-proxy-on-another-machine).
- **`rub autostart`** `status | on | off` registers the server to start at login (a per-user
  LaunchAgent on macOS, a systemd user unit on Linux), showing the file and command first.
- **`rub --version`** prints the version.

## Releases

Releases are made by release-please from Conventional Commits and attach both desktop apps with
checksums: see [docs/releasing.md](docs/releasing.md).

## Requirements

- macOS on Apple silicon, or Ubuntu 26.04 on x86-64; tmux ≥ 3.6, Python ≥ 3.14, uv (the
  [desktop app](docs/desktop.md) bundles its own Python). Windows is not supported (no tmux, no
  Unix sockets); a Windows browser can still open the board.
- Node.js with npm, to build the board once after cloning (the build output is not in the repo)
- Claude Code ≥ 2.1.303, signed in by you (needed when you start a project's agents, not to start
  the board)
- Nothing else for the in-browser terminal: it is part of the board and uses tmux

## Install

### Quick start from a fresh clone

```bash
git clone <repository-url> rubban && cd rubban
(cd board && npm ci && npm run build)   # builds the board into src/rubban/service/static
uv tool install .                        # installs `rub`; the built board ships inside the package
rub up                                   # starts the board and prints a one-time setup link
```

Build the board **before** `uv tool install .`: the build output is git-ignored, so a fresh clone
has no board until you build it, and an install made without it has no web page to serve.

1. Open the setup link `rub up` printed (it works once and expires after 15 minutes). Choose a
   username and a password of at least 12 characters, and type it twice. That account is the
   owner. Prefer the terminal? `rub user add <name>` creates the first account on the host.
2. The wizard walks you through your first project: it checks the computer (tmux, Claude Code),
   asks which folders Rubban may look inside (it never opens credential folders and writes
   nothing in your repositories), finds candidate agents, lets you review each one and choose the
   lead's folder, then creates the project. The CLI alternative is `rub init <workspace-root>`.
3. Start the project from the board's Home, or with `rub up -w <project>`. Starting agents needs
   `claude` and tmux and runs your own signed-in Claude Code.

Rubban keeps its settings and records in your user's config and state folders (on macOS,
`~/Library/Application Support/rubban`; set `RUBBAN_CONFIG_DIR` and `RUBBAN_STATE_DIR` to put them
elsewhere, for example to try it in a throwaway folder). Nothing private is written in the
repository.

**Starting over.** `rub reset` (or Settings → Danger zone) stops every project and deletes all of
Rubban's records and project files, keeping only `rubban.toml` and your private denylist. It never
touches your repositories. The next `rub up` prints a new setup link.

### Updating

After `git pull`, rebuild the board and reinstall, then restart the board so it loads the new
code. Agents keep running when only the board stops:

```bash
(cd board && npm ci && npm run build)
uv tool install --reinstall .
rub down --board && rub up
```

The first start after an update migrates the database in place. Keep a copy of the state folder
first if you want a way back.

The board listens on `127.0.0.1:8420` by default. To reach it from other devices on your LAN or
VPN, set `listen.host = "private"` (loopback plus every private address of this machine), or put
it behind your own reverse proxy: see [docs/reverse-proxy.md](docs/reverse-proxy.md).
"Private" means a private address range, not a network you trust: on café or hotel Wi-Fi, a
carrier's shared address range or a VM bridge, the board's sign-in page is reachable by everyone
on that network. On a laptop that roams, list your VPN address instead (e.g.
`host = ["127.0.0.1", "<your VPN address>"]`).
Never expose it to the public internet.

### tmux and Claude Code

Rubban turns on `allow-passthrough` for its own Claude Code windows only, so Claude Code's
notifications and progress bar reach your terminal when you `rub attach`. It never changes tmux
settings that affect your other sessions. The board's own terminal already sends Shift+Enter as a
new line, whatever your tmux says. For Shift+Enter to insert a new line when you `rub attach` from
your own terminal (rather than send), add Claude Code's recommended lines to `~/.tmux.conf` yourself, then run
`tmux source-file ~/.tmux.conf`
([Claude Code: configure tmux](https://code.claude.com/docs/en/terminal-config#configure-tmux)):

```bash
set -s extended-keys on
set -as terminal-features 'xterm*:extkeys'
```

Ctrl+J, or `\` then Enter, inserts a new line everywhere, including the board's terminal.
Rubban's sessions always use Claude Code's classic renderer, even if your own settings choose
fullscreen: Rubban reads the pane's scrollback, which fullscreen replaces. Your other Claude Code
sessions keep your choice.

### The board's terminal

Off unless `[terminal] enabled`. It is the board's own terminal (xterm.js) in the page, joined to
the session's tmux pane by the service: one tmux control-mode client per open view, which ends with
the view and never ends the session. Nothing extra to install. It keeps its connection and
history when the window changes size, and when you switch to the conversation and back; it
reconnects by itself after a drop and never sends what was typed while disconnected.

Known limits (facts from the code and `specs/016-quiet-board-solid-terminals/research.md`, 2026-11-04):

- **One size for a session.** With several viewers, the one that typed last sets the size; the
  others see it scaled or letterboxed and are told.
- **A window you split by hand** (tmux `split-window`) shows its active pane only (by design of the bridge, which follows one pane).
- **Option on macOS types characters** (for example `å`) and does not act as Meta. (INFERRED: the
  board does not turn on xterm's Option-as-Meta setting; not checked on every keyboard layout.)
- **Rebuilding a view** (reload, reconnect, a viewer that fell behind) restores the screen, the
  history tmux holds (up to 5000 lines) and the input modes. Browser scrollback from before a
  reload is gone. If the program was in the alternate screen (a full-screen program), the main
  screen behind it is restored, proven on 3 of 3 reloads with real Claude Code. Claude Code's own
  clipboard request (OSC 52) reaches the clipboard while the terminal has focus, and text you select
  is copied by the board itself, subject to the browser's permission. A slow device is resynchronised visibly, with the service's memory bounded.
- **Side by side**: from a session's menu, up to four agents' terminals in the main area, per device (not on a phone). Ctrl+] moves on to the next pane's head, and Tab from there enters it.
- **Arabic**: the terminal stays left-to-right and unshaped; the message box is the way to write
  right-to-left.

Next steps:
- [specs/001-rub-mvp/quickstart.md](specs/001-rub-mvp/quickstart.md): a full end-to-end walk-through.
- [docs/example-workspace.md](docs/example-workspace.md): a worked example.
- [examples/](examples/): placeholder configs.

## Principles

The project constitution is [.specify/memory/constitution.md](.specify/memory/constitution.md).
In short:

1. **Official CLI only.** Rubban never calls the Anthropic API, never uses the Agent SDK, and
   never reads, stores or proxies Claude credentials or session tokens.
2. **Members are not Rubban's to change.** It runs no git write operations in member repos and
   writes nothing into a member without your explicit opt-in.
3. **One member, one context.** Each session starts in its own folder, so it loads only that
   member's rules.
4. **Your permissions stand.** Rubban never passes a permission bypass and never answers a
   permission prompt by itself. If you turn it on, the board can pass on *your* "Allow once" or
   "Deny" for one pending command, shown exactly as Claude Code asks it.
5. **Truthful state.** What isn't known shows as unknown, with its source and age.
6. **Real sessions only.** Every view is the live session itself, never a re-implementation.
   The board keeps only your messages and each session's final replies, as a record (plus the
   lead's plan documents and review marks, the 002 plan exception).
7. **Documented interfaces first.**
8. **Private by default.** The board sits on loopback, requires sign-in for everything, and has
   the terminal off.
9. **Generic tool, specific config.**
10. **Public-safe repository.** No personal data, hostnames or credentials, enforced by
    pre-commit scans.
11. **Multilingual and right-to-left from the start.**
12. **A board for every screen.** Phone, foldable and desktop.

## Development

```bash
uv sync                                     # Python deps (uses UV_PROJECT_ENVIRONMENT if set)
uv run pytest -q                            # unit, contract, integration, safety
cd board && npm ci && npm run build         # builds into src/rubban/service/static
RUBBAN_PYTHON="uv run python" npm run e2e   # every screen size at once, each on its own demo
```

See [CLAUDE.md](CLAUDE.md) for contributor rules.

## The Rust port (preview)

[rust/](rust/README.md) holds a port of the service, the CLI, the hook forwarders and the desktop
app to Rust. It serves the same board on the same HTTP and WebSocket contract and opens the same
configuration and database, so you can try it on an existing install and go back. It is a
preview: macOS only for now, and less tested than the Python app. New features land there; the
Python app gets fixes only, and may be retired once the port has caught up (decision D-44). The safety gates that
guard the Python service (sign-in on every route, permission rules) do not check the port yet. Each release carries both
apps, the port's as `Rubban-Rust-<version>-macos-arm64.zip`.

## Licence

Apache License 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE). Copyright 2026 Ibdaa Solutions;
created by Abdulkareem H. Ali. Licences of what the board and the apps bundle are in
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

Rubban is an independent project. It is not affiliated with, endorsed by or sponsored by
Anthropic. Claude and Claude Code are trademarks of Anthropic, PBC.

To report a security problem, see [SECURITY.md](SECURITY.md).
