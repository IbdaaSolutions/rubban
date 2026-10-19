# Contract — configuration files (TOML)

Location (research R12):

- `<config>` = `platformdirs.user_config_dir("rubban")`, or
  `$RUBBAN_CONFIG_DIR`.
- `<state>` = `platformdirs.user_state_dir("rubban")`, or
  `$RUBBAN_STATE_DIR`.

Neither may resolve, after following symlinks, inside the Rubban source
repository, any member folder, or any workspace root (FR-062). `rub` refuses
to start otherwise. The shipped examples are parsed by the real loader in a
test.

The repository ships commented, placeholder-only copies in `examples/`. Real
files are never committed. `.gitignore` also covers `*.local.toml` and
`/config/` in case someone points the config folder at the repo.

## `<config>/workspaces/<name>.toml`

```toml
schema = 1
name = "example"
root = "/path/to/workspace-root"          # placeholder in examples/

[lead]
enabled = true
# model = "opus"

[[members]]
name = "api"
path = "/path/to/workspace-root/api"
role = "Backend service: owns the HTTP API and database schema."
# model = "sonnet"
inherit = []                               # inherited sources the user ticked (absolute paths)
detected = ["git", "claude_md", "specify"]

  [[members.start_commands]]
  name = "dev"
  command = "source .venv/bin/activate && make run"

[[members]]
name = "web"
path = "/path/to/workspace-root/web"
role = "Web front end."
inherit = ["/path/to/workspace-root/CLAUDE.md"]
detected = ["git", "agents_md"]
```

Validation:

- names are slugs `[a-z0-9-]`, unique, and not `lead`, `all` or `room` (reserved for the board's threads and mentions); tmux names are
  `rub_<workspace>_<member>`, unambiguous because slugs have no `_`;
- paths are absolute;
- `schema` is a known version;
- unknown keys are errors.

`bypass_permissions = true` is rejected in the MVP (data-model).

## `<config>/rubban.toml`

```toml
schema = 1
trusted_proxies = []      # e.g. ["127.0.0.1"] when a local reverse proxy fronts Rubban (top-level key)
allowed_origins = []      # extra origins allowed for live/terminal WebSockets (FR-067)

[listen]
host = "127.0.0.1"        # loopback default; a private address, a list of them, or "private"
                          # (loopback + every private address at start); public / 0.0.0.0 refused
port = 8420

[session]
lifetime_hours = 720

[auth]
max_failures = 5
backoff_seconds = 30

[terminal]
enabled = false           # web terminal is off unless the operator turns it on (FR-068)
idle_minutes = 15
[composer]
enabled = false             # typing into sessions from the board (FR-052, G002)
answer_permissions = false  # "Allow once" / "Deny" from the board (Constitution IV exception, FR-100)
```

Secrets (the cookie signing key) are generated into `<state>` with owner-only
permissions. Nothing requires a `.env` file in the MVP (FR-006a).
