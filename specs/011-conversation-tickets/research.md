# Research: Conversations as tickets

Labels follow `docs/research.md`: **MEASURED** (source + date), **INFERRED**, **GUESSED**. Code
facts are from `main` at `acf886e` (2026-10-22). Items marked *host test* are measured by a task
before anything depends on them (Constitution VII).

## T1 — What "the code today" assumes

| # | Fact | Label |
|---|------|-------|
| T1.1 | A conversation is one row bound to one Claude session id (`conversation`, schema v9); `title_source` ∈ first_message, user, migrated is a CHECK, so a new value needs a table rebuild. | MEASURED (store/db.py:200-230) |
| T1.2 | `folder_claim.folder` is the PRIMARY KEY: one running conversation per folder (D-26). Claimed in the launch transaction (launch/conversation.py:234-248), released on end/reconcile, moved on /clear and /resume (ingest.py:378, 414). | MEASURED |
| T1.3 | `--name` is `member or "lead"` (or `member-worktree`) and is the cross-session messaging address. | MEASURED (launch/argv.py:76; docs/research.md 1.2) |
| T1.4 | tmux session is `rub_<ws>_<member>`, window `claude` (or `wt-<slug>`). The launch lock is per name (`launch-<ws>-<name>.lock`). `find_session_launch`, `running_in_window`, `live.thread_conversation`, `repo.thread_conversation` all pick **one** launch per member. | MEASURED |
| T1.5 | v2 hook routing verifies a launch by its hook token and `launch.name == env["member"]`; v1 binding compares `session_title` to `launch.name`. | MEASURED (ingest.py:296-306, 452-484) |
| T1.6 | Stop replies are recorded into `room_message` with `conversation_id`, by session id through `launch_conversation`. Attribution is already by session, never by text. | MEASURED (ingest.py:309-384, 522-547) |
| T1.7 | `rub up` starts every member, then the lead. No per-member autostart setting. | MEASURED (cli/session.py:88-139; launch/project.py:98-133) |
| T1.8 | The lead's roster is its folder's `CLAUDE.md`, rewritten on every lead launch; one lead folder per project. | MEASURED (launch/lead.py:41-89) |
| T1.9 | Room mentions are prefixed as `@m ` text to the lead only; the lead relays with `SendMessage` (lead_template.md). Rubban does not route. | MEASURED (service/app.py:1638-1685) |
| T1.10 | Progress = current tool name and count, recomputed from stored `tool_started/tool_completed` observations (tool names only). Permission mode is on `launch_record` with its event. | MEASURED (service/live.py:81-109; ingest.py:784-790) |
| T1.11 | Board threads are keyed by `"room"` or member name in the live feed (`threads`, `meta`); ThreadList always lists every member. | MEASURED (live.py:647-690; board ThreadList.tsx:49) |
| T1.12 | Project settings live in the workspace TOML, changed under `lock.config` by `rub project set` and the board's settings. | MEASURED (cli/project.py:130-160) |

## R1 — Ticket identity and references

- **Decision**: a `ticket` row with a UUIDv7 `id` (D-06 style) plus an immutable per-project
  `number`. The human reference is `<PREFIX>-<number>`; the prefix lives in project config
  (`[tickets] prefix`), defaults to the initials of the slug's words split on `-`/`_` when there are 2–4 words, else the slug's first two letters; upper-cased, letters only (`my-web-app` → `MWA`, `rubban` → `RU`), and must be unique among configured projects (checked on load and
  on change). Numbers come from a `ticket_counter` row per project, incremented in the same
  transaction that creates the ticket; never reused (cleared tickets keep their number).
- **Thread reference**: the starting thread = bare ref; others `<ref>-<member>`; further threads
  of the same agent in the same ticket (after `/clear`, a new start) `-2`, `-3`. Stored once on
  the conversation (`thread_ref` suffix), never recomputed from a member's current name.
- **Rationale**: readable aloud, sortable, unique per project without coordination (Codex
  agreed); UUID stays the key so renames and migrations never break links.
- **Alternatives**: random `1083-XY` (not sortable, harder to say); global counter (couples
  projects); ref as primary key (breaks on prefix change).
- **Prefix change**: allowed; old refs keep resolving through `ticket_prefix` (old prefix →
  project, then the number). INFERRED need: people paste old refs into notes.

