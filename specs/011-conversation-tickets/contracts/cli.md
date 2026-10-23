# CLI contract: `rub ticket` and changes to existing commands

Strings in `i18n/<locale>/cli.json` (D-17). `--json` output is language-neutral. Exit codes as
`cli/common.py` (`0` ok, `2` usage, `3` not found, `4` conflict, …). `REF` accepts `RB-1083`,
`1083` (current project), a thread ref `RB-1083-backend`, or a ticket UUID prefix (≥ 8).

## `rub ticket`

| Command | Behaviour |
|---------|-----------|
| `list [--state open\|closed\|archived\|all] [--since D] [--json]` | Tickets: ref, title (+ source, settled), roster with each agent's state, last activity. Default `open`. |
| `show REF [--json]` | Ticket, roster (added by/how/when), threads with addresses and states, pending requests, shared-folder warnings. |
| `new [MEMBER] [--lead] [--with M …] [--plan] [--preset P] [--title T]` | Starts a ticket on the lead (default) or a member; `--with` adds roster members and starts them. Prints the ref. Same refusals as `rub conv new`. |
| `add REF MEMBER [--switch\|--alongside] [--yes]` | Adds to roster and starts/resumes the thread. Member running for other tickets and neither flag → exit 4 listing them. `--switch` stops those threads (records kept). `--alongside` runs in the same folder (refused `folder_held`, exit 4). Confirmation unless `--yes`. |
| `remove REF MEMBER [--yes]` | Stops the thread (record kept), marks removed. Lead/starting agent cannot be removed (exit 2). |
| `rename REF TITLE` | User title; settles the title. |
| `close REF [--yes]` / `reopen REF [--resume]` | Close lists and stops running threads after confirmation. Reopen marks open and starts nothing; `--resume` resumes each roster agent's latest thread and reports each outcome. |
| `archive REF` / `unarchive REF` / `clear REF [--yes]` | As 002, over all threads. |
| `set REF --lead-may-add-agents on\|off\|project` | Per-ticket override (FR-014). |
| `requests [--json]` | Pending agent requests in the project. |
| `approve REQUEST [--switch\|--alongside]` / `decline REQUEST` | Decide a lead request from the CLI. |
| `request-agent MEMBER [--wait SECONDS] [--status REQUEST]` | **For the lead session only** (R6). Verifies the calling process's launch env against a running lead launch; refuses otherwise (exit 3, `not_a_lead_session`). Prints exactly one line: `joined <address>`, `declined`, `pending <request>`, `refused <reason>`. `--wait` default 100, max 110. |
| `roster` | **For the lead session only** (verified like `request-agent`): prints the current ticket's roster as `address<TAB>agent<TAB>state` lines. Members are never given the launch secret (least privilege). |

## Changed commands

| Command | Change |
|---------|--------|
| `rub up` | Starts only the lead (FR-015). `--only MEMBER` starts a new ticket on that member. `--no-lead` unchanged. |
| `rub conv …` | Every `CONV` argument also accepts a thread ref. `list` gains a `ticket` column. `new` creates a ticket (as `rub ticket new`). |
| `rub project set` | `--ticket-prefix X`, `--lead-may-add-agents on\|off`, `--folder-limit N`. A prefix clash → exit 4. |
| `rub status` | Each running session shows its address and ticket ref. `--show-config` shows `[tickets]`. |

Refusal reasons (machine values): `folder_held`, `already_in_ticket`, `busy_elsewhere`,
`not_a_lead_session`, `unknown_member`, `ticket_closed`, `prefix_taken`, `request_not_pending`.
