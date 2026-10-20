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

## Version gates (Constitution VII)

Minimums are recorded in `versioncheck.py` per capability after the spikes (all present in
2.1.304): `session_id_flag`, `resume`, `fork_session`, `plan_mode`, `append_prompt_file`,
`worktree`, `agents_json`. A missing capability refuses that action with a catalogue message
(FR-083); `rub up` stays at 001's minimum (2.1.303).
