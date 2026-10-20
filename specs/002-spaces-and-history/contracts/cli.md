# Contract — `rub` CLI (002 additions and changes)

Extends [../../001-rub-mvp/contracts/cli.md](../../001-rub-mvp/contracts/cli.md). All human
output comes from the `cli` catalogue namespace; every read command takes `--json` with stable,
language-neutral output (Constitution XI). `-w/--workspace` keeps its 001 meaning ("project" on
the board; the CLI term stays `workspace` for compatibility).

## Exit codes (changed)

| Code | Meaning |
|------|---------|
| 4 | Conflict: name clash with a non-Rubban tmux session; **the folder is held by another running conversation** (output names it); or the same project is being started/stopped by another command (per-project lock). *"Another workspace already running" no longer exists (several projects may run, D-26).* |
| 6 | Not supported by the installed Claude Code (capability below its recorded minimum, FR-083). New. |

Others unchanged (0, 1, 2, 3, 5).

## Changed commands

- `rub up [-w WS] [--no-lead] [--only M…]`: starts one project; other running projects are
  untouched. Each member's first conversation is a **new conversation** (or, with `--resume-last`,
  resumes that member's most recent resumable one).
- `rub down [-w WS | --all] [--keep-service]`: stops one project (or all). Conversations become
  stopped; records stay.
- `rub status [-w WS | --all] [--show-config] [--json]`: `--all` lists every project with its
  state and needs-you count. `--show-config` adds per member: `brief: on|off`,
  `worktrees: on|off`, and the 001 inheritance choices.

## New commands

### `rub project list [--json]`
Every project: name, space, state (`running|partly|stopped`), running conversations, needs-you
count (for the CLI user = owner view), last activity.

### `rub project set [-w WS] [--max-age-days N] [--max-messages N] [--board-start on|off] [--remote-control on|off] [--lead-remote-control on|off|project]`
Owner settings (FR-006, FR-018); validates the ranges of contracts/workspace-config.md.
`--remote-control` and `--lead-remote-control` are D-27 (new launches only, said in the output);
any other value is exit 2 and writes nothing.

### `rub conv list [-w WS] [--member M | --lead] [--state running|stopped|archived] [--since DATE] [--json]`
Conversations newest activity first: id (short + full in JSON), title, member, state, start mode,
resumable (`available|no|unknown` + reason), last activity.

### `rub conv new [-w WS] (MEMBER | --lead [--with M] | --related CONV) [--plan] [--worktree SLUG] [--preset NAME] [--remote-control|--no-remote-control] [--remote-control-name NAME]`
`--remote-control` / `--no-remote-control` (also on `resume` and `branch`): Remote Control for
this launch only, whatever the settings say (D-27); not with `--with` (exit 2).
`--remote-control-name NAME` (also on `resume` and `branch`) turns it on for this launch, titled
NAME on claude.ai and in the Claude app (`--remote-control=NAME`; `--name` stays the member, its
messaging address). Exit 2 with `--no-remote-control`, or for a name that is empty, longer than 80
characters, or not one line of printable text.
Starts a new conversation (FR-010, FR-011). `--worktree SLUG` only with MEMBER, only for members
with `worktrees = true` (else exit 2 `worktrees_not_enabled`; a bad slug exits 2 `bad_worktree`);
while the copy does not exist yet it prints where Claude Code will create it
and asks to confirm (`--yes` skips the prompt in scripts). Exit 4 when the folder is held.
`--with` needs `--lead --plan` (else exit 2 `with_needs_lead_plan`); it repeats (`--with api --with
web`) or takes a comma list (`--with api,web`). Each member's outcome is printed; the exit code is
the first failure's.

### `rub conv resume CONV [--yes]`
Resumes (FR-013, FR-014). Exit 3 `not_resumable` with the reason (`never_bound`, `expired`,
`version`, `failed`); `unknown` refuses unless `--yes`. `available` is a candidate signal: a
failed launch prints the observed cause and marks the conversation `failed`.

### `rub conv branch CONV`
Branch through Claude Code's fork (FR-015), where the origin ran: its folder, or its copy (which
must be free, and the member's opt-in still on). `stop` and `archive` of a copy conversation print
where the copy stays: it is the user's to keep or remove.

### `rub conv stop CONV [--yes]` · `rub conv rename CONV TITLE` · `rub conv archive|unarchive CONV` · `rub conv clear CONV [--yes]`
FR-016, FR-033–FR-035. `archive` on a running conversation exits 4 `running` (stop first).

