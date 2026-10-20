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

### `rub project set [-w WS] [--max-age-days N] [--max-messages N] [--board-start on|off]`
Owner settings (FR-006, FR-018); validates the ranges of contracts/workspace-config.md.

### `rub conv list [-w WS] [--member M | --lead] [--state running|stopped|archived] [--since DATE] [--json]`
Conversations newest activity first: id (short + full in JSON), title, member, state, start mode,
resumable (`available|no|unknown` + reason), last activity.

### `rub conv new [-w WS] (MEMBER | --lead [--with M…] | --related CONV) [--plan] [--worktree SLUG] [--preset NAME]`
Starts a new conversation (FR-010, FR-011). `--worktree` only for members with `worktrees = true`
(else exit 2 `worktrees_not_enabled`); first use prints where Claude Code will create the copy
and asks to confirm (`--yes` skips the prompt in scripts). Exit 4 when the folder is held.

### `rub conv resume CONV [--yes]`
Resumes (FR-013, FR-014). Exit 3 `not_resumable` with the reason (`never_bound`, `expired`,
`version`, `failed`); `unknown` refuses unless `--yes`. `available` is a candidate signal: a
failed launch prints the observed cause and marks the conversation `failed`.

### `rub conv branch CONV [--worktree SLUG]`
Branch through Claude Code's fork (FR-015). Without `--worktree` the origin's folder must be free.

### `rub conv stop CONV [--yes]` · `rub conv rename CONV TITLE` · `rub conv archive|unarchive CONV` · `rub conv clear CONV [--yes]`
FR-016, FR-033–FR-035. `archive` on a running conversation exits 4 `running` (stop first).

### `rub conv attach CONV`
`tmux attach` to that conversation's window (001 `attach` for a member keeps working: it opens the
conversation running in the member's own folder).

### `rub conv search QUERY [-w WS] [--member M] [--since DATE] [--until DATE] [--author me|agent] [--json]`
FR-030. Prints the scope note (titles and Rubban's records only) on stderr in human mode.

### `rub brief show|edit|add-doc PATH|rm-doc NAME [-w WS]`
FR-050. `edit` opens `$EDITOR` on the config copy; saving creates a new revision. `add-doc` copies
a file into the brief's docs (the source path is never stored). `rub member set M --brief on|off`
ticks it per member (FR-051), `--worktrees on|off` sets the US8 opt-in (prints what it allows).

### `rub space list|add NAME [--title T]|rename NAME TITLE|rm NAME|move PROJECT (SPACE|--none)`
FR-060. `rm` never deletes projects.

## JSON shapes (new)

```json
{"conversation":{"id":"…","project":"harbour","member":"app|null","title":"…","state":"running|stopped|archived",
 "start_mode":"normal|plan","origin":"new|branch|after_clear|plan_member|migrated","origin_id":"…|null",
 "folder":"…","worktree":"slug|null","resumable":{"value":"available|no|unknown","reason":"…|null"},
 "permission_mode":{"value":"plan|default|…|null","source":"hook:<Event>|null","age_seconds":12},
 "brief_revision_started":3,"brief_outdated":false,"created_at":"…","last_activity_at":"…"}}
```
