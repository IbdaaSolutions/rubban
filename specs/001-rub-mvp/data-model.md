# Data Model — 001-rub-mvp

Two stores (research R12):

- **Config**: TOML, user-editable, source of truth for definitions. It holds
  the Workspace, Member and service settings.
- **State**: SQLite, written only by Rubban. It holds runtime facts and users.

All IDs are UUIDv7 strings. All times are UTC with millisecond precision.

## Config entities (TOML; schema in contracts/workspace-config.md)

### Workspace
| Field | Type | Rules |
|-------|------|-------|
| `name` | slug `[a-z0-9-]{1,32}` | Unique among workspaces. Used in tmux names `rub_<workspace>_<member>`. Slugs can't contain `_`, so names are unambiguous. The ownership tags remain authoritative. |
| `root` | absolute path | Must exist at `up`. |
| `lead.enabled` | bool, default `true` | FR-012a. `rub up --no-lead` overrides it per run. |
| `lead.model` | optional string | Passed as `--model`. |
| `members` | ordered list of Member | ≥ 1. |

### Member
| Field | Type | Rules |
|-------|------|-------|
| `name` | slug `[a-z0-9-]{1,32}` | Unique in the workspace. Not `lead`. It is the `--name` messaging address. |
| `path` | absolute path | May be inside or outside `root`. Must exist at `up`, otherwise the member is skipped and reported. |
| `role` | text ≤ 500 chars | Shown to the lead in its roster. |
| `model` | optional string | `--model`. |
| `start_commands` | list of `{name, command}` | Each runs in its own tmux window, with cwd = member path. |
| `inherit` | list of absolute paths | Inherited sources the user **ticked**. Every scanned-but-unticked source goes into `claudeMdExcludes`. |
| `detected` | list of signals | `git`, `claude_md`, `agents_md`, `claude_dir`, `specify`. Informational, refreshed by `rub member rescan`. |
| `bypass_permissions` | bool, default `false` | Constitution IV. The MVP refuses `true` with a message ("not supported in MVP"). The field exists so the refusal is explicit and testable. |

### Inherited source (scan result, not stored apart from `inherit`)
| Field | Meaning |
|-------|---------|
| `path` | Absolute path of a CLAUDE.md / CLAUDE.local.md / AGENTS.md / imported file / parent Claude config. |
| `kind` | `claude_md`, `claude_local_md`, `agents_md`, `import`, `claude_config` |
| `origin` | `parent:<dir>` or `user` (`~/.claude/CLAUDE.md` and friends). |
| `excludable` | `true` only for verified types: `claude_md` and `claude_local_md` (research E1, E11). Others are listed as "inherited, cannot be excluded" until a spike verifies them. |
| `effect` | Optional note, e.g. `hides_member_agents_md` (research E2). |

### Service settings (`rubban.toml`)
| Field | Default | Rule |
|-------|---------|------|
| `listen.host` | `127.0.0.1` | Loopback or a private address. A public address is refused at start. |
| `listen.port` | `8420` | |
| `trusted_proxies` | `[]` | IPs or CIDRs whose forwarded headers are honoured (FR-061). |
| `session.lifetime_hours` | `720` | Board sign-in lifetime. |
| `auth.max_failures` / `auth.backoff_seconds` | `5` / `30` (exponential) | Throttling (FR-066). |
| `terminal.enabled` | `false` | Web terminal off by default (Constitution VIII, FR-068). |
| `terminal.idle_minutes` | `15` | ttyd shuts down after this idle period (R8). |
| `allowed_origins` | `[]` | Extra origins allowed for WebSocket and terminal connections besides the board's own (FR-067). |

## State entities (SQLite)

### launch_record
One row per process Rubban started.
| Field | Notes |
|-------|-------|
| `id` | UUIDv7 |
| `workspace`, `member` | `member` is NULL for the lead. |
| `kind` | `member_session`, `lead_session`, `aux_window` |
| `tmux_session`, `tmux_window` | Names Rubban created; carries the ownership tags. |
| `argv` | Exact argv used (no secrets). Safety tests assert it holds no bypass flag. |
| `settings_path` | Generated `--settings` file in the state folder. |
| `started_at`, `ended_at` | |
| `claude_session_id` | Bound from the first matching SessionStart (research R3). |

### observation
Append-only evidence (Constitution V).
| Field | Notes |
|-------|-------|
| `id` | UUIDv7 |
| `launch_id` | NULL if no launch matched. Such rows are kept, never shown. The envelope's `member:"lead"` maps to the lead's launch record, whose `member` column is NULL. |
| `source` | `hook:<Event>`, `tmux`, `agents_json`, `pane_text` |
| `kind` | **Activity** (from hooks): `session_started`, `prompt_submitted`, `tool_started`, `tool_completed`, `permission_requested`, `permission_denied`, `notified:<type>`, `turn_ended`, `turn_failed`, `subagent_started`, `subagent_stopped`, `session_ended`. **Liveness** (from the reconciler): `pane_alive`, `pane_dead`, `aux_exited:<code>`, `trust_dialog`, `status:<busy/idle>`. Liveness never refreshes activity age. |
| `received_at` | Rubban's clock when the forwarder read it. Spooled rows keep the original time. |
| `prompt_id` | When present in the payload. |
| `detail` | Small JSON: notification_type, error class, end reason. **Never** prompt text, assistant text or file contents. |

