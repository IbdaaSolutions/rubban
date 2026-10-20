# Contract — configuration (002 additions)

Extends [../../001-rub-mvp/contracts/workspace-config.md](../../001-rub-mvp/contracts/workspace-config.md).
Unknown keys are still refused (strict models). `examples/workspace.example.toml` gains every new
key, commented, with placeholders only (Constitution X).

## Workspace TOML

```toml
remote_control = false  # D-27: start sessions with Claude Code's Remote Control (default off)

[lead]
remote_control = true   # optional: the lead's own choice; unset follows the project (D-27)

[history]
max_age_days = 365      # 1..3650
max_messages = 2000     # per conversation, 50..20000

[board]
start_conversations = true   # false: start/resume/branch only from the CLI (FR-018)

[[presets]]                  # P2 (FR-019); no permission field exists
name = "review"
mode = "plan"                # normal | plan
model = "opus"               # optional
brief = true
side_windows = false

[[members]]
name = "app"
# … 001 fields …
brief = false                # give this member the project brief (FR-051)
worktrees = false            # allow conversations in separate copies (US8, Constitution II v1.5.0)
remote_control = true        # optional: this member's own choice; unset follows the project (D-27)
```

A one-off launch choice (`rub conv new|resume|branch --remote-control|--no-remote-control`, or the
board's `remote_control` on start) overrides both for that launch only. A changed setting applies
to new launches; a running session keeps what it started with (its launch command line says).

## Service TOML (`rubban.toml`)

No new keys. The host-wide active-workspace lock is removed (R4); `listen`, `terminal`,
`composer` and auth settings are unchanged.

## Spaces (`<config>/spaces.toml`)

```toml
[[space]]
name = "client-work"     # slug [a-z0-9-]{1,32}
title = "Client work"    # ≤ 60 chars, shown as written
projects = ["harbour"]
```
Validation: unique names; a project in at most one space; order = file order.

## Brief files

`<config>/briefs/<ws>/instructions.md` (UTF-8, ≤ 16 KB) and `<config>/briefs/<ws>/docs/*`
(≤ 50 files, ≤ 10 MB, no symlinks, names `[A-Za-z0-9._-]{1,100}`). Config and state folders keep
001's owner-only modes and are refused inside members or roots (FR-062 of 001).
