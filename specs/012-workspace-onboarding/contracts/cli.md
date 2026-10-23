# Contract: CLI (012)

Exit codes as today: 0 OK, 2 usage, 3 precondition, 4 conflict, 5 partial. Every message is a
`cli:` catalogue key. `--json` output is language-neutral.

## Changed

| Command | Before | After |
|---|---|---|
| `rub up` (no `-w`) | picks the only project, else asks | Starts the board only; prints its address; prints a setup link when no owner exists (FR-001, FR-007). Never checks `claude`/tmux. |
| `rub up -w <p>` | — | Unchanged; refuses an archived project (exit 3, `cli:errors.project_archived`). |
| `rub serve` (no `-w`) | picks the only project | Board only, foreground; setup link as `up`. |
| `rub down` (no `-w`, no flag) | picks the only project | Prints what is running; stops nothing; exit 0. |
| `rub down -w <p>` | stops the board after the last project | Stops that project only; the board keeps running (FR-003). |
| `rub down --all` | every project, then the board | Unchanged; `--keep-service` keeps the board. |
| `rub down --board` | — | New: stops the board only; agents keep running. |
| `rub init` | — | Writes member ids; may define a lead folder (`--lead-folder PATH`) with the same warnings as the board. |

## New

| Command | What |
|---|---|
| `rub folders add PATH` / `rm PATH` / `list [--json]` | Scan folders (FR-004). |
| `rub member rename OLD NEW [-w]` | FR-017; exit 4 `agent_live` while live. |
| `rub member archive NAME [-w]` / `restore NAME [-w]` | FR-015, FR-023; exit 4 `agent_live`, 3 `no_agents`. |
| `rub member relocate NAME PATH [-w]` | FR-018. |
| `rub member rm NAME [-w] [--clear-records]` | Now keeps records labelled removed unless `--clear-records` (FR-024). |
| `rub lead folder PATH \| --rubban [-w]` | FR-035; prints overlap warnings and asks to confirm (`--yes` for scripts). |
| `rub project archive P` / `restore P` / `rm P [--clear-records]` | FR-021 to FR-024; exit 4 `project_live`. |
| `rub doctor [-w] [--json]` | The readiness check (FR-025); exit 0 always (it reports, it does not gate). |
| `rub purge-removed` | FR-031; asks to type the confirmation word (no password: the host user is the authority, FR-033). |
| `rub reset` | FR-032; asks to type the confirmation word; stops the board, then every project, then resets; leaves the board stopped (`rub up` starts it at first start); exit 4 `reset_blocked` naming sessions that did not stop (nothing deleted). |
| `rub member refresh NAME [-w]` | Accept the current signals as the baseline (FR-018). |

## Setup link output

```text
Rubban's board is at http://127.0.0.1:<port>/
No account yet. Open this link within 15 minutes to create the owner account (it works once):
  http://127.0.0.1:<port>/-/setup#<secret>
Or run: rub user add <name>
```

The link line is printed only to the terminal (never to `service.log`).