### `rub conv attach CONV`
`tmux attach` to that conversation's window (001 `attach` for a member keeps working: it opens the
conversation running in the member's own folder).

### `rub conv search QUERY [-w WS] [--member M] [--since DATE] [--until DATE] [--author me|agent] [--json]`
FR-030. Prints the scope note (titles and Rubban's records only) on stderr in human mode.

### `rub brief show [--json] | edit [--from FILE|-] | add-doc PATH [--name NAME] | rm-doc NAME [-w WS]`
FR-050. `edit` opens `$VISUAL` or `$EDITOR` on a private working copy in Rubban's state (`--from`
takes the text from a file or standard input instead); saving creates a new revision, refused
with exit 4 if the brief was saved meanwhile (`stale_revision`); unchanged text makes no revision.
`add-doc` copies a file's bytes into the brief's docs (the source path is never stored).
`rub member set M --brief on|off` ticks it per member (FR-051); `--worktrees on|off` joins the same
command for the US8 opt-in (prints what it allows), and `--remote-control on|off|project` for the
member's own Remote Control choice (D-27; `project` clears it). `rub status --show-config` prints
`brief: on|off (this session got revision N|-)` per member session and, for every session, its
Remote Control as launched, what the next launch gets and which setting decides it; with
`--json`, the fields are those listed under `rub project list --json` below.
Its Remote Control is what its pane says now (research F-rc): `on` (with its title when known),
`off`, or `unknown` when the line that said so has scrolled out of what tmux holds (or `/clear`
wiped it); in JSON `remote_control` is true, false or null, and `remote_control_reading` is `pane`.
A session no longer running says what it started with; `remote_control_reading` is then `argv`.

### `rub space list [--json]|add NAME [--title T]|rename NAME TITLE|rm NAME|move PROJECT (SPACE|--none)`
FR-060. `rm` never deletes projects. `list --json` prints the `GET /api/v1/spaces` body. Exit 4 for
`space_exists`, 2 for an unknown space or project, 3 when `spaces.toml` cannot be used.
`rub project list` adds each project's space and lists projects grouped by space order.

## JSON shapes (new)

`rub conv list --json` prints `{"project": "<name>", "conversations": [<conversation>, …]}`, each
`<conversation>` being:

```json
{"id":"…","short_id":"…","project":"harbour","member":"app|null","title":"…",
 "state":"running|stopped|archived","running":true,
 "start_mode":"normal|plan","origin":"new|branch|after_clear|plan_member|migrated","origin_id":"…|null",
 "folder":"…","worktree":"slug|null","resumable":{"value":"available|no|unknown","reason":"…|null"},
 "permission_mode":{"value":"plan|default|…|null","source":"hook|null","age_seconds":12},
 "brief_revision_started":3,"brief_outdated":false,
 "state_source":"…|null","state_at":"…|null","created_at":"…","last_activity_at":"…"}
```

`running` is true only while a live launch backs the conversation; a stored `state` of `running`
with no live launch is shown as "not live" in human output, never as running.

`rub conv search --json`:
`{"scope":"records_and_titles","hits":[{"kind","conversation","short_id","title","project","member","author","created_at","excerpt":{"text","highlights":[[start,end],…]}}]}`.

`rub brief show --json`: `{"project","revision","instructions","docs":[{"name","size"}],"updated_at"}`.

`rub project list --json`: `{"projects":[…]}`; `rub status --all --json` adds a leading
`"service":"running|stopped"`. With `--show-config --json`, each session (and the lead, for the
brief and Remote Control fields) carries `brief`, `brief_revision`, `worktrees`, `remote_control`,
`remote_control_name`, `remote_control_next`, `remote_control_source` (`member|lead|project`: which
setting decides the next launch) and `remote_control_reading` (`pane|argv`: whether `remote_control`
is what the running session's pane says now, or, for a session no longer running, what its
command line started it with).

## Behaviours the commands add beyond the lines above

- Every `conv` subcommand takes `-w/--workspace` (default: the single configured project); a
  conversation is named by its full id or a unique prefix of at least 8 characters.
- `conv stop` on a conversation that is not running prints that and exits 0.
- `conv clear` also removes the conversation's plan documents and review marks, and prints that
  Claude Code's own history is untouched.
- `conv new --worktree` and `conv resume --yes` as above; `conv search` needs a query of at least
  2 characters, and `--author me` needs an owner account (exit 3 otherwise).
- `brief add-doc` refuses a file over the size cap, `brief edit` needs `$VISUAL`/`$EDITOR` unless
  `--from` is given (exit 3 without either).
