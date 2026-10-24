# Research: Set up and manage projects and agents from the board

Labels follow Principle VII: **MEASURED** (source + date), **INFERRED**, **GUESSED**. Code facts
are from `main` at faf4b03 (2026-10-23).

## T1 — What the code assumes today

| Fact | Where | Consequence for 012 |
|---|---|---|
| `rub up`, `rub serve`, `rub down` resolve one project; with exactly one project they pick it | `cli/common.py` `resolve_workspace_name` | FR-001: `up`/`serve` stop picking; only an explicit name starts a project. |
| `rub down` stops the service after the last project unless `--keep-service` | `cli/session.py` `down` | FR-003 inverts this: the board stops only on `--all` or `--board`. |
| The service already serves every project; its `--workspace` argument is unused (`del workspace`) | `service/runner.py` `serve` | The service can start with no project; the argument becomes optional. |
| `up` checks `claude`/tmux before anything | `cli/session.py` `_check_tools` | Moved after the "board only" branch (FR-001). |
| `Workspace.members` requires at least one member | `config/models.py` (`min_length=1`) | FR-012 relaxes it to "a lead or at least one member". |
| Members are identified by `name` in config and by name in ~15 DB columns (`launch_record.member`, `conversation.member`, `search_doc.member`, `saved_prompt.member`, `usage_daily.member`, `ticket.started_agent`, `ticket_agent.agent`, `ticket_event.agent`, `agent_request.agent`, thread names, session addresses `REF-<member>`) | `store/db.py` | R1 (rename). |
| The lead runs in `<state>/workspaces/<ws>/lead/`; Rubban writes `CLAUDE.md` (roster) and `brief.md` there | `launch/lead.py` `write_folder` | R2: a chosen folder cannot receive either. |
| Lead plans go to `plansDirectory = ./plans/<launch>`, relative to the lead's folder | `launch/settings.py` `plans_directory` | R3: in a chosen folder this would write inside it. |
| Only the last `--append-system-prompt-file` applies; 011 already composes brief + ticket section into one file per launch | `launch/lead.py` `write_prompt` (MEASURED 2026-10-22, 011) | R2 reuses that file for the roster. |
| Inherited CLAUDE.md files are excluded with `claudeMdExcludes` in the per-launch `--settings` file | `launch/settings.py` | R6: the same for a chosen lead folder. |
| `opened_before` checks only that `<claude home>/projects/<encoded path>` exists; nothing in Claude's files is read | `cli/init.py` | R8: readiness reports "seen before", not "trusted". |
| First `create_user` makes the owner (`is_owner` when none exists) | `service/auth` | R5: the setup link reuses it inside one transaction. |
| Discovery: depth 3, skips `node_modules`, `.venv`, `.git`, …; reads only signal entries' existence | `discovery/candidates.py` | R7 adds credential paths and Rubban folders to the skip set, and bounds by count and time. |

## R1 — Agent identity across a rename (FR-017)

**Decision**: each member gets an `id` in the project file (a random slug, written once, never
shown or edited). The runtime DB keeps the member **name** in its columns as today, and a rename
rewrites every name column for that `(workspace, old name)` to the new name in one
`BEGIN IMMEDIATE` transaction, together with the project-file write under the workspace lock.
An `agent_alias(workspace, old_name, agent_id, renamed_at)` row lets old links and old thread
refs (`REF-old`) resolve to the agent's current name. **Names are never ambiguous**: a name held
by an alias or by a `removed_agent` row with kept records cannot be given to another agent of
that project (`name_held`); purging removed records (or retention) frees it.

**Recovery**: a rename writes `<state>/rename-<ws>.json` (`old`, `new`, `agent_id`), then commits
the DB transaction (rows + alias; idempotent: rewriting `old`→`new` again is a no-op), then
replaces the project file, then deletes the journal. Any `manage` call or service start that finds
a journal finishes it (DB step again, file step if the file still has `old`). Failure-injection
tests cut after each step. A rename is **refused while the agent has a
live thread** (its session address is its name; renaming a running session's address is not
possible), the same check as FR-014. `rub member rename` does the same.

