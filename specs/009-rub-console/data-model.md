# Data model: The rub console on the board

## Service config (`rubban.toml`, read at service start)

```toml
[console]
enabled = false   # FR-004: off unless the owner turns it on; also needs [terminal] enabled
keep_days = 90    # FR-006: 1..3650; console record retention
```

`ConsoleCfg(_Strict)`: `enabled: bool = False`, `keep_days: int = Field(90, ge=1, le=3650)`.
`Service.console: ConsoleCfg = ConsoleCfg()`.

## State database: schema v18

```sql
-- One line typed in a console (009 FR-006). Never its output. A refused line keeps no text:
-- only its reason and, when its first word is a rub command, that word.
CREATE TABLE console_line (
    id TEXT PRIMARY KEY,                      -- UUIDv7 (D-06)
    at TEXT NOT NULL,                         -- UTC ISO-8601
    user_id TEXT,                             -- board user; NULL when run on the host
    address TEXT NOT NULL,                    -- peer that opened the console, or 'local'
    workspace TEXT,                           -- the console's project then, or NULL
    target TEXT,                              -- project the command ran for (-w given or filled in), or NULL
    outcome TEXT NOT NULL CHECK (outcome IN ('ran', 'refused')),
    argv TEXT,                                -- JSON array; only when outcome = 'ran'
    exit_code INTEGER,                        -- only when outcome = 'ran'
    reason TEXT,                              -- refusal code; only when outcome = 'refused'
    command TEXT,                             -- first word, only when it is a rub command name
    CHECK ((outcome = 'ran') = (argv IS NOT NULL)),
    CHECK ((outcome = 'refused') = (reason IS NOT NULL)),
    CHECK (outcome = 'ran' OR exit_code IS NULL)
);
CREATE INDEX console_line_at ON console_line (at);
```

- `user_id` is not a foreign key: removing a user keeps the record (listed as the stored id).
- A run line is written **before** its command starts (`exit_code` NULL) and its `exit_code` is
  filled in when the command ends, so a console killed mid-command still leaves the line; NULL
  then means no status was observed (V).
- Retention: rows with `at` older than `keep_days` are deleted at service start and every 24 h.

## In memory (service): Console

| Field | Meaning |
|---|---|
| `sign_in` | board session id (key; never used in a name or path) |
| `token` | `secrets.token_hex(6)`; tmux session `rubcon_<token>` on the console server |
| `project` | project at open (the console process holds the live one after `use`) |
| `user_id`, `address` | who opened it and from where (passed to the console process) |
| `ttyd` | the console's ttyd (owner-only Unix socket), started on first view |
| `last_key` | wall-clock time (`time.time()`) of the last key through the board |
| `lock` | per sign-in `asyncio.Lock` for open/end (research C16) |

States: `none` → (POST open) → `running` → (exit, idle, sign-in ended, service stop/start) → gone.

## In the console process

| Field | Meaning |
|---|---|
| `project` | current project (`use` changes it); shown in the prompt `rub (<project>)>` |
| `history` | readline history, memory only |
