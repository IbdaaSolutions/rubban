# Contract: `rub console` (CLI)

## `rub console [--project P]`

Starts the console prompt in this terminal. Hidden options used by the service:
`--user-id ID`, `--address A` (recorded; default: none and `local`). Exit 0 on `exit`/Ctrl-D.

Prompt: `rub> ` with no project, `rub (<project>)> ` with one.

| Input | Effect |
|---|---|
| empty line | nothing, not recorded |
| `help` | prints `rub --help`; `help <cmd…>` (command names only, resolved in the Click tree) prints that command's help; any option or other word is refused `help_args` (recorded as refused, FR-006); `help` itself is not recorded |
| `use` | prints the current project; `use <p>` sets it (unknown → refused, unchanged); `use -` clears it |
| `clear` | clears the screen |
| `exit` | ends the console |
| `<rub command> [args]` | runs `rub <command> [-w <project>] [args]` as a list (`python -P -m rubban.cli`), no shell; no `-w` when the command was given one or `--all`; recorded with exit status |
| `attach …`, `conv attach …` | refused `attach` (use the session's Terminal on the board); decided on the resolved command path |
| `serve …` | refused `serve` (the service is already running) |
| `console [--project P]` | refused `nested_console` (`console log` runs) |
| `down` without `--keep-service` | asks `y/N`; only `y` runs it; a declined one is recorded as refused (`declined`) |
| anything else | refused, see research C6 |

Refusals print a `cli:console.refused.<reason>` message, exit status of the console unaffected.

## `rub console log [--limit N] [--json]`

Newest first (default 50, max 1000). Text: one line per entry —
time, user, address, project, then the argument list and exit status, or `refused (<reason>)`
and the command word when kept. `--json`: an array of objects with the `console_line` columns
(`argv` as an array). Never any command output.

## `python -m rubban.cli`

Same as `rub` (`prog_name="rub"`).
