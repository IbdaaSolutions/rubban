# Contract: board API (012)

All routes are under `/api/v1`, JSON, and behave like existing routes: sign-in session, Origin
check and CSRF on writes, `authz` actions. **Owner** below means the new `Action.SETUP` (owner
only, like `PROJECT_SETTINGS`). A non-owner gets `403 forbidden` with no folder name in the body
(FR-027). Errors are `{"error": code, "params": {...}}`; codes are catalogue keys under
`errors.` on the board.

While a reset runs every write below, every start and every scan or browse returns `503 resetting`.

Add, restore, relocate and lead-folder requests take an optional `overlap_confirmed` list (data-model.md); a new or changed overlap with the lead without one is `409 overlap_unconfirmed`. Names held by kept records or old links are `409 name_held`.

## Setup (the only routes without sign-in)

| Method | Path | Body / query | Result |
|---|---|---|---|
| GET | `/-/setup` (static page) | — | The setup page. Consumes nothing. `Referrer-Policy: no-referrer`. |
| POST | `/setup/owner` | `{secret, username, password}` | 201 `{user, csrf}` + session cookie. The secret is checked first: 403 `setup_invalid` (wrong, used, expired or replaced); only with a valid secret, 409 `owner_exists`; 400 for the same username/password rules as `rub user add` (`username_required`, `password_too_short` with `{min}`; non-string fields `bad_request`); with a valid secret the 409 is checked before the 400s. Rate-limited as sign-in. One transaction (R5). |

## Scan folders and browsing (owner)