**Locks** (see R9 for the ordering): config lock, then the agent's launching lock.

**Rationale**: an id column in every table is a large migration across ~15 tables for one rare
operation; a cascade in one transaction gives the same visible result (history attached, old
links open) and keeps every query unchanged. The id in config is what tells "renamed" from
"removed and a new one given the name" (FR-017): a new member gets a new id, and aliases are
matched by id, so it starts with no history.

**Alternatives**: id columns everywhere (rejected: size, risk, no user-visible gain); renaming
only in config and mapping names at read time (rejected: every query and search index would need
the mapping).

## R2 — The lead's roster without writing in its folder (FR-036)

**Decision**: the roster, the brief text, plan instructions and the ticket section are composed
into the launch's one appended prompt file (`<state>/workspaces/<ws>/launch/<launch>.prompt.md`),
which 011 already writes for the ticket section. The brief is inlined rather than `@brief.md`
imported, so nothing resolves against the lead's folder. This applies to **every** lead, in
Rubban's own folder too: one delivery path, and Rubban's own lead folder no longer needs a
generated `CLAUDE.md`. The brief documents folder is still given with `--add-dir` (Rubban-owned).

The roster text's hash is recorded on the launch; the board compares it with the current
roster and shows "the roster changed since this lead started" (FR-036).

**Rationale**: the file is outside every member and lead folder, already per launch and
owner-only, and already measured as the one appended prompt that applies.

**Alternatives**: keep `CLAUDE.md` for Rubban's own folder and use the prompt only for chosen
folders (rejected: two paths to test, and the roster would differ in how it loads); `--add-dir`
of a Rubban folder holding `CLAUDE.md` (rejected: Claude Code loads additional directories'
`CLAUDE.md` only with an environment opt-in, GUESSED, and it would still be an import by
accident of layout).

**Host test H1** (before use): a lead started in a throwaway folder with its own `CLAUDE.md`
follows both that file and the appended roster (asks the right member by address).

## R3 — Lead plans in a chosen folder (FR-036)

**Fact**: `plansDirectory` resolves relative to the project root, and a path outside it falls
back to `~/.claude/plans` (MEASURED, 002 research F7, docs 2026-10-20, host S3 on 2.1.304).

**Decision**: for a chosen lead folder Rubban MUST NOT set `plansDirectory` to a relative path
(that would write inside the folder). Host test **H2** checks whether a Rubban plans folder given
with `--add-dir` counts as inside the project for `plansDirectory`. If it does, use it. If not,
the lead in a chosen folder sets no `plansDirectory`; Claude Code writes plans to its own default
folder, Rubban does not show plan documents for that lead (plan replies still show, as for any
turn), and the board says so on its plan view. Members are unaffected.

**Rationale**: Principle II forbids writing in the folder; Claude Code's own default folder is
not a member and not Rubban's; showing nothing is truthful (Principle V).

## R4 — Starting and stopping without a project (FR-001 to FR-003)

**Decision**:

- `rub up` with no `-w`: ensure Rubban's folders (`ready_all`), start the service if not running,
  print the board address, and (no account) a setup link. No tool check. `rub up -w <p>` is
  unchanged.
- `rub serve` with no `-w`: the same, in the foreground.
- `rub down` with no project and no flag: print what is running, stop nothing, exit 0.
  `rub down -w <p>`: stop that project; never the board. `rub down --all`: every project, then the
  board. `rub down --board`: the board only (agents keep running, Principle VI). `--keep-service`
  stays accepted with `--all` (stops projects, keeps the board).
- Starting a project from the board is unchanged (002).

**Rationale**: matches the request ("not tied to a project") and makes the board's lifetime
explicit; an independently started board never disappears because a project stopped.

## R5 — The setup link (FR-007, FR-007a)

**Decision**:

