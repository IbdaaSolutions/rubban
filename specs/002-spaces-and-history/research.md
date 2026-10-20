# Research — 002-spaces-and-history

Phase 0 for [plan.md](./plan.md). Facts are labelled **MEASURED** (source + date), **INFERRED**
or **GUESSED** (Constitution VII). The 001 research ([../001-rub-mvp/research.md](../001-rub-mvp/research.md))
and `docs/research.md` still hold; this file adds what 002 needs. Ideation inputs (Codex, Claude
Fable, 2026-10-19/20) are folded in; their platform claims were re-checked where marked.

## Platform facts

| # | Question | Answer | Label |
|---|----------|--------|-------|
| F1 | Can Rubban fix the Claude session id at launch? | `--session-id <uuid>` is honoured (a UUIDv7 works); hooks report exactly that id. | MEASURED (help + S1 host test, 2.1.304, 2026-10-20) |
| F2 | Resume and fork | `--resume=<id>` restores the conversation (memory test passed); `--resume=<id> --fork-session --session-id=<new>` gives exactly `<new>`, `source` `fork`, origin untouched. | MEASURED (S1 host test, 2.1.304, 2026-10-20) |
| F3 | What does a resume restore? | Conversation, model, agent, permission mode (plan included); **not** `--settings`, `--mcp-config`, `--add-dir`, `--plugin-dir`, which must be passed again. A resume runs the hooks of the freshly passed `--settings` and keeps the conversation's name (`session_title`) without `--name`. | MEASURED (docs/sessions via Fable; S1/S2 host tests, 2.1.304, 2026-10-20) |
| F4 | Appended system prompt on resume | `--system-prompt-snapshot <on\|off>`: the appended prompt is recorded on the conversation's first request and "every later request and resume sends the record as-is, even when a later launch passes different text, until the conversation is compacted". | MEASURED (`claude --help`, 2.1.304) |
| F5 | File variant of the appended prompt | `--append-system-prompt-file=<path>` is accepted and its text applies; `--add-dir=<folder>` lets the session read files there. | MEASURED (S4 host test, 2.1.304, 2026-10-20) |
| F6 | Plan mode at launch | `--permission-mode` choices: acceptEdits, auto, bypassPermissions, manual, dontAsk, **plan**. | MEASURED (`claude --help`, 2.1.304) |
| F7 | Where plan documents go | `~/.claude/plans/` by default, or `plansDirectory`, **a path resolved relative to the project root; a path outside the project root falls back to `~/.claude/plans`** (docs/settings-reference). Via `--settings`, `"./plans/<x>"` in a Rubban-owned working folder (the lead's) works; an absolute Rubban path for a member repo is ignored. | MEASURED (docs 2026-10-20; S3 host tests, 2.1.304) |
| F8 | Current permission mode | Every hook payload carries `permission_mode` **except SessionStart** (absent there). | MEASURED (S1/S3 runs, 2.1.304, 2026-10-20) |
| F9 | Separate working copies | `-w, --worktree [name]` creates `<repo>/.claude/worktrees/<name>` on branch `worktree-<name>` (locked); hooks report the copy as `cwd`; `--session-id`, `--name <member>-<slug>` and `--worktree <slug> --resume <id>` work. The member repo then shows an untracked `.claude/` folder. | MEASURED (S5 host test, 2.1.304, 2026-10-20) |
| F10 | Extra folders | `--add-dir` grants tool access, "doesn't discover most `.claude/` configuration" there, and is **not** read-only. | MEASURED (docs/cli-reference; research 2.11) |
| F11 | Listing sessions from outside | `claude agents --json [--all] [--cwd <path>]` prints active sessions (interactive and background) as JSON; docs call it the supported way to read session state from outside. No command lists **past** sessions of a folder. | MEASURED (help 2.1.304; docs/agent-view via Fable) |
| F12 | New conversation inside a session | `/clear` fires `SessionEnd` (`reason` = `clear`) for the old `session_id`, then `SessionStart` (`source` = `clear`) with a new `session_id` and the same `session_title`. Resume and fork report `source` `resume` / `fork`. | MEASURED (interactive tmux run and S1, 2.1.304, 2026-10-20) |
| F13 | Transcript location | `~/.claude/projects/<real path of cwd with non-alphanumerics → '-'>/<session-id>.jsonl` (real path: `/tmp` → `/private/tmp` on macOS); a fork gets its own file; format unstable; cleaned after `cleanupPeriodDays` (default 30) or `claude purge`. | MEASURED (docs/sessions; S6 host test, 2.1.304, 2026-10-20) |
| F14 | Full-text search with Arabic | SQLite 3.53.4 (Python 3.14 bundle) FTS5 with `unicode61 remove_diacritics 0` matches Arabic words and English prefixes. | MEASURED (local, 2026-10-20) |
| F15 | UUIDv7 | `uuid.uuid7()` works (D-06). | MEASURED (local, 2026-10-20) |

## Decisions

### R1 — A conversation is Rubban's; the Claude session id is a fact about it

- **Decision**: `conversation` is a new entity with its own UUIDv7. Each launch belongs to one
  conversation. **New**: Rubban generates the Claude session id (UUIDv7) and passes
  `--session-id`, so the binding is known before the first hook (no race). **Resume**:
  `--resume <claude_session_id>`. **Branch**: `--resume <origin id> --fork-session --session-id
  <new>`; if spike S1 shows `--session-id` is ignored with a fork, the branch binds from its first
  verified SessionStart (001 R3 path) instead.
- **Rationale**: FR-001/FR-002/FR-013. Conversation identity survives renames, restarts and
  `/clear`; the Claude id is what resume needs.
- **Alternatives**: keying by member name (001; breaks FR-005); reading transcripts to list
  sessions (VII, unstable F13).

### R2 — Hooks bind by launch, and route by Claude session id

- **Decision**: the hook forwarder gets `--launch <launch_id>` next to its secret; the service
  binds an event to exactly that launch and verifies the token against that launch's hash. 001
  envelopes without a launch id keep binding the old way until relaunched.
- **Rationale**: several running conversations per member (US8) and several projects (US3) make
  "the member's current launch" ambiguous. The secret still proves the sender.
- **Routing within a launch**: after `/clear` one launch carries two Claude sessions with the same
  secret. Every event is attributed through `launch_conversation` by its `session_id`; an unknown
  session id is dropped unless it is a verified SessionStart (which opens the new conversation). So
  a delayed Stop of the old session is stored in the old conversation (Constitution VI: never one
  session's text in another's record). Observations carry `claude_session_id` for the same reason.

### R3 — tmux layout: one member session, one window per conversation, per-viewer views

- **Decision**: keep `rub_<ws>_<member>` (side windows stay shared). The conversation working in
  the member's own folder runs in window `claude` (001 compatible: attach, terminal, composer).
  Conversations in separate copies run in windows `wt-<slug>`. `launch_record.tmux_window`
  already stores the window. The lead stays `rub_<ws>_lead`.
- **Viewing a specific window** (Codex review): 001 attaches terminals to the tmux *session*, which
  shows whatever window is current. 002 attaches every viewer (web terminal, `rub conv attach`)
  through a short-lived grouped session (`new-session -t <session> -s <view> ` +
  `select-window -t <window>`, `destroy-unattached on`), so each viewer sees its conversation's
  window and two viewers never switch each other. Composer and screen checks already address
  `session:window`.
- **Alternatives**: one tmux session per conversation (breaks `rub attach <member>` and doubles
  side windows).

### R4 — Several projects: per-project locks, per-folder claim

- **Decision**: remove the host-wide active-workspace lock (`launch/lock.py`). Add:
  - a per-project start/stop lock (`<state>/locks/<ws>.lock`, flock) so two `up`/`down` of the
    same project serialise;
  - the **folder claim**: a row per running conversation keyed by the folder's real path, with a
    unique index; a start inserts the claim in the same transaction that creates the launch
    record, so two concurrent starts cannot both win (FR-012, SC-006). Claims are released when
    the reconciler sees the pane dead or the launch end.
- The service already watches every workspace with running launches (runner.py); the board's
  "current workspace" (today `lock.holder`) becomes an explicit project in each API path.
- **Alternatives**: filesystem lock files inside members (II forbids); one service per project
  (two board addresses, contradicts FR-020).

### R5 — Launching moves into a shared module the service can call

- **Decision**: extract the launch sequence from `cli/session.py` into `launch/conversation.py`
  (`start`, `resume`, `branch`, `stop`), used by both the CLI and the service. Every call goes
  through `authorize(user, action, target)` with new actions `conversation.start|resume|branch|
  stop|rename|archive|clear`, `project.start|stop`, `brief.edit`, `space.edit`. Each outcome is
  recorded in `lifecycle_event` (FR-017).
- **Rationale**: FR-010, FR-017, FR-024: board and CLI must behave identically.

### R6 — Resumability is checked, never assumed

- **Decision**: resumability is `available` only when all hold: (a) the conversation has a bound
  Claude session id; (b) the installed Claude Code is at or above the resume minimum; (c) the
  transcript path (F13) is a non-empty regular file readable by the user, checked with `stat` /
  `os.access` only, never opened, honouring `CLAUDE_CONFIG_DIR`. `available` is a **candidate
  signal**, not a guarantee (an existing file can still be corrupt or incompatible), and the board
  labels it that way. If the projects folder is missing or unreadable the answer is **unknown**.
  A resume that fails at launch sets `no` with reason `failed` and the observed cause.
- **Consequence for SC-007**: the guarantee is "never `available` for never-bound, expired,
  deleted, empty, directory-valued or unreadable paths", plus "every failed resume is shown as
  failed, never as running".
- **Rationale**: FR-013, SC-007, Constitution V and VII (existence check is the minimal use of an
  unstable layout; isolated in `launch/resumable.py`, degrades to unknown).
- **Alternatives**: always offering resume and letting it fail (violates V); parsing JSONL (VII).

### R7 — Plan mode and plan documents

(Updated after the Codex review: plan files are captured per conversation as versions with their
own retention; see data-model `plan_version`.)

- **Decision**: "Plan first" adds `--permission-mode plan`. The badge shows the latest
  `permission_mode` from a verified hook, with source and age. For plan conversations the
  per-launch `--settings` sets `plansDirectory` to `<state>/plans/launch/<launch_id>/` (per launch,
  because `/clear` can move a launch to a new conversation). On each verified Stop and on board
  open, the newest new-hash file is copied into `plan_version` for the conversation the routing
  rule names (≤ 256 KB; larger truncated with a notice; ≤ 20 versions). Versions expire by the
  project's age limit on read and in a 10-minute reconciler sweep, independent of new messages;
  clear deletes them. "Reviewed" marks point at a reply id or a plan version hash (FR-042,
  FR-045).
- **Spike S3** confirms the setting name and that both member and lead plans land there; if it
  fails, plan documents are not shown and only plan replies are (spec fallback), recorded at G-gate.

### R8 — Brief delivery

- **Decision**: the editable brief lives in config (`<config>/briefs/<ws>/instructions.md` and
  `docs/`). Each change creates an immutable snapshot `<state>/briefs/<ws>/<rev>/`. The lead's
  folder (Rubban-owned) imports the current snapshot from its generated CLAUDE.md. A member with
  the brief ticked is launched with `--append-system-prompt-file <snapshot>/instructions.md`
  (spike S4; fallback `--append-system-prompt "<text>"`, capped at 16 KB) and
  `--add-dir <snapshot>/docs` when there are documents. The conversation records the revision.
  Snapshots are verified by hash before each launch and rebuilt if a session edited them (F10).
- **Rationale**: FR-050–FR-053; nothing is written in a member; III holds because the tick is
  explicit, per member, visible in `rub status --show-config`.
- **Caveat** (F4): a resumed conversation keeps its first instructions until compaction; the
  board explains it (US6 scenario 4). `--system-prompt-snapshot off` is not used (prompt-cache
  cost, GUESSED). Therefore the revision a conversation **started** with is immutable, each launch
  records the revision it was **given**, and "outdated" compares the started revision; Rubban never
  claims which instructions are in effect.

### R9 — Search

- **Decision**: one content table `search_doc` (integer rowid; one row per retained message and
  per conversation title) feeding an FTS5 external-content table, tokenizer
  `unicode61 remove_diacritics 0` (F14); triggers keep both in sync, so clear, retention and
  renames change the index in the same transaction (FR-031). (Codex review: an external-content
  FTS table needs one content table with integer rowids.) Queries are parameterised and
  run through a quoting helper (no raw FTS syntax from users). Results paged (50).
- **Alternatives**: LIKE scans (too slow for SC-004); an external index (new dependency).

### R10 — Retention per project

- **Decision**: `[history] max_age_days = 365`, `max_messages = 2000` in each workspace TOML
  (D-23), applied on write and read as in 001. A conversation shows "older messages removed" when
  any of its rows were pruned (`pruned_at` on the conversation).

### R11 — Migration from 001 (schema v9)

- **Decision**: one migration creates the new tables and the search index, then:
  - one conversation per distinct (workspace, member-or-lead) found in **either** `room_message`
    threads **or** member/lead `launch_record` rows (so message-free sessions get one too), origin
    `migrated`, title from the member name (the lead's from a catalogue key on display), times
    from its rows;
  - every member/lead launch → a `launch_conversation` row for its bound session id (or a
    placeholder row without one); auxiliary-window launches get none;
  - the conversation's `claude_session_id` = the bound id of its most recent launch (what a
    resume should continue); older ids stay on their `launch_conversation` rows;
  - every message → its (workspace, thread) conversation;
  - a `folder_claim` for each launch with `ended_at IS NULL`; the reconciler's first tick
    releases any whose pane is dead.
  No message is created; counts are asserted equal.

### R18 — One policy check for board-originated launches

- **Decision**: `launch/conversation.py` takes `origin = board | cli` on every entry point (new,
  resume, branch, related, project start, implement, lead plan with members) and refuses
  `board` launches with `board_start_disabled` when the project's `board.start_conversations` is
  false (FR-018). Tested per entry point.

### R19 — From plan to implementation

- **Decision**: "Start implementation" lists, per chosen member, the plan conversation that holds
  its folder; after one confirmation it stops those plan conversations (records, plan versions and
  reviews kept), then starts normal conversations with the reviewed plan as an unsent draft. Each
  member reports `started`, `stop_failed` or `start_failed` separately; nothing is retried
  silently; a lifecycle `implementation_started` links the lead's plan conversation to the new ones.
  A plan conversation cannot be switched to normal mode by Rubban (resume restores plan mode, F3;
  mode switches stay in the session, Constitution IV).

### R12 — Separate working copies (US8)

- **Decision**: only for members with `worktrees = true`. Start = `claude --worktree <slug>
  --session-id <id> --name <member>-<slug>` with cwd = member path, in window `wt-<slug>`. The
  folder claim uses `<member>/.claude/worktrees/<slug>`. Rubban never runs git, never removes the
  copy (Constitution II v1.5.0). **Spike S5**: flag combination, the messaging name format
  (`-` is a legal slug character; confirm the address works), resume of a worktree conversation
  (`--worktree <slug> --resume <id>`).

### R13 — Dates, i18n, RTL

- **Decision**: groups computed on the board with `Intl.DateTimeFormat` / `Intl.RelativeTimeFormat`
  in the viewer's time zone; month labels from locale data; no language-code checks (XI). New keys
  go into every locale in the same change; Arabic by the i18n-specialist (D-16).

### R14 — Live updates across projects

- **Decision**: the existing WebSocket gains a `project` field on every event plus a
  `summary` event (per project: state, needs-you count, last activity). Home and the switcher
  listen to summaries for all projects; the open conversation gets full events. Same p95 target
  (SC-005 of 001).

### R15 — Sessions Rubban did not start

- **Decision**: optional, version-gated reader of `claude agents --json --cwd <folder>` (F11) to
  warn "another session is working here" before a start. Its absence or failure yields no warning
  (never a false "free"). It never blocks a start on its own.

### R16 — Spaces

- **Decision**: `<config>/spaces.toml` holds ordered spaces and their project names; a project in
  no space is "Unassigned". Deleting a space edits only this file.

### R17 — Titles

- **Decision**: first line of the first user message, trimmed to 80 characters on a grapheme
  boundary (no model call, FR-032); renaming sets `title_source = user`. The lead's migrated
  conversation is titled with the catalogue's "Lead room" concept on the board (key), not stored text.

## Spikes (early tasks, each with a recorded MEASURED result)

| Id | Question | Fallback if it fails |
|----|----------|----------------------|
| S1 | `--session-id` + `--name` on new; `--resume <id>` restores mode; `--resume --fork-session --session-id` honoured; `/clear` SessionStart fields | Bind branches from SessionStart; treat `/clear` by `session_id` change only |
| S2 | Stop + resume keeps the messaging address (`--name`) and hooks via regenerated `--settings` | Pass `--name` again (already planned); document |
| S3 | `plansDirectory` via `--settings` puts member and lead plan files in Rubban's folder | Plan documents not shown; plan replies only |
| S4 | `--append-system-prompt-file` accepted | `--append-system-prompt` text, 16 KB cap |
| S5 | `--worktree <slug>` with `--session-id`, `--name`, then `--resume`; hook `cwd` | US8 ships disabled, recorded at its gate |
| S6 | Transcript-existence check matches resumability over 5 cases (fresh, resumed, forked, deleted, `CLAUDE_CONFIG_DIR` set) | Show resumability as unknown, never "yes" |

## Spike outcomes (2026-10-20, Claude Code 2.1.304; tests in `tests/host/test_spike_*.py`)

| Id | Result | Consequence |
|----|--------|-------------|
| S1 | PASS: fixed id, resume, fork with fixed new id; name survives resume | R1 as designed; branches bind by the id Rubban passes. |
| S2 | PASS: regenerated `--settings` hooks run on resume | Per-launch settings and secrets (R1, hook-ingest contract). |
| S3 | **Partial**: works only inside the project root | Plan documents are captured for conversations whose working folder Rubban owns (**the lead**, including every cross-repo plan). Member plan conversations show their plans through final replies and the review mark; capturing member plan files from `~/.claude/plans` would need a further Principle VI amendment — **deferred to the maintainer**. |
| S4 | PASS | `--append-system-prompt-file` (no 16 KB argv fallback needed). |
| S5 | PASS (copy is locked; repo shows untracked `.claude/`) | US8 as designed; the board's first-use notice also says the repo will show `.claude/` as untracked and that Rubban never edits `.gitignore`. |
| S6 | PASS for fresh/resumed/forked/purged; real path required | `resumable.py` resolves the real path before mangling. Empty/dir/unreadable cases are unit-tested. |

### F-sender — who sent a cross-session message (2026-10-20, Claude Code 2.1.304)

MEASURED on the maintainer's host: the `from` of `<cross-session-message from="…">` (001 E21) is
not the sender's name but its socket, `uds:<dir>/<pid>.sock`, where `<pid>` is the sending Claude
Code process. Rubban starts that process directly in its tmux pane, so the pane's process id
names it (`#{pane_pid}` matched the lead's and two members' sockets). Ingest therefore stores
`message:<name>` for the lead or a member of the same project, else `message:`; the socket path is
never kept. The format is undocumented, so a mismatch only loses the name (Constitution VII).

### F-rc — Remote Control inside a running session (2026-10-20, Claude Code 2.1.304)

From the official docs (code.claude.com/docs/en/remote-control, read 2026-10-20) and `claude --help`:

| Question | Answer | Label |
|----------|--------|-------|
| Can it be turned on in an already-running interactive session? | Yes: `/remote-control` (alias `/rc`), with an optional name that sets the session's title (`/remote-control My Project`); it carries the current conversation over. | MEASURED (docs) |
| Is there a confirmation? | Until the account accepts it once, a dialog appears first: **Enable Remote Control** or **Never mind** (Esc = Never mind, asked again next time). | MEASURED (docs) |
| What does the session show? | While connected, the footer shows an `/rc active` indicator, hidden when the terminal is too narrow. The CLI's in-session form is not documented to print the session URL; running `/remote-control` again opens a status panel with the URL and a QR code. | MEASURED (docs); the indicator's exact text on screen GUESSED until seen on the host. **Superseded by the measurements below.** |
| Can it be turned off in the session? | Only through that status panel ("lets you disconnect Remote Control while your local session keeps running"). No one-line off command is documented. | MEASURED (docs) |
| Does a pasted `/remote-control <name>` run as the command? | The composer delivers text as one bracketed paste, then Enter (E16). That Claude Code runs a pasted slash command like a typed one is not documented. | GUESSED: to check on the host before relying on it. **Superseded by the measurements below.** |
| Can a user setting turn it on regardless of Rubban? | `remoteControlAtStartup: true` in `~/.claude/settings.json` (or `/config` → "Enable Remote Control for all sessions") auto-connects every interactive session. Project and local settings may only set `false`. Whether a `false` in Rubban's `--settings` file outranks a user `true` is not documented. | MEASURED (docs); precedence over `--settings` GUESSED. **Superseded by the measurements below**: general precedence is documented (see F-tui); the `false`-outranks-`true` case is INFERRED from it. |
| CLI flags | `--remote-control [name]`, `--remote-control-session-name-prefix <prefix>`. | MEASURED (`claude --help`, 2.1.304) |

Not measured against a live session at first: starting a real `claude` would use the maintainer's
account. Measured since, on the maintainer's own lead session (Claude Code 2.1.304, 2026-10-20),
after the maintainer turned it on from the board:

| Question | Answer | Label |
|----------|--------|-------|
| Does a pasted `/remote-control <name>` run as the command? | Yes. The conversation then shows `❯ /remote-control lead` and, under it, `  /remote-control is active · Continue here, on your phone, or at https://claude.ai/code/session_<id>`: the same line as the startup banner (001 research E17). | MEASURED |
| Is the footer's `/rc active` usable to tell it is on? | No. A custom status line pushed it to the far right, cut to `/r`; the docs also say it hides in a narrow terminal. Rubban reads the conversation's own lines instead: the latest "is active" or "disconnected" line decides; with neither in the scrollback tmux still holds, the state is what the launch started with only if the whole scrollback is still there (next rows), else **unknown** (Principle V). **Superseded** (2026-10-20): the state now comes from the hook signal (next table); Rubban no longer reads these lines. | MEASURED |
| What does `/remote-control` show while connected? | A status panel at the bottom of the screen, blank lines aside: `Remote Control` / `This session is available in the Claude mobile app and at https://claude.ai/code/session_<id>.` / `Disconnect this session` / `Show QR code   Scan with your phone to open this session` / `❯ Continue` / `Enter to select · Esc to continue`. The cursor starts on **Continue**. | MEASURED |
| How does it turn off? | Up, Up puts `❯` on **Disconnect this session**; Enter disconnects and prints `  ⎿  Remote Control disconnected.` under `❯ /remote-control`. Esc closes the panel with no change. | MEASURED |
| Does a reconnect keep the link? | No: `/remote-control lead` again gave a new `session_…` id. The board's link follows the latest "is active" line. | MEASURED |
| Name | The name passed with `--remote-control`, `/remote-control` or `--name` titles the session on claude.ai and in the app (docs: "Session names"); Rubban keeps `--name` as the member (its messaging address) and passes a chosen title with `--remote-control=<title>` or `/remote-control <title>`. | MEASURED (docs) |
| At which columns are these lines? | With `tmux capture-pane -J`, on the maintainer's lead pane: the typed command's echo starts at column 0, `❯ /remote-control lead`; the banner is indented exactly two spaces, `  /remote-control is active · Continue here, on your phone, or at https://claude.ai/code/session_<id>`; the disconnect line is `  ⎿  Remote Control disconnected.` (two spaces, `⎿`, two spaces), directly under `❯ /remote-control` at column 0. Claude Code indents a reply's continuation lines two spaces after `⏺ `, and a tool's output about five spaces after `  ⎿  `. So conversation text never reaches column 0: Rubban requires these exact columns (echo at column 0, banner and disconnect at two spaces), and a reply or tool output quoting the lines never counts. **Superseded** (2026-10-20): the state now comes from the hook signal (next table); Rubban no longer reads these lines. | MEASURED (2026-10-20, Claude Code 2.1.304, capture-pane -J) |
| What is the first line of a session's scrollback? | Claude Code's welcome box: the line with its logo reads `Claude Code v<version>` (e.g. ` ▐▛███▜▌   Claude Code v2.1.304`). Rubban counts a scrollback as whole only when tmux has dropped nothing (`history_size < history_limit`) **and** that line is among its first 5 non-blank lines (5 is GUESSED); only then is silence "off" for a launch started without Remote Control, or a banner near the top its startup banner. **Superseded** (2026-10-20): the state now comes from the hook signal (next table); Rubban no longer reads these lines. | MEASURED (host, Claude Code 2.1.304, 2026-10-20) |
| Does `/clear` remove what was printed before it? | Yes. On a throwaway session (2.1.304, tmux 3.7c, 2026-10-20), `/clear` left `history_size` at 0, printed the welcome box (`Claude Code v2.1.304`) again at the top, then the echo `❯ /clear` at column 0. So the welcome box alone does not prove the scrollback holds the whole session: Rubban also requires no column-0 `❯ /clear` echo (`/reset`, `/new` as aliases: INFERRED) before reading silence as **off**; otherwise **unknown**. That the echo stays in the scrollback after later turns is INFERRED. **Superseded** (2026-10-20): the state now comes from the hook signal (next table); Rubban no longer reads these lines. | MEASURED |
| A session started with `--remote-control` where the user types before the startup banner prints? | Its banner then sits under the first prompt line, so it is not taken as the startup banner (a reply could quote it there) and the session stays **unknown** until a `/remote-control` echo with its banner, or a disconnect, is seen. Honest by Principle V; not a false "on" or "off". **Superseded** (2026-10-20): the state now comes from the hook signal (next table); Rubban no longer reads these lines. | INFERRED (from the matching rule above; not measured) |
| How far from the top of the scrollback may the startup banner sit? | Rubban accepts a banner with no command above it only among the first 30 non-blank lines of a complete scrollback (`_RC_STARTUP_LINES`), below Claude Code's welcome box and above its first column-0 prompt (`❯ `) or reply (`⏺`) line, so a reply quoting the banner never counts. **Superseded** (2026-10-20): the state now comes from the hook signal (next table); Rubban no longer reads these lines. | GUESSED (not measured; a startup banner further down reads as unknown, never as on) |

Then measured on a throwaway session (Claude Code 2.1.304, 2026-10-20, hooks given with
`--settings`), against the docs (code.claude.com/docs/en/env-vars and hooks, read 2026-10-20). This
is what Rubban's Remote Control state rests on now (maintainer: "a simple mapping between sessions
and whether or not remote-control is enabled for them"):

| Question | Answer | Label |
|----------|--------|-------|
| How does a hook learn whether the session has Remote Control? | `CLAUDE_CODE_BRIDGE_SESSION_ID` is set in hook command (and Bash tool) subprocesses while the session has an active Remote Control connection, and removed when the connection ends. Its value is `session_<id>`, the same id as in the session's `https://claude.ai/code/session_<id>`. | MEASURED (docs: env-vars, hooks) |
| Does it follow the live connection? | Yes. Launched with `--remote-control=name`, the UserPromptSubmit and Stop hooks saw the session's own id, matching its banner; after "Disconnect this session" in the `/remote-control` panel, later hooks saw it unset. | MEASURED (throwaway session, 2.1.304) |
| Can a hook see a value that is not its own session's? | Yes: the SessionStart hook saw an **inherited** value, the id of the Claude Code session that launched it (the variable leaks through the environment). So Rubban starts every Claude window as `env -u CLAUDE_CODE_BRIDGE_SESSION_ID <argv>`, whatever the tmux server or the launching process carries (`tests/integration/test_tmux_driver.py`). | MEASURED (throwaway session, 2.1.304) |
| How Rubban uses it | `rub-hook` forwards the value as `rc_session` only in the documented form (`^session_[A-Za-z0-9]{8,64}$`), never to the spool. The service keeps, per launch and in memory only, what the latest live hook proven by the launch's secret said: on with `https://claude.ai/code/<id>`, off without it, with that hook's event and time as the card's source; unknown before any such hook since the service started. After the board types an on/off command the card says "requested" until a hook received after it. | Design (contracts: hook-ingest, service-api) |
| Is the id there at SessionStart for a session started with `--remote-control`? | Not known: the connection may not be up yet when SessionStart runs. Rubban treats a SessionStart without the id as saying nothing for such a launch (never "off"). | INFERRED (not measured) |
| Does any hook fire when `/remote-control` is run or its panel is used? | Not measured; a local command is not a prompt, so none is assumed. The board's "requested" therefore lasts until the session's next hook (usually its next turn). | INFERRED |

### F-tui — Renderer, tmux passthrough and extended keys (2026-10-20, Claude Code 2.1.304, tmux 3.7c)

Sources: code.claude.com docs, terminal-config ("Configure tmux") and settings-reference (`tui`),
fetched 2026-10-20; the tmux 3.7c man page.

| Question | Answer | Label |
|----------|--------|-------|
| Which values does the `tui` setting take? | `"default"` and `"fullscreen"`. | MEASURED (docs settings-reference, fetched 2026-10-20) |
| What does fullscreen do to the screen? | It draws on the terminal's alternate screen with its own virtualized scrollback. | MEASURED (docs terminal-config, fetched 2026-10-20) |
| Does `tmux capture-pane` then still hold the conversation? | No: the history is not in tmux's scrollback. This is why Rubban launches with `"tui": "default"` (hook-ingest contract). | INFERRED from the two rows above; not measured against a fullscreen session |
| Is `allow-passthrough` a server or a window option? | A window/pane option. Rubban sets it per Claude window with `set-option -w` and leaves the server and global value unchanged. | MEASURED (tmux 3.7c man page; `tests/integration/test_tmux_driver.py`: Claude windows `on`, a side window unset, global `off`) |
| Is `extended-keys` a server or a window option? | A server option. Rubban does not set it, because that would change the user's other tmux sessions. | MEASURED (tmux 3.7c man page) |
| Does `--settings` outrank the user's settings? | Documented order: managed > command line > project local > shared project > user. | MEASURED (docs settings-reference; `docs/research.md` section 4.3) |
| What does `allow-passthrough on` trade away? | With it on, the program in the pane can send DCS-passthrough sequences straight to the terminal attached to the window (the user's terminal, or the board's web terminal). The pane program is Claude Code, which renders tool output itself rather than handing a tool's raw bytes to the terminal, so a command's output cannot use passthrough on its own. Kept because Claude Code's docs advise it for tmux; set per Claude window only (row above). Rubban requires tmux 3.7 or later (`versioncheck.py`), which has the option. | INFERRED (that Claude Code never forwards a tool's raw escape sequences is not measured) |