## R2 — Roster and the left pane

- **Decision**: `ticket_agent(ticket_id, agent, …)` with `agent` = member slug or `''` for the lead
  (members can never be named `''`; `lead` stays a reserved name). Removal sets `removed_at`; a
  re-add clears it. Every add, remove, request and decision is a `ticket_event` row (kind, agent,
  user, source; no text).
- The live feed's `view` message gains `ticket`; `threads`/`meta` are then keyed by roster agent
  for that ticket (`room` for the lead, member slug otherwise), each resolved to **that ticket's**
  conversation, not "the member's running launch". `cards` stay project-wide (Needs you must stay
  project-wide, FR-018) and each card gains `conversation`, `ticket` and `thread_ref`.

## R3 — Several running conversations in one folder (D-26 change)

- **Decision**: rebuild `folder_claim` with `conversation_id` as primary key and a non-unique
  index on `folder`. `claim_folder` runs inside the existing `BEGIN IMMEDIATE` launch transaction
  and refuses when (a) the folder already has `[tickets] folder_limit` claims (default 3, 1–8) →
  `folder_held`, or (b) the same ticket already has a running conversation for that agent →
  `already_in_ticket` (FR-020). The lead's folder is included.
- **tmux**: one tmux session per member stays (`rub_<ws>_<member>`); each running thread gets its
  own window named by the ticket ref (`t-RB-1083`; worktree conversations keep `wt-<slug>`). Every
  "one launch per member" lookup in T1.4 becomes "the launch of this conversation"
  (`conversation.live_launch` already exists). Stopping one thread kills its window only; the
  session goes when its last window does (`rub down` still kills the whole session).
- **Launch lock**: per `(ws, session name)` instead of per member, so two tickets can start the
  same member concurrently while the folder count check stays transactional.
- **Rationale**: windows keep `tmux attach -t rub_<ws>_<member>` working for the user
  (Principle VI) and match how worktree copies already share a member session.
- **Alternatives**: a tmux session per thread (more sessions in `tmux ls`, breaks the documented
  attach name); keep the PK and use worktrees only (rejected by the maintainer: "multiple agents
  on same working dir").

## R4 — Session names as thread addresses

- **Decision**: `--name` becomes the thread's address: `RB-1083` for the starting thread,
  `RB-1083-backend` for others (worktree: `RB-1083-backend-<slug>`). `launch_record` gains
  `session_name`; hook verification compares `env["member"]` with the launch's **member** (as
  today) and v1 binding compares `session_title` with `session_name`. `/clear` keeps the name (it
  is the same process), so a `-2` thread keeps the address of the launch.
- *Host test H1*: two sessions in one folder named `RB-1-api` and `RB-2-api`; `ListAgents` shows
  both; `SendMessage(to="RB-2-api")` reaches only the second. Also names with upper case, digits
  and hyphens are accepted by `--name` and by `SendMessage`. Until H1 passes, FR-025 is not
  claimed. Fallback if upper case is refused: lower-case the address (`rb-1083-backend`), keep the
  displayed ref upper case.
- Remote Control title defaults to the same name (argv.py:79-84): the Claude app shows ticket
  refs, which helps.

## R5 — How a session proposes a title (FR-031)

- **Decision**: a marker line in the **final reply** that the Stop hook already delivers. The
  starting thread is told (launch instructions, R7) to end its first three replies with one line
  `[[title: <short title in the user's language>]]`. Ingest looks only at the last non-empty line
  of a recorded reply of the starting thread, only while `title_settled = 0`, only for replies 1–3,
  only when the ticket's title source is not `user`. The reply is stored and shown **exactly as
  received** (XI: conversation text is never altered); the board shows the marker line as text.
- Title rules (FR-034): the proposal is the marker's text without the spaces around it, kept
  exactly (directional marks included; display isolates it). Ignored, never altered, when empty,
  over 200 characters or containing a control character. `title_from_text` is not reused for
  proposals (it strips line whitespace). Never parsed as Markdown.
- **Rationale**: no model call by Rubban (I), no transcript (VII), no new tool or dependency; the
  source is the field VI already allows.
- **Alternatives**: an MCP tool (`--mcp-config`) — documented, but a new server process and
  dependency, and every call would hit a permission prompt; `rub ticket title` via Bash — same
  prompt per title; Claude Code's own session title — only `session_title` on SessionStart, which
  is the `--name` we set (docs/research.md 4.7), so unusable.
