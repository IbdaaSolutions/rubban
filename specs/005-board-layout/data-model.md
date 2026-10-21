# Data model: Board layout to the target design (005)

005 adds one stored column. Everything else is derived from what 001 and 002 already store, or
from config.

## Stored

### `launch_record.ended_by` (schema v12)

| Field | Type | Rule |
|-------|------|------|
| `ended_by` | TEXT NULL, `'cli'` or `'board'` | Set with `ended_at` in one UPDATE, only by a Rubban stop action (`stop_sessions`, conversation stop). NULL for every other end (a dead window replaced, a refused start) and for every row from before v12 |

Migration v12: `ALTER TABLE launch_record ADD COLUMN ended_by TEXT CHECK (ended_by IN ('cli',
'board'))`. No data migration: old rows stay NULL, which means "not known to be a Rubban stop".

## Derived (service)

### Stop record (per session)

`repo.last_stop(conn, workspace, name, kind) -> (source, at) | None`. It returns the newest launch
of that session (member name, or the lead) with `ended_by` set, only when:

- the session has no active launch;
- no newer launch of it exists, whatever its end.

`source` is `ended_by`. `at` is `ended_at`.

### Card additions (`live.card_json`)

| Field | Type | From |
|-------|------|------|
| `model` | string \| null | the `--model=` value of `launch_record.argv`, else null |
| `turn_started_at` | ISO \| null | the open turn's last `prompt_submitted` observation |
| `session` | string | `launch_record.tmux_session` |
| `path` | string \| null | the folder the session was really started in: the conversation's copy folder when it runs in a separate copy, else the recorded `launch_record.cwd`. Config (member path, `paths.lead_dir`) is used only for launches from before `cwd` was recorded. It is never re-read from config for a running launch |

### Workspace additions (`live.workspace_json`)

| Field | Type | From |
|-------|------|------|
| `members[].stopped` | `{source: "cli"\|"board", at: ISO}` \| null | stop record |
| `lead.stopped` | same \| null | stop record |
| `lead.path` | string | `paths.lead_dir` |

### Thread meta addition

| Field | Type | From |
|-------|------|------|
| `started_at` | ISO \| null | `conversation.created_at` of the thread's conversation |

### Project summary additions (`summary.project_summary`)

`needs_you_items[]` gains:

| Field | Type | Notes |
|-------|------|-------|
| `source` | string \| null | the card's source |
| `observed_at` | ISO \| null | |
| `age_seconds` | int \| null | on the service clock |
| `tool` | string \| null | tool name only. Never input; no command |
| `turn_from` | TurnFrom \| null | as on cards |
| `terminal_state` | `ready`\|`off`\|`missing` | as on cards (session control; no command) |
| `remote_control_url` | string \| null | the card's `remote_control.url` |

Sort: `waiting_on_me` first, then by `observed_at` ascending (oldest first). Null `observed_at`
sorts last.

`sessions[]` (new) has one row per session of the project: each active launch (not
`aux_window`), plus each configured session with a stop record and no active launch.

| Field | Type |
|-------|------|
| `name` | string |
| `kind` | `member_session` \| `lead_session` |
| `card` | launch id \| null (null for a stopped session) |
| `lane` | Lane \| null (null for a stopped session) |
| `reason`, `error`, `source`, `observed_at`, `age_seconds`, `turn_from` | as on cards |
| `stopped` | stop record \| null |
| `model` | string \| null |
| `terminal_state`, `remote_control_url` | as on needs-you items |

Order: the lead first, then members in workspace order.

### About (`GET /api/v1/about`)

`{rubban: string, claude: {version: string|null, minimum: string, meets: boolean|null}}`.

## Derived (board)

### Display state (`board/src/components/displayState.ts`)

The input is a card, or none, plus a stop record. The first match below wins.

| # | Condition | Display state | Source shown |
|---|-----------|---------------|--------------|
| 1 | no card and a stop record | **Stopped** | `source.cli` "rub command" / `source.board_action` "board action", with the stop's age |
| 2 | no card, no stop record | **Offline** ("Not running") | no source (nothing observed) |
| 3 | lane `offline` | **Offline** | card source ("process check" for `pane_not_running`) |
| 4 | lane `waiting_on_me` | **Waiting on me** | card |
| 5 | `error` and reason `rate_limit` | **Rate-limited** | card (`hook:StopFailure`) |
| 6 | `error` (other) | **Failed** (existing) | card |
| 7 | lane `unknown` and reason in {`stale`, `no_signal`} | **Stale**, with the age of the last signal | card, or "no signal since launch" |
| 8 | lane `unknown` and reason `starting` | **Starting** | none |
| 9 | lane `unknown` (other reasons) | **Unknown** | card |
| 10 | otherwise | the lane (Working, Ready to review, Idle) | card |

Each state has a glyph (`LaneIcon` gains `stopped`, `stale`, `rate_limited` and `starting`), a
catalogue word (`display.<state>`) and a lane colour class. Failed keeps `FailedIcon`.

### Queue item (Home)

`{project, item: needs_you_item}` across every summary in the space filter. Membership is
exactly the service's `needs_you()` rule, so the queue, the header and the counts never disagree.

Its kind is:

- **permission**: lane `waiting_on_me`;
- **rate-limited** and **failed**: `error`;
- **reply**: ready to review;
- **stale** and **unknown**: lane `unknown`.

Running now is every `sessions[]` row with lane `working` and not in Needs you. Quiet is every
other row: Idle, Stopped, Offline and Starting. A member with no launch and no stop record has
no row; its deck tile shows it Offline (FR-006).

Detail per kind:

- **permission**: the full PermissionCard from the fetched card;
- **reply**: the thread's last reply, fetched with `GET /api/v1/threads/{name}?project=` (or
  `/room?project=`). Showing it posts `/cards/{id}/opened`, as Thread does;
- **failed**, **rate-limited**, **stale** and **unknown**: StateBadge with its source and reason
  sentence, Open thread, and the SessionControl.

Fetched detail is refreshed on every summary message (`summaryRevision`). A generation counter
discards any response that is not for the current selection and revision.

### Open tabs (board, per project)

`sessionStorage["rubban.tabs.<project>"] = string[]` of thread names, in the order opened. Its
reads and writes are wrapped in try/catch. A tab whose member left the workspace is dropped.
Closing a tab only removes it from this list (FR-017).

### Identity

`identityToken(index | "lead") -> "--id-1"…"--id-6" | "--id-lead"`. It comes from the member's
position in `workspace.members`.
