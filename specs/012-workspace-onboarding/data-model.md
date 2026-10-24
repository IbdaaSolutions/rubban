# Data model: Set up and manage projects and agents from the board

State DB schema **v20 → v21**. The project file (workspace TOML, `schema = 1`) gains optional
keys only; every existing file loads unchanged.

## Project file (workspace TOML)

| Key | Type | Rule |
|---|---|---|
| `archived_at` | timestamp, optional | Absent = active. Archived projects are not listed, cannot start (FR-021). |
| `[lead] folder` | absolute path, optional | Absent = Rubban's own lead folder (default; every pre-012 file). Structural checks only when loading (absolute, not one of Rubban's own folders); existence and readability are checked when it is chosen and at launch, so a project whose lead folder vanished still loads and can be repaired (FR-039). |
| `[lead] inherit` | list of absolute paths | Inherited instruction files kept for a chosen lead folder; nothing by default (FR-036a). Only meaningful with `folder`. |
| `[lead] overlap_confirmed` | list of `{project, participant, path}` | Overlaps the owner confirmed (FR-037, FR-038): `participant` is a member id or `lead`, `path` the resolved folder at confirmation. A confirmation counts only while both paths are unchanged; any add, relocate, restore or lead-folder change that creates or changes an overlap needs a new one (sent as `overlap_confirmed` in that request). |
| `[lead] detected` | signals | Baseline for "signals changed" (as `[[members]] detected`). |
| `[[members]] detected` (existing) | signals | The accepted baseline: set at create/add and by **refresh**; observations compare with it and never change it (FR-018). |
| `[[members]] id` | slug, 12 chars | Written once when the member is created (or first saved by 012 for an existing member), never edited; identity across renames (R1). |
| `[[members]] archived_at` | timestamp, optional | Absent = active (FR-015). |
| `members` | list | May be empty when `[lead] enabled = true`; a project with no member and no lead is invalid (`no_agents`) (FR-012). |

Existing validations unchanged: names (slug, reserved), role length, side-window names, bypass
refusal, unique names. Revision for stale saves: the file's SHA-256, compared on every board save
(FR-016; 002 uses it for the brief only, so 012 adds it to the settings and member routes).

## New tables (v21)

```text
scan_folder(
  path TEXT PRIMARY KEY,            -- resolved absolute path
  added_by TEXT,                    -- board_user.id, NULL from the CLI
  source TEXT NOT NULL CHECK (source IN ('board','cli')),
  added_at TEXT NOT NULL)

setup_token(
  id INTEGER PRIMARY KEY CHECK (id = 1),   -- at most one
  token_hash BLOB NOT NULL,                -- SHA-256 of the secret
  issued_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,                -- issued_at + 15 min
  used_at TEXT)

agent_alias(
  workspace TEXT NOT NULL,
  old_name TEXT NOT NULL,
  agent_id TEXT NOT NULL,           -- members.id
  renamed_at TEXT NOT NULL,
  PRIMARY KEY (workspace, old_name))

removed_agent(
  workspace TEXT NOT NULL,
  name TEXT NOT NULL,
  agent_id TEXT NOT NULL,
  removed_at TEXT NOT NULL,
  removed_by TEXT,                  -- board_user.id or NULL (CLI)
  PRIMARY KEY (workspace, agent_id))

removed_project(
  name TEXT PRIMARY KEY,
  prefix TEXT NOT NULL,
  history_max_age_days INTEGER,     -- the project's retention when removed
  history_max_messages INTEGER,
  removed_at TEXT NOT NULL,
  removed_by TEXT)

folder_observation(
  workspace TEXT NOT NULL,
  agent TEXT NOT NULL,              -- '' for the lead
  state TEXT NOT NULL CHECK (state IN ('present','missing','unreadable','refused')),
  signals TEXT NOT NULL,            -- JSON list, as detected
  inherited TEXT NOT NULL,          -- JSON list of {path, decided, excludable}
  seen_before TEXT NOT NULL CHECK (seen_before IN ('yes','no','unknown')),
  observed_at TEXT NOT NULL,
  PRIMARY KEY (workspace, agent))
```

## Changed tables (v21)

- `ticket_agent`: `removed INTEGER NOT NULL DEFAULT 0` — a removed agent in a shared ticket after
  its records were deleted (FR-031).
- `launch_record`: `roster_hash TEXT` — the lead's roster at launch, for "roster changed" (FR-036).
- `settings_change` (002): gains `source TEXT CHECK (source IN ('board','cli'))` (the v15 table had no such column; rows from before v21 read NULL, "not known"); new `setting` values:
  `member.add`, `member.rename`, `member.archive`, `member.restore`, `member.remove`,
  `member.relocate`, `member.edit`, `lead.folder`, `lead.inherit`, `lead.enabled`, `lead.model`, `lead.remote_control`, `lead.detected`, `tickets.prefix`, `project.create`,
  `project.archive`, `project.restore`, `project.remove`, `scan_folder.add`, `scan_folder.rm`
  (FR-028).

No other column changes: member names stay in their columns; a rename rewrites them (R1).

## Files

- `<state>/reset.lock`: the reset barrier (shared by work, exclusive for a reset; research R11).
- `<state>/rename-<ws>.json`: a rename in progress (research R1), finished on the next run.
- `<state>/reset.json`: `{started_at, phase: "stopping" | "deleting", by}` while a reset runs
  (R11). Owner-only (0600).
- `<state>/workspaces/<ws>/launch/<launch>.prompt.md`: now also carries the lead's roster and
  inlined brief (R2).
- `<state>/workspaces/<ws>/lead/CLAUDE.md` and `brief.md`: no longer written (R2); removed on the
  lead's next start.

## State transitions

```text
Agent:   active ──archive──▶ archived ──restore──▶ active
         active|archived ──remove──▶ removed (records kept, labelled)
         removed ──retention|clear|purge──▶ gone
         (archive/remove/rename refused while live: FR-014)

Project: active ──archive──▶ archived ──restore──▶ active
         active|archived ──remove──▶ removed ──retention|clear|purge──▶ gone
         (refused while any session is live: FR-022)

Setup token: issued ──submit ok──▶ used ; issued ──15 min──▶ expired ; issued ──new rub up──▶ replaced

Reset:   idle ──start──▶ stopping ──all stopped──▶ deleting ──done──▶ idle (first start)
         stopping ──a session did not stop──▶ idle (nothing deleted, reported)
```

## Migration v20 → v21

Create the new tables and columns. No data step (the maintainer starts the DB blank; an existing
DB migrates with empty new tables). Member ids are written to a project file the first time 012
saves it (or when `rub member` changes it); until then an id-less member is identified by name,
and a rename first writes its id.