### F-esc — What an interrupted turn shows (Claude Code 2.1.303 / 2.1.304)

| Question | Answer | Label |
|----------|--------|-------|
| After the board's Interrupt (one Escape while Working), what shows? | Rubban reports `interrupted` only when `Interrupted · What should Claude do instead?` newly appears at the bottom of the screen with the input prompt under it and no dialog, else `uncertain`. 001 research E27 measured that line after an Escape that **denied a permission dialog**, not one that stopped a working turn; that the same line follows an interrupted turn is assumed. If it differs, the result is `uncertain`, never a false `interrupted`. | INFERRED (from E27) |
| What shows while a turn runs (the evidence Interrupt needs)? | A spinner line above the input box: an animated symbol, a word ending in `…`, then its time and tokens, e.g. `✻ Brewing…`, `✻ Jitterbugging… (6s · ↓ 82 tokens)`. There is no "esc to interrupt" text. Throwaway session, Haiku, 2026-10-20. Claude Code's own conversation marks at column 0 (`⏺` a reply, `❯` typed input, `⎿` a tool's output) are never the spinner's symbol, so a line such as `⏺ Thinking…` does not count (review W-A). Which dialogs `_DIALOG` was checked against: permission (`Do you want to proceed?`, `Esc to cancel`), trust (`Yes, I trust this folder`) and edit (`Do you want to make this edit`), from E27. | MEASURED (2.1.304) |
| Does a hook say that an interrupted turn ended? | No. Claude Code's hooks reference says Stop "does not run if the stoppage occurred due to a user interrupt", so after an Interrupt nothing from the session ends the turn and the card would stay Working. When Rubban itself sees the turn stopped (`interrupted`, above), it records `turn_interrupted_by_board` (source `board:interrupt`) for the open turn, which ends it; `uncertain` records nothing. Not yet measured on a session. | INFERRED (hooks docs) |
| Which pickers must Interrupt never press Escape into? | Any numbered choice under Claude Code's cursor at the bottom of the screen (U+276F then `1.`), as the permission dialog shows one (E27, measured). Claude Code's plan-approval dialog ("No, keep planning" would be its Escape answer) and its question picker are assumed to number their choices the same way; not yet measured. Interrupt refuses with `dialog_showing` whenever one shows, even with a spinner line above it. | INFERRED (from E27) |
| What does the input box show between a pasted `/remote-control` and its Enter? | Not measured. The board sends it only when the box starts with the pasted command (nothing typed before it, review W4); anything after it, such as an argument hint, is allowed. If a draft was there, the command is left in the box after it, unsent (`not_submitted_draft`). | GUESSED (check on the host) |
| Is the spinner hidden while a question Rubban does not know (an option picker with no permission hook) is open? | Assumed, not measured. Interrupt sends Escape only while a spinner line is on screen (`shows_working`); with none it refuses with `no_working_line` and sends nothing, so if a picker shows no spinner it is never cancelled. If a picker can show one, Escape could cancel it: not observed. | INFERRED (not measured) |

## Version gates (Constitution VII)

Minimums are recorded in `versioncheck.py` per capability after the spikes (all present in
2.1.304): `session_id_flag`, `resume`, `fork_session`, `plan_mode`, `append_prompt_file`,
`worktree`, `agents_json`. A missing capability refuses that action with a catalogue message
(FR-083); `rub up` stays at 001's minimum (2.1.303).