### card_view
Per user, per session (FR-042 "Ready to review").
| Field | Notes |
|-------|-------|
| `user_id`, `launch_id` | Primary key pair. |
| `last_opened_at` | Updated when the user opens the card or its terminal. |

### board_user
| Field | Notes |
|-------|-------|
| `id` | UUIDv7 |
| `username` | Unique, case-folded. |
| `display_name` | |
| `auth_method` | `password` in the MVP. Extension point (FR-066). |
| `password_hash` | Argon2id. NULL for non-password methods later. |
| `external_subject` | NULL in the MVP. Reserved for SSO. |
| `roles` | JSON list, `[]` in the MVP. Reserved (FR-064). |
| `locale`, `theme` | Preferences. `locale` must be an active catalogue. `theme` ∈ `system`/`light`/`dark`. |
| `is_owner` | Exactly one owner, who manages users. |
| `created_at`, `disabled_at` | |

### auth_session
| Field | Notes |
|-------|-------|
| `id` | UUIDv7. The cookie holds a separate 256-bit random token; only its hash is stored. |
| `user_id`, `created_at`, `expires_at`, `last_seen_at`, `revoked_at` | |
| `client` | User-agent summary and client address, after trusted-proxy resolution. |

### auth_failure
For throttling.
`key` (username or client address), `count`, `locked_until`.

### composer_entry
FR-065.
| Field | Notes |
|-------|-------|
| `id`, `user_id`, `launch_id`, `sent_at` | |
| `outcome` | `delivered`, `refused_waiting`, `refused_offline`, `refused_unknown`, `refused_disabled`, `failed` |
| `text` | Stored as typed, because attribution is the point of the record. Local state only, never in the repo, and covered by the same owner-only permissions. |

## Card state and lane derivation (pure function in `service/state.py`)

Input: the session's observations in `received_at` order, the launch record,
and the viewing user's `card_view`.

"Activity" means hook-derived observations only. Liveness observations
(`pane_alive` etc.) decide Offline and never count as activity (this fixes
the stale-forever case).

1. **Offline** if the latest liveness observation is `pane_dead`, or the
   launch has `ended_at`, or `session_ended` was observed. Reason: end reason,
   or "pane not running".
2. **Waiting on me** if any of these was observed after the latest
   `prompt_submitted`, `turn_ended` or `turn_failed`:
   - `permission_requested`
   - `notified:permission_prompt`, `notified:elicitation_dialog`, or
     `notified:agent_needs_input`
   - `trust_dialog`
   
   …and **no later** `tool_started`, `tool_completed` or `permission_denied`
   arrived. Those mean the user answered the request: approved → the tool
   runs; denied → `permission_denied`, then back to Working.
   
   Reason: the request type.
3. **Working** if any activity arrived after the latest `turn_ended` or
   `turn_failed` and rule 2 doesn't apply. It needn't be a
   `prompt_submitted`, which covers turns started by a cross-session message
   in case those emit no UserPromptSubmit (to be confirmed by spike T017).
   When the latest activity is an unfinished `tool_started`, the card shows
   "tool running since …".
4. **Unknown** with one of these reasons:
   - `no_signal`: the pane is alive but there has been no activity since
     launch after the grace period (default 20 s). This is the likely
     disabled-hooks case.
   - `stale`: Working with no activity for longer than the staleness window
     (default 30 min). A tool still running after `tool_started` uses a longer
     window (default 120 min).
   - `conflict`: contradictory signals the rules can't order.
5. If the latest activity is `turn_failed`, the lane is **Ready to review**,
   with an error badge (StopFailure).
6. If the latest activity is `turn_ended`, the lane is:
   - **Ready to review** for this user if `card_view.last_opened_at` is
     earlier than the `turn_ended` time;
   - **Idle** otherwise.
7. Anything else is **Unknown** (`conflict`).

Every card carries `{lane, reason, source, observed_at, age_seconds}`.
`notified:idle_prompt` only refreshes age and never moves a card.

**Auxiliary windows**: windows use `remain-on-exit`, so an exit is
observed (`aux_exited:<code>`) and reported. They are never silently
re-run.

## Relationships

```text
Workspace 1─* Member
Workspace 1─* launch_record *─1 Member (nullable for lead)
launch_record 1─* observation
board_user 1─* auth_session
board_user *─* launch_record via card_view
board_user 1─* composer_entry *─1 launch_record
```