- When no owner exists, `rub up` (and `rub serve`) generate a secret of 32 random bytes
  (`secrets.token_urlsafe(32)`), store only its SHA-256 and expiry (15 min) in a `setup_token`
  row (one row; a new one replaces it), and print `http://<address>/-/setup#<secret>`.
- The secret is in the URL **fragment**, which browsers never send to the server, so it never
  reaches access logs or `Referer`; the setup page reads it, removes it from the address bar
  (`history.replaceState`) and sends it only in the body of `POST /api/v1/setup/owner` with the
  user name and password. The page sets `Referrer-Policy: no-referrer`. Opening the page consumes
  nothing.
- The POST runs in one `BEGIN IMMEDIATE` transaction: no owner exists, the hash matches in
  constant time, not expired, not used → create the owner (existing `create_user`), mark the token
  used, start a signed-in session. Otherwise 403 `setup_invalid` / 409 `owner_exists`, creating
  nothing. `rub user add` takes the same write lock, so exactly one owner wins a race.
- The setup routes (`GET /-/setup` static page, `POST /api/v1/setup/owner`) are the only
  unauthenticated routes added; the POST is rate-limited like sign-in (the static page needs no limit: it consumes nothing).

**Alternatives**: token in the query string (rejected: logs, history, referrers); a printed PIN
(rejected: weaker, and still needs a page).

## R6 — A chosen lead folder (FR-035 to FR-039, Constitution III v1.6.0)