- *Host test H2*: the marker survives as the last line of `last_assistant_message` (no trimming by
  Claude Code), Arabic included.

## R6 — How the lead asks for an agent (FR-014)

- **Decision**: the lead runs `rub ticket request-agent <member>` through its Bash tool. The
  command reads the launch id and hook token from its own environment (the session's env, set by
  Rubban at launch and inherited by Bash), and accepts the request only when they verify against
  a **running lead launch**; the ticket is that launch's ticket (no ticket argument to forge).
  - Setting off (default): writes an `agent_request` (pending) that appears in Needs you; waits up
    to `--wait` seconds (default 100, under the Bash tool's 2-minute default) and prints one line:
    `joined <address>`, `declined`, or `pending <request ref>` (ask again with
    `rub ticket request-agent --status <ref>`).
  - Setting on: adds the agent and starts (or resumes) its thread at once, then prints
    `joined <address>` — **only when the agent is not running for another ticket**.
  - Busy agent (running for another ticket): the request always waits for the user, whatever the
    setting, and the user's confirmation chooses switch or run alongside (FR-020: both are
    confirmed). The setting never authorises shared-folder concurrency.
- The Bash call itself goes through the user's own permission rules. Rubban adds **no** allow
  rule (Principle IV); the user may allow `Bash(rub ticket request-agent:*)` themselves, and the
  docs say so.
- **Alternatives**: marker in the reply (only at turn end, so the lead cannot continue in the same
  turn); MCP tool (new dependency, same permission prompt).
- *Host test H3*: the Bash tool of a launched session sees Rubban's launch env vars; `rub` is on
  that PATH or is given by absolute path in the instructions (written at runtime, never in the
  repo).

## R7 — Per-ticket instructions

- **Decision**: the lead folder's `CLAUDE.md` keeps the generic part (members list and how
  addresses and requests work). The ticket part (ref, roster with addresses, title marker rule,
  request command) goes into a Rubban-owned per-launch file passed with
  `--append-system-prompt-file`, combined with the brief when the brief is given (one file; Claude
  Code's handling of the flag twice is not measured, so it is not relied on). A member-started
  ticket's starting thread gets the same file (title rule only). Nothing is written into a member
  folder (II).
- Roster changes after launch are not pushed into the session; `request-agent` prints the address,
  and `rub ticket roster` (verified the same way) prints the current roster. Mentions sent from the
  board name the address: the room prefix becomes `@backend (RB-1083-backend)`, which is Rubban's
  own prefix, not the user's text (the user's text stays exact).

## R8 — Shared-folder warning evidence (FR-023, FR-024)

- **Decision**: computed in `live` per running conversation from `folder_claim` rows sharing the
  canonical folder: for each other thread, its ticket ref, agent, and a write state:
  - `read_only`: started in plan mode or last reported `plan` by a hook (with source and age);
  - `changing_now`: the current turn's progress tool is one of `Edit`, `Write`, `MultiEdit`,
    `NotebookEdit` (tool names already stored; nothing new kept);
  - `may_change`: anything else, including `Bash` (can change files; Rubban cannot tell);
  - `unknown`: no fresh signal (stale threshold of 001).
  Level `caution` when ≥ 2 threads in the folder are not `read_only`; else `info`. A send to a
  `caution` thread shows the warning in the composer before sending (no extra confirmation step:
  the maintainer asked to be warned, not blocked).
- Worktree conversations have their own folder, so they never warn against the main folder.

## R9 — `rub up` and the Lead's ticket

- **Decision**: `rub up` starts only the lead; `--only MEMBER` starts a new ticket on that member.
  The lead conversation `rub up` starts makes a **bootstrap** ticket (`ticket.bootstrap = 1`).
  Lists hide a bootstrap ticket that has never had a message or reply row (no `pruned_at`,
  never cleared), no user title and no roster change. Amended after use (2026-10-23): every
  `rub up` left one such ticket behind, so the retention sweep now drops any ticket nothing was
  written in once no session works in it, and gives its number back when it was the newest. Any other ticket is listed, however empty. Terminal-only work is
  safe: Stop replies are recorded whoever typed the prompt (T1.6), so it is not "never used".