| Method | Path | Body / query | Result |
|---|---|---|---|
| GET | `/scan-folders` | — | `[{path, added_at, source}]` |
| POST | `/scan-folders` | `{path}` | 201. 400 `not_a_folder`, 409 `refused_by_system` (with `{hint_app}`), 400 `rubban_folder` for Rubban's own folders. Path resolved before storing. |
| DELETE | `/scan-folders?path=` | — | 204. Agents already inside it keep working (their folders stay allowed for their project). |
| GET | `/folders/browse?path=` | — | `{path, entries: [{name, path, state, signals}]}`; `state` ∈ `present`, `refused`, `unreadable`. 403 `outside_scan_folders`. Never lists skipped paths (R7). |
| POST | `/scan` | `{folder, show_folded?: bool}` | `{folder, status: "complete" \| "stopped_early", bound?: "depth" \| "count" \| "time", entries: [{path, state: "refused" \| "missing"}], candidates: [{path, name, signals, depth, inside?, already_in?: [{project, agent}], seen_before}]}` (FR-006, FR-018a). |
| GET | `/inherited?folder=` | — | `[{path, origin, effect, excludable}]` — the files a session in that folder would inherit (as `rub init`'s checklist). |

## Projects (owner)

| Method | Path | Body | Result |
|---|---|---|---|
| POST | `/projects` | `{name, root, prefix, lead: {enabled, folder?, inherit?, model?, overlap_confirmed?}, members: [{name, path, role, model, start_commands, inherit, detected, brief, worktrees, remote_control, bypass_permissions}], tickets: {folder_limit, lead_may_add_agents}, remote_control}` | 201 `{project}`. Every CLI validation (FR-012) with the CLI's codes; 409 `name_taken` / `prefix_taken` (including removed projects); 409 `overlap_unconfirmed` with `{overlaps:[{kind, project, agent, path}]}` (FR-037/038); 409 `path_changed` with `{path}` if a folder vanished since the scan. Writes only the project file (FR-009). |
| POST | `/projects/{p}/archive` | — | 200. 409 `project_live` with `{sessions}`. |
| POST | `/projects/{p}/restore` | — | 200. |
| DELETE | `/projects/{p}` | `{clear_records: bool}` | 200 `{cleared: {...counts}}`. 409 `project_live`. |
| GET | `/projects?archived=1` | — | Archived projects (Home's Archived list). Normal `/projects` omits them. |
| GET | `/removed-projects` | — | Removed projects whose records are kept: `[{name, prefix, removed_at, expires_at}]`; their records are read through the existing history routes with `?removed=1`. |
| POST | `/projects/{p}/agents/{id}/refresh` | `{revision}` | Records the current signals as the accepted baseline (FR-018). |

## Agents (owner, except GET)

| Method | Path | Body | Result |
|---|---|---|---|
| GET | `/projects/{p}/agents` | — | `{revision, lead: {...settings, folder_kind: "rubban" \| "chosen", observation}, agents: [{id, name, path, role, model, start_commands, inherit, brief, worktrees, remote_control, bypass_permissions, archived_at, live: [{conversation, ref}], observation: {state, signals_changed, undecided, seen_before, observed_at}}]}`. Any signed-in user; non-owners get the same view with no actions (FR-027, as project settings today). |
| POST | `/projects/{p}/agents` | `{revision, member: {...}}` | 201. CLI validations; 409 `stale` with current `{revision, agents}` (FR-016). |
| PATCH | `/projects/{p}/agents/{id}` | `{revision, changes: {...}}` | 200 `{applies_to: "new_threads", live}` when live threads exist. Rename while live → 409 `agent_live`. Bypass needs `confirm` after its notice (as today). |
| POST | `/projects/{p}/agents/{id}/archive` | `{revision}` | 409 `agent_live` with `{threads, side_windows, requests, starting}` (FR-014); 409 `no_agents` if it leaves no agent and no lead. |
| POST | `/projects/{p}/agents/{id}/restore` | `{revision}` | 200; overlap check as on add. |
| POST | `/projects/{p}/agents/{id}/relocate` | `{revision, path}` | 200 `{undecided: [...]}`; path must be inside a scan folder (403 `outside_scan_folders`). |
| DELETE | `/projects/{p}/agents/{id}` | `{revision, clear_records: bool}` | 200. 409 `agent_live`, `no_agents`. |
| PATCH | `/projects/{p}/lead` | `{revision, enabled?, model?, folder?: path \| null, inherit?, overlap_confirmed?}` | 200; `folder: null` = Rubban's own folder. 409 `overlap_unconfirmed`. |

The existing `PATCH /projects/{p}/members/{member}` (brief, worktrees, remote_control) stays and
is served by the same code.

## Readiness and danger zone (owner)

| Method | Path | Body | Result |
|---|---|---|---|
| GET | `/readiness?project=` | — | `{checked_at, groups: [{group, checks: [{id, result: "found" \| "too_old" \| "missing" \| "unknown", found?, needed?, source}]}], folders: [{project, agent, state, seen_before, source, observed_at}]}` |
| POST | `/danger/purge-removed` | `{password, confirm}` | 200 `{deleted: {agents, projects, threads, tickets, attachments}}`. 403 `bad_password`; 400 `bad_confirm`. |
| POST | `/danger/reset` | `{password, confirm}` | 202 `{phase}`; then the session ends. 409 `reset_blocked` with `{sessions}` if a session did not stop (nothing deleted). |

`confirm` is the word the page asks the owner to type (from the catalogue, per locale); the server
compares it with that locale's catalogue value.

## Live push

`summary` gains `setup: {owner_exists}` for the first-start state and `reset: {phase} | null`.
Project and agent changes bump the existing workspace revision, so open boards refresh.

## As built in T018 (deviations from the tables above)

- Error bodies are the app's own `{"error": {"code", "params"}}`.
- `POST /scan-folders`: also `path_not_absolute` (400) and `folder_unreadable` (409); `rubban_folder`
  covers the whole skip set (Claude config and credential folders too); `refused_by_system` params
  are `{path, hint_app}` (`hint_app` may be null); success is 201 `{path, added_at, source}`.
  `DELETE` of an unknown folder is 404 `scan_folder_unknown`. Scan-folder changes are recorded with
  `workspace = ""`.
- `GET /folders/browse`: `path` required; answer has `state`; a skipped path is 403
  `outside_scan_folders`.
- `GET /inherited` items are `{path, kind, origin, effects[], excludable, why?, via?}`; a folder is
  allowed inside a scan folder or as any project's agent or lead folder; missing → 409 `path_changed`.
- `GET /readiness` without `project=` reports every project; unknown project 404 `not_found`.
- `POST /projects` returns 201 `{project, revision, overlaps}` (agent-with-agent overlaps are only
  reported). `409 overlap_unconfirmed` items carry `{subject, subject_path, project, agent, path}`;
  the request confirms by sending those items back as `lead.overlap_confirmed` (the new project's
  members have no ids until the file is written). Member and lead folders must be inside a scan
  folder (403 `outside_scan_folders`); the root must exist (`path_changed`); paths are stored
  resolved; a prefix equal to the derived one is not written; unknown top-level keys are 400
  `bad_request`; model validation failures return the model's own code with 400.
- Writes, scans and browse return 503 `resetting` through the real reset barrier.
- Validation errors from `POST /projects` and the agent/settings routes carry `loc` (dotted field
  path, e.g. `members.1.role`) and, under `members.N`, `member` (the name as sent) in `params`.
- `unsafe_location.reason` is one of `location_inside_protected_tree`, `unsafe_parent`,
  `not_a_real_directory`, `wrong_owner`, `wrong_mode`.
- `POST /setup/owner` has no Origin check or CSRF token, like `POST /auth/login`: it authenticates
  with the one-time secret in its body, and the session cookie it sets is SameSite=strict.
- `POST /projects` `409 path_changed` params are `{path, member?}`: `path` exactly as the request
  spelled it; `member` (the agent's name as sent) only for a member's folder, never for the root or
  the lead's folder.
- `403 outside_scan_folders` params (owner side) are `{path}` (as sent) for browse, scan, inherited
  and relocate, and `{path, member?}` for `POST /projects` (`member` only for a member's folder).
