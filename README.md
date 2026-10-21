# Rubban

Rubban (CLI: `rub`) runs one real, unmodified Claude Code session per folder of a multi-repo
workspace, each in its own tmux session. A lead session coordinates them through Claude Code's
built-in cross-session messaging, and a small web board shows what every session is doing. You
can open the board from a desk, a laptop or a phone.

Rubban is a personal, local-first tool. It does not replace Claude Code. It starts the official
`claude` CLI you are already signed in to, and stays out of its way.

## What it does

- **`rub init`** scans a workspace root for candidate folders: git repositories, `CLAUDE.md`,
  `AGENTS.md`, `.claude/` and spec-kit setups. You pick the members. Instruction files a member
  would inherit from parent folders are listed, and you choose which ones to keep.
- **`rub up`** starts one `claude` session per member (cwd = the member folder, so it loads only
  that member's rules), each member's side windows (a dev server, for example), the lead, and the
  Rubban service.
- **`rub status`**, **`rub attach <member>`** and **`rub down`** do what they say. Plain
  `tmux attach` also works, because these are ordinary tmux sessions.
- **The board** opens on what needs you across every project (permission questions first, then
  what is running, then what is quiet). A project is a deck of its agents beside the lead's room;
  a conversation sits between a rail of the team and a pane with its live session. Phones get one
  screen at a time with Needs you · Team · Lead · More tabs. Write to one session, or to the lead
  with `@member` / `@all` mentions; each session's final replies are kept in its thread. A
  session's state (Working, Waiting on me, Ready to review, Idle, Stopped, Offline, Stale,
  Rate-limited, Unknown, Starting) comes from Claude Code hooks, liveness checks and Rubban's own
  record of what it stopped, always with where it came from and how old it is. The real session
  opens on request: its terminal (if you turn it on) over the board, or, while the session's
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

## Requirements

- macOS (Apple silicon is the tested platform), tmux ≥ 3.7, Python ≥ 3.14, uv
- Claude Code ≥ 2.1.303, signed in by you
- Optional: ttyd ≥ 1.7.7 for the in-browser terminal

## Install

```bash
uv tool install .      # from a checkout; the built board ships inside the package
rub -h
rub user add owner     # the first board user becomes the owner; prompts for a password
rub init ~/path/to/workspace-root
rub up
```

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
settings that affect your other sessions. For Shift+Enter to insert a new line inside tmux (rather
than send), add Claude Code's recommended lines to `~/.tmux.conf` yourself, then run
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
RUBBAN_PYTHON="uv run python" npx playwright test
```

See [CLAUDE.md](CLAUDE.md) for contributor rules.

## Licence

Not yet chosen. Until a licence file is added, no licence is granted.