## R12 — Thread refs vs addresses, and in-session resume

- **Thread ref** (`thread_ref`) is an immutable label per conversation (`RB-1083-backend-2`);
  `refs/{ref}` resolves to a **conversation** id (and its ticket and agent), so `-backend` and
  `-backend-2` open different records. Live `threads` stay keyed by agent and show that agent's
  latest conversation in the ticket; older ones open by ref or from the agent row's history.
- **Address** is observed: `launch_record.session_name`. `/clear` keeps the process and so the
  address (`RB-1083-backend`) while the thread ref becomes `backend-2`; the board shows both.
- **In-session `/resume`** (ingest.py:391–417 switches the launch to an existing conversation and
  moves its claim): kept, since Rubban cannot stop it. If the resumed conversation belongs to
  another ticket, ingest records a `ticket_event` (`resumed_in`, both tickets), the claim moves as
  today, and invariant breaks (two running threads of one agent in a ticket, a folder over its
  limit) are surfaced as states, never "fixed" by stopping anything.
- **Mentioning a roster member with no running thread** resumes its latest thread when
  resumable, else starts a new one (`-N`), before delivery; busy and full cases as for new
  agents.

## R10 — Migration (schema v19)

- New tables: `ticket`, `ticket_counter`, `ticket_prefix`, `ticket_agent`, `ticket_event`,
  `agent_request`. `conversation` gains `ticket_id` and `thread_ref` (ADD COLUMN, no rebuild).
  `launch_record` gains `session_name`. `folder_claim` rebuilt in place (v20; nothing references it).
- Data step: per project, conversations in `created_at` order become tickets numbered from 1; a
  `plan_member` conversation joins its origin's ticket; every other origin (branch, related,
  after_clear) gets its own ticket except `after_clear`, which joins its origin's ticket (it is
  the same work, F12). Titles copy with source mapped (`first_message`, `user`, `migrated`) and
  `title_settled = 1`. Running conversations keep running; their `session_name` is the old name
  until they next start (the address changes only at a new launch).

## R11 — Board

- Routes: `#/p/<project>/c/<REF>[/<agent>]` opens a ticket (and a thread). `#/c/<uuid>` keeps
  working and redirects to its ticket and thread. Bare `#/p/<project>` opens the last ticket for
  this signed-in user on this device (`localStorage` `rubban.ticket.last.<user id>.<project>`,
  try/catch like `contextHidden.ts`; a remembered ticket that is gone or not visible falls back),
  else the most recent, else New conversation on the Lead (FR-011a).
- ⌘K: a query matching `^\d+$`, `^[A-Z]+-\d+$` or `^[A-Z]+-\d+-[a-z0-9-]+$` (case-insensitive)
  offers "Open RB-1083" first, resolved by `GET /api/v1/projects/{p}/refs/{ref}`.
- Needs you gains a non-card item kind `agent_request` (discriminated `NeedsYouItem`).
- Tests: Vitest for pure helpers (ref parsing, roster ordering, warning text choice), Playwright
  for flows (open by ref, roster pane, request approve, warning, Arabic, phone), axe AA.

## Host results (T001, 2026-10-22, Claude Code 2.1.308, `tests/host/test_spike_ticket_names.py`)

| # | Result | Label |
|---|--------|-------|
| H1 | Two interactive sessions in one git folder, `--name RB-1-api` and `--name RB-2-api`: `ListAgents` from a third session lists both; `SendMessage(to="RB-2-api")` started a turn only in the second (its Stop reply carried the token, the first's did not). Upper case, digits and hyphens accepted. R4 holds; no lower-case fallback needed. | MEASURED |
| H2 | The marker line arrives intact as the last line of Stop's `last_assistant_message`, Arabic included, **once the instruction says the line is data**. Without that, a user-level instruction about how Arabic is displayed can make the session refuse to write it. The title rule in `ticket_template.md` therefore says: plain Unicode as spelled, never through a display helper, never ask permission. | MEASURED |
| H3 | An environment variable set on the `claude` process is visible to its Bash tool (`printenv`). R6's env verification works. | MEASURED |

## Open after planning

- H1–H3 are host tests in Phase 1; if H1 fails (two names in one folder not separately
  addressable), FR-025 and "run alongside" for members are blocked and raised to the maintainer
  before US2 starts.
