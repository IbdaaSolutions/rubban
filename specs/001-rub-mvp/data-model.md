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
| `excludable` | `true` for verified types: `claude_md`, `claude_local_md`, `agents_md` (research E1, E11, E19). `import` is not excludable on its own; it follows its parent file (E20). `claude_config` is informational only. |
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
| `origin` | For `prompt_submitted`: `user`, or `message:<sender>` when the prompt starts with `<cross-session-message from="<sender>">` (research E21). Only the sender address is kept; the message text never is. `unknown` if the format changes. |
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

Input: the session's observations, the launch record, and the viewing user's `card_view`.
"Activity" means hook-derived observations; liveness observations (`pane_alive`,
`pane_dead`, `trust_dialog`) decide Offline and the trust wait, but never make activity look
fresh.

1. **Offline** if the launch has `ended_at`, the latest liveness is `pane_dead`, or
   `session_ended` was observed with no later `session_started`.
2. **Current conversation**: only activity since the latest `session_started` counts (a
   `/clear` or resume starts a new conversation in the same session).
3. With no activity: **Waiting on me** (`trust_dialog`) if the trust dialog was seen;
   **Unknown** `no_signal` once the 20 s grace period has passed; otherwise **Unknown**
   `starting`.
4. **Turns are matched by `prompt_id`** wherever events carry one, never by arrival time
   (async hooks can deliver `Stop(A)` after prompt B, or `Stop(X)` before prompt X). An event
   without a `prompt_id` belongs to the open turn if it came after the latest turn end.
5. **Waiting on me** if an open turn has a request (`permission_requested`,
   `notified:permission_prompt`, `notified:elicitation_dialog`, `notified:agent_needs_input`)
   with no later `tool_started`, `tool_completed` or `permission_denied` (which mean it was
   answered).
6. **Working** if an open turn has activity (prompt, tool, permission_denied, subagent). It
   becomes **Unknown** `stale` after 30 min without activity, or 120 min while a tool started
   and has not completed (reason `tool_running` until then).
7. If the latest turn end is `turn_failed`, the lane is **Ready to review** with an error badge.
   After `turn_ended`, the lane is **Ready to review** for a user who has not opened the card
   since, and **Idle** for one who has.
8. A started conversation with no turn yet is **Idle** with reason `no_turn_yet`.
9. Anything else is **Unknown** `conflict`.

Every card carries `{lane, reason, source, observed_at, age_seconds}` and, for prompts, the
`origin` (`user` or `message:<sender>`). `notified:idle_prompt` never moves a card.

**Auxiliary windows** send no hooks, so they have their own state: `running` (pane alive),
`exited` with its exit code (pane dead; `remain-on-exit` keeps it observable), or `unknown`
(not observed yet). They are never silently re-run.

## Relationships

```text
Workspace 1─* Member
Workspace 1─* launch_record *─1 Member (nullable for lead)
launch_record 1─* observation
board_user 1─* auth_session
board_user *─* launch_record via card_view
board_user 1─* composer_entry *─1 launch_record
```
