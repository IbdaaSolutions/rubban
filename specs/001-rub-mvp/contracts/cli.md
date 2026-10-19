# Contract — `rub` CLI

All human output comes from the shared catalogue (`i18n/<locale>/cli.json`, rendered in English in the MVP; FR-074, D-17). Every
read command takes `--json`, and its output is language-neutral and stable
(Constitution XI). `-w/--workspace <name>` is optional when exactly one
workspace exists.

## Exit codes
| Code | Meaning |
|------|---------|
| 0 | Success |
| 1 | Generic failure |
| 2 | Usage error |
| 3 | Precondition failed (missing tool, Claude Code too old, path missing) |
| 4 | Conflict: a name clash with a non-Rubban tmux session, or another workspace already running (host-wide lock `<state>/active.lock`, taken atomically by `up`) |
| 5 | Partial: some members started or stopped and others failed (details in output) |

## Commands

### `rub init [ROOT] [--name NAME] [--all]`
- Scans ROOT (default: cwd) to depth 3 for candidates (FR-002), and prints
  each one with its detected signals. A folder without its own repository
  inside another candidate repository (not the root) is that repository's
  module; such folders are counted but listed only with `--all`.
- Interactive pick: nothing is preselected (FR-003). For each picked member it
  asks for name (suggested, deduplicated), role, optional model and start
  commands.
- **Inheritance checklist** per member (FR-007): every inherited source with
  `kind`, `origin` and `effect`. All are unticked by default.
- Warns about members never opened in Claude Code (trust dialog, research R6).
- When the root itself is chosen as a member, notes that its session will
  lazily load nested members' CLAUDE.md files when it touches files there
  (Claude Code behaviour, docs/research.md §2.6).
- Writes `<config>/workspaces/<name>.toml`. **Writes nothing under ROOT or
  any member** (FR-020).
- `--from FILE`: non-interactive, from a filled-in copy of
  `examples/workspace.example.toml`. The file is validated, then copied.

### `rub workspace show [--json] | list`
Prints the stored workspace definition (FR-005): members, roles, start
commands and inheritance choices. `list` shows all defined workspaces.

### `rub member add PATH | edit NAME | rm NAME | rescan [NAME]`
Edits the workspace TOML. `add` and `rescan` rerun the inheritance checklist
for that member.

### `rub config export [--to PATH] [--yes]`
Opt-in copy of the workspace TOML into the root or PATH. It prints the
target and asks for confirmation, then reminds the user to keep the file out
of version control. Rubban never edits ignore files.

### `rub up [--no-lead] [--only MEMBER...]`
- **Preconditions** (code 3 when one fails):
  - `claude` ≥ 2.1.303, tmux ≥ 3.7, ttyd present (warning only; the
    terminal is disabled without it);
  - member paths exist (a missing one is skipped and reported, code 5);
  - no member sets `bypass_permissions`;
  - `claude auth status` (or the equivalent documented check) reports a
    signed-in user. Rubban never signs in or touches credentials; when signed
    out it asks the user to run `claude` and sign in;
  - no other workspace holds the active lock (code 4).
- **Per member:** writes the launch settings file (contracts/hook-ingest.md),
  then creates or reuses tmux session `rub_<ws>_<member>` with the ownership
  tags and `remain-on-exit` on auxiliary windows. Window `claude` runs
  `claude --name <member> --remote-control <member> --settings <file> [--model M]`
  with cwd = member path. One window per start command follows.
- **Lead:** unless disabled, writes `<state>/workspaces/<ws>/lead/CLAUDE.md`
  (the roster), then runs the same command line with `--name lead` in that
  folder.
- **Service:** starts the service if it isn't running (`rub serve --detach`).
- **Idempotent** (FR-013): existing tagged pieces are left alone.
- **Clash:** an untagged clashing tmux name gives code 4 for that member.

### `rub status [--show-config] [--json]`
- One row per session and window: name, kind, lane, reason, source and age.
- "no lead running" when the lead is absent.
- `--show-config` adds the launch argv, the settings file path, and the
  excluded and included inherited sources.

JSON shape:
```json
{"workspace":"w","service":"running|stopped",
 "sessions":[{"name":"api","kind":"member_session","lane":"working",
   "reason":null,"source":"hook:UserPromptSubmit","observed_at":"…","age_seconds":3,
   "tmux":"rub_w_api","windows":[{"name":"dev","state":"running|exited|unknown","exit_code":null}]}],
 "lead":{"state":"running|not_running","lane":"idle"}}
```
`lane` ∈ `working|waiting_on_me|ready_to_review|idle|offline|unknown`.
`ready_to_review` vs `idle` is per board user; the CLI reports it as seen by
the owner.

### `rub attach MEMBER|lead`
`exec tmux attach -t rub_<ws>_<name>`. Works without the service running
(FR-015, FR-017).

### `rub lead start|stop`
Starts or stops only the lead (FR-012a).

### `rub down [--keep-service]`
Kills only tmux sessions tagged for this workspace (FR-016). Stops the
service unless `--keep-service` is given or other workspaces need it (none
in the MVP).

### `rub serve [--detach]`
Runs the service in the foreground, or detached with a pidfile in the state
folder.

### `rub user add USERNAME [--owner] | passwd USERNAME | rm USERNAME | list | revoke USERNAME`
- Manages board users (FR-063, FR-066). Passwords are read from a hidden
  prompt only, never from arguments.
- The first user created becomes the owner.
- `revoke` ends all of that user's sign-in sessions.