**Decision**: `[lead]` gains `folder` (absent = Rubban's own folder, the default and the value of
every existing project) and `inherit` (as members). A launch for a lead with `folder` set: `cwd`
= that folder; `claudeMdExcludes` from its inheritance decisions (R7 of the inherited-files
logic, unchanged); the appended prompt of R2; no write in the folder (SC-003/SC-008 diff test,
host test **H3**: start, one turn, stop; the folder's tree and mtimes are unchanged).

Folder claims (011) are keyed by resolved folder; the lead's threads now take a claim when it runs
in a chosen folder, so an overlap with a member shares that folder's limit (FR-037). Overlap
checks (FR-018a) compare resolved paths: equal, ancestor or descendant, across all projects.

## R7 — Scanning safely (FR-004 to FR-006, FR-005a)

**Decision**:

- Scan folders live in a `scan_folder` table (path, added_by, added_at, source). `rub folders
  add|rm|list` and the board write it. Paths are stored resolved.
- A scan request names a folder; it must resolve inside a scan folder (or the project's own root,
  agent or lead folders). Traversal is **descriptor-based**: the scan folder is opened once, and
  every step below it is opened relative to its parent's descriptor with `O_DIRECTORY |
  O_NOFOLLOW` (`os.open(name, flags, dir_fd=parent)`), then listed with `os.scandir(fd)`; signal
  checks use `os.stat(..., dir_fd=fd, follow_symlinks=False)`. A link is never followed, so a
  path swapped after it was checked cannot redirect the scan (FR-005). Skip-set names are checked
  before opening. This is the pattern `paths.dir_at` already uses for Rubban's folders. The test
  swaps a directory for a link between the check and the open (a hook in the walker).
- Skip set (never entered): the existing `SKIP_DIRS`; Rubban's config and state folders; the Claude
  config folder (`CLAUDE_CONFIG_DIR` or `~/.claude`) (`~/.claude.json`'s folder entries are NOT
  in the set: reading that file would itself break Principle I, and those entries are the user's
  project folders, not credential paths; decided at the Phase 4 review, 2026-10-23); `~/.ssh`,
  `~/.gnupg`, `~/.aws`, `~/.azure`, `~/.config/gcloud`, `~/.kube`, `~/.docker`, `~/.netrc`,
  `~/Library/Keychains`, `~/Library/Application Support/com.apple.TCC`. Hidden folders are never
  candidates (as `rub init`). A test scans a fixture home holding these and asserts no file in
  them is opened (SC-010).
- Bounds: depth 3 (as `rub init`), 5,000 directories, 2.5 s wall time; the result says
  `complete` or `stopped_early` with which bound (SC-005).
- `PermissionError` on a directory → that entry is `refused` (system), never empty; `ENOENT` →
  `missing`.

**macOS privacy (TCC)**: protected locations (Desktop, Documents, Downloads, iCloud Drive,
removable and network volumes) are granted per responsible app. A service started from a terminal
runs with that terminal app as its responsible process, so it inherits the terminal's grants
(INFERRED from Apple's TCC "responsible process" behaviour; checked manually in quickstart Q5).

Q5 not run on this machine: manual check pending.
Rubban never triggers or answers a prompt; a refusal shows "macOS refused access to this folder
for <terminal app>; allow it in System Settings → Privacy & Security → Files and Folders, then
try again".

## R8 — Readiness (FR-025, FR-026)

**Decision**: one `readiness` function used by `rub doctor` (new) and `GET /api/v1/readiness`:

| Group | Checks |
|---|---|
| board | service address and listening mode (`[listen]`) |
| agents | `claude` found, version vs. minimum (existing `versioncheck`); tmux found and version |
| terminal | ttyd found and version (only if `[terminal] enabled`) |
| folders | per agent and lead folder: present / missing / unreadable / refused; **seen before** / **not yet** / **unknown** from `opened_before` (source: "Claude Code's project history") |

"Seen before" is not "trusted": a folder Claude Code ran in was trusted at that time, but the
answer is labelled with its source and age, and never called trusted (Principle V). No Claude
file is read (Principle I). Each line carries `checked_at`.

## R9 — Archive and remove (FR-014, FR-015, FR-021 to FR-024)

**Decision**:

- Project file: members gain `archived_at` (absent = active); the workspace gains `archived_at`.
  `rub status`, Home, switcher and spaces filter archived projects; `rub up -w` refuses them.
- **Locks today** (code): launches take `lock.launching(ws, agent)` (per agent;
  `launch/conversation.py`, `launch/project.py`, `launch/partner.py`); config writers take
  `lock.config(ws)` (`cli/member.py`, `cli/project.py`, briefs); `lock.hold(ws)` is the project's
  up/down lock. **Ordering for 012**: `reset barrier (shared)` → `lock.config(ws)` →
  `lock.launching(ws, agent…)` in sorted order (all agents and the lead for project-level
  actions). Lifecycle actions (archive, remove, rename, relocate, lead folder) take all three;
  every launch takes the barrier and its `launching` lock, then **reloads the project file inside
  that lock** and runs `require_active(ws, member)` on the fresh copy (FR-015), so a `Workspace`
  loaded before an archive cannot launch. Every existing config writer moves to `manage` (same
  locks). A race test archives while a launch holding a stale `Workspace` waits on its lock.
- Lifecycle actions then check live threads (`launch_record` running or starting), side windows
  (tmux), pending `agent_request` rows and claims, and refuse naming them (FR-014).
- Remove: the member leaves the project file; a `removed_agent(workspace, name, agent_id,
  removed_at, removed_by)` row labels its records. Removing a project deletes its project file and
  writes `removed_project(name, prefix, history_max_age_days, history_max_messages, removed_at,
  removed_by)` — its retention as it was — so `sweep_retention` can age its records with no
  project file (it skips unloadable workspaces today), and History lists them read-only under
  **Removed projects** (`GET /api/v1/removed-projects`, `/-/removed/<project>`); its prefix row in
  `ticket_prefix` stays, and creating a project with that name or prefix is refused while
  `removed_project` holds it.
- Retention (existing `sweep_retention`) deletes removed agents' and projects' records when their
  normal age is reached, then the `removed_*` row.

## R10 — Deleting removed records (FR-031)

**Decision**: one `purge_removed(conn)` transaction, per removed agent:
threads (room_message by thread), conversations and their launches' rows (the existing
`_CONVERSATION_ROWS`/`_LAUNCH_ROWS` lists from 011's empty-ticket drop), plans, attachments (rows
and files after commit), file notes, search_doc rows; tickets whose roster is only that agent are
deleted whole; in shared tickets the `ticket_agent` row stays with `removed = 1` and nothing of
its thread remains. Per removed project: every row with that workspace, its state folder, then the
`removed_project` row. Returns counts for the result message.

## R11 — Reset (FR-032, FR-032a)

**Decision**: from the board, the service runs the reset in-process. `rub reset` on the host
first stops the board (as `rub down --board`), then runs the same reset in-process, and leaves the
board stopped (`rub up` starts it in the first-start state). No new IPC. Steps:

1. Write `<state>/reset.json` (`started_at`, `phase: stopping`). While it exists the service
   refuses every mutation, start and scan with 503 `resetting`, and `rub` commands that change
   state refuse with the same reason. **Barrier**: every launch, project-file write, scan and setup
   token issue holds a shared `flock` on `<state>/reset.lock` for its duration; the reset takes it
   exclusively before step 2, which waits for work already under way to finish and blocks new work
   (the service answers 503 when a non-blocking shared attempt fails). The file is the crash
   record; the lock is the serialisation.
2. Stop every project (`project_mod` stop, as `down --all`); verify every Rubban-tagged tmux
   session is gone. If any remains: remove `reset.json`, delete nothing, report which (SC-008).
3. `phase: deleting`: one DB transaction deleting every row of every table (schema kept, version
   kept), then delete workspace files, `<state>/workspaces/*`, plans, spool, attachments, running
   records. `rubban.toml` (host settings: listen, terminal, console) is kept and listed as kept.
4. Remove `reset.json`. Sign-ins are gone with the rows; the board shows first start.

On service start, a leftover `reset.json` in `deleting` is finished; in `stopping` it is removed
and reported in the log and on the board ("a reset was interrupted; nothing was deleted").

**Rationale**: deleting rows instead of the DB file keeps the service's connection valid and makes
the DB part atomic.

## R12 — Board surfaces

- `/-/setup#<secret>` (no sign-in; clean path under the board's own `/-/` space, where no project
  name can be) → the router handles it before any other route, reads and strips the fragment,
  shows the account form, then the wizard at `/-/new-project`. The printed link is exactly this
  path.
- Wizard steps as the spec; the draft lives in `localStorage` keyed by user (try/catch, as
  `lastTicket.ts`), never holding the password or secret.
- Folder browsing uses `GET /api/v1/folders/browse?path=` limited to scan folders, for choosing a
  lead folder, relocating, and adding agents; typing a path is needed only for a new scan folder.
- Project settings gain an **Agents** section (list + actions) and **Lead**; Home gains **Add
  project** and an **Archived** list; Settings gains **Readiness** and **Danger zone**.

## Host tests (before use)

| ID | Question | Test |
|---|---|---|
| H1 | Lead in a chosen folder follows its own CLAUDE.md and the appended roster | `tests/host/test_spike_lead_folder.py` |
| H2 | Does `plansDirectory` accept a Rubban folder given with `--add-dir`? | same file |
| H3 | Start + one turn + stop of a lead in a chosen folder changes nothing in it | same file |

### Host test results (MEASURED 2026-10-23, Claude Code 2.1.309, `tests/host/test_spike_lead_folder.py`)

- **H1 passed**: a lead run in a folder holding its own `CLAUDE.md`, with `--append-system-prompt-file`
  holding a roster, followed both in one reply (R2).
- **H2 failed as the plan allowed**: with `plansDirectory` set to an absolute Rubban folder and that
  folder's parent given with `--add-dir`, the plan was written to Claude Code's default plans folder,
  not to the Rubban folder. A lead in a chosen folder therefore sets no `plansDirectory` and its plan
  documents are not shown (R3).
- **H3 passed**: a turn in the chosen folder left its file list, contents and mtimes unchanged (R6).
  The snapshot used was checked to notice an edited file and a new entry.

## Open after planning

- H2 failed (above): plan documents are not shown for chosen-folder leads (R3); recorded on the board.
