# Contract — board service (002 additions and changes)

Extends [../../001-rub-mvp/contracts/service-api.md](../../001-rub-mvp/contracts/service-api.md).
Auth, CSRF, forwarded headers, cookies, origin checks and the error shape
(`{"error":{"code","params"}}`, text from the catalogue) are unchanged. Every new route requires
sign-in and calls `authorize(user, action, target)`; new actions are listed per route.

`{p}` = project (workspace slug), `{c}` = conversation id.

## Projects and spaces

| Method + path | Action | Purpose |
|---|---|---|
| `GET /api/v1/projects?space=` | `board.read` | Summaries (data-model "Project summary") for every project, grouped by space order (each space's own project order), unassigned last; each carries `space` (name or null). `space=` keeps one space's projects; 404 `unknown_space`. The live `summary` message carries the same rows and is pushed again after any space change. |
| `POST /api/v1/projects/{p}/start` / `stop` | `project.start` / `project.stop` | FR-024. 202; 403 `board_start_disabled` (start); 409 `project_busy` (per-project lock), `folder_held` (`params.conversation`); partial results as `{"members":{"app":"started|running|resumed|started_new|clash|missing_path|folder_held|tmux_failed|brief_invalid|failed:<code>"}, "lead":"…", "detail":{"<member or lead>":{"conversation","project"}}}` (`detail` only for `folder_held`; `failed:<code>` carries the launch refusal's own code, e.g. `launch_busy`, `unsupported`, `claude_missing`, `not_resumable`, `running`, `archived`). Stop answers `{"stopped":[tmux sessions], "copies":[{conversation, member, worktree, copy_path}]}`: the separate copies of the conversations it ended, which stay, the user's (FR-072). |
| `GET /api/v1/projects/{p}` | `board.read` | 001 `GET /workspace` body for that project plus `history`, `board.start_conversations`, per-member `brief`, `worktrees` and `worktree_root` (where Claude Code makes that member's copies: `<real member path>/.claude/worktrees`). |
| `GET /api/v1/spaces` | `board.read` | `{spaces:[{name, title, projects:[…], missing:[…]}], unassigned:[…]}` in file order. |
| `POST /api/v1/spaces` | `space.edit` (owner) | `{name, title}` → 201 `{space:{name, title, projects, missing}}`; 400 `bad_slug`, `title_too_long` (`params.max`), `bad_request` (empty title or control characters); 409 `space_exists`. |
| `PATCH /api/v1/spaces/{s}` | `space.edit` | `{title?, position?}` (position: 0-based place in the order) → 200 `{space}`; 404 `unknown_space`; 400 as above or a position out of range. |
| `DELETE /api/v1/spaces/{s}` | `space.edit` | 204; projects become unassigned, never deleted, no workspace file touched (FR-060); 404 `unknown_space`. |
| `PUT /api/v1/spaces/{s}/projects` | `space.edit` | `{projects:[…]}` (ordered) → 200 with the whole `GET /spaces` body (other spaces may have lost a project); a project listed here is removed from any other space; names in this space that are no longer projects (`missing`) are kept after the listed ones; 404 `not_found` (`params.project`) for a listed name that is no project, `unknown_space`. |

A `spaces.toml` the service cannot use (invalid, or a link) answers 409 `spaces_invalid` on the space routes; summaries then show every project with `space: null`. A change that would make `spaces.toml` larger than 256 KB is refused with 409 `spaces_too_large` before the file is replaced. The live `summary` message carries `spaces_revision`: a 16-hex-digit hash of `spaces.toml` (null when there is none), so a board notices any space change, including a rename.
| `PATCH /api/v1/projects/{p}/settings` | `project.settings` (owner) | `{history?:{max_age_days, max_messages}, start_conversations?}` → 200 (writes the workspace TOML; FR-006, FR-018); 400 `out_of_range`. |
| `GET/POST /api/v1/projects/{p}/presets` · `PUT/DELETE …/presets/{name}` | `board.read` / `project.settings` | FR-019: preset fields per contracts/workspace-config.md; 400 for any unknown field (no permission field exists). |
| `PATCH /api/v1/projects/{p}/members/{m}` | `project.settings` (owner) | `{brief?: bool, worktrees?: bool}` → 200 (FR-051, US8). Turning `worktrees` on returns `{notice:"worktrees_write_inside_member"}` for the board to show before saving is confirmed (`confirm: true` required). |

`GET /api/v1/workspace` (001) stays as an alias returning the first running project, for old
boards; the new board does not use it.

## Conversations

| Method + path | Action | Purpose |
|---|---|---|
| `GET /api/v1/projects/{p}/conversations?member=&lead=&state=&archived=&cursor=&limit=` | `board.read` | `{items, next_cursor}`: running first, then the viewer's pinned, then newest activity (FR-004), across pages; `cursor` is the opaque `next_cursor` (400 `bad_cursor` otherwise). Items carry `state_source`/`state_at` (FR-081). |
| `POST /api/v1/projects/{p}/conversations` | `conversation.start` | `{member\|lead:true, mode:"normal"\|"plan", with?:[member…] (lead plan only, FR-041; else 400 `with_needs_lead_plan`), worktree?, confirm?, preset?}`. A `preset` brings its own mode: with `mode` or `with` it is 400 `bad_request`. The board-start switch is checked before anything else runs (403 `board_start_disabled`). `worktree` (a slug, members with `worktrees = true` only; else 409 `worktrees_not_enabled` with `params.member`, 400 `bad_worktree`): while that copy does not exist yet and `confirm` is not `true`, 409 `{notice:"worktree_created_inside_member", path}` names where Claude Code will create it and nothing starts (FR-071). 202 `{conversation}`, plus `members:[{member, outcome:"started"\|"start_failed", conversation?, code?, params?}]` when `with` was given (origin `plan_member`, `origin_id` = the lead's conversation); 403 `board_start_disabled` (FR-018); 409 `folder_held` (`params.conversation`, `params.project`), `worktrees_not_enabled`, `unsupported` (`params.capability`), `project_stopped_member_missing`. |
| `GET /api/v1/conversations/{c}` | `board.read` | Item + `record` (newest 200, `before` cursor for older), `pruned`, `plan` (latest plan document `{name, sha256, ref, created_at, text, truncated, size, reviewed:{user,at}\|null}` or null; lead plan conversations only), `reviews` `[{target_kind, target_ref, user, user_removed, mine, at}]`. Every item also carries `permission_mode` `{value, source, at, age_seconds}` — all null unless live and reported by a hook, never derived from `start_mode`. |
| `POST /api/v1/conversations/{c}/resume` | `conversation.resume` | 202; 403 `board_start_disabled`; 409 `not_resumable` (`params.reason`), `folder_held`, `running`. A launch failure answers 202 and is reported as a `resume_failed` lifecycle event and `resumable: {value:"no", reason:"failed"}`. |
| `POST /api/v1/conversations/{c}/related` | `conversation.start` | FR-013a: `{mode?: "normal"\|"plan"}` (default `normal`: nothing is carried over but the link, not even the origin's mode; another value is 400). 202 `{conversation}` (origin `related`), in the member's own folder even when the origin ran in a separate copy; same refusals as start. |
| `POST /api/v1/conversations/{c}/branch` | `conversation.branch` | 202 `{conversation}` (the new one); same 403/409s. A branch runs where its origin ran (a copy conversation's branch in that same copy, needing its opt-in); `worktree` in the body is refused (400 `bad_request`): Claude Code keeps a conversation under its own folder, so a new copy cannot resume it (F9, S5). |
| `POST /api/v1/conversations/{c}/stop` | `conversation.stop` | 202; 409 `not_running`. |
| `PATCH /api/v1/conversations/{c}` | `conversation.rename` / `conversation.archive` | `{title?, archived?}`. 409 `running` for archive (FR-034). Title ≤ 200 chars, control characters refused. |
| `PUT` / `DELETE /api/v1/conversations/{c}/pin` | `conversation.pin` | Per viewer. |
| `DELETE /api/v1/conversations/{c}/record` | `conversation.clear` | FR-035: deletes record rows, plan documents and their index entries. |
| `POST /api/v1/conversations/{c}/compose` | `session.type` | 001 compose, addressed by conversation (its running launch). 409 `not_running` when stopped. 001 `/cards/{id}/compose` stays. |
| `POST /api/v1/conversations/{c}/reviews` | `plan.review` | `{target_kind:"reply"\|"plan_file", target_ref}`. 409 `stale_target` if the reply is gone or the file hash changed. |
| `GET /api/v1/conversations/{c}/timeline` | `board.read` | Lifecycle events + observations (kind, source, at), never content (FR-036). |
| `POST /api/v1/conversations/{c}/implement` | `conversation.implement` (a role holding it holds both `conversation.start` and `conversation.stop`) | FR-044, R19. Step 1 without `confirm`: 200 `{members:[{member, holding:{conversation, start_mode}\|null}]}`. Step 2 `{members:[…], confirm:true, holders:{<member>:"<conversation id>"\|null}}` names, for every listed member, the holder step 1 showed (400 `bad_request` unless there is exactly one entry per member). If any holder changed since: 409 `holder_changed` (`params.member`), nothing stopped. Then, per member under its launch lock from the re-check through stop and start (a change found there: that member's outcome is `start_failed` with `code:"holder_changed"`), it stops the confirmed plan conversation and starts a normal one, 202 `{results:[{member, outcome:"started"\|"stop_failed"\|"start_failed", conversation?, code?, params?}], draft}` (draft = the newest reviewed plan or reply still kept, not sent). Only a holder in plan mode is stopped; a normal-mode holder gives `start_failed`/`folder_held`. 409 `not_reviewed` (nothing reviewed is kept); 403 `board_start_disabled` (checked before anything stops); 404 `unknown_member`. |

Conversation items carry `pruned` and `pruned_at` (when retention last removed rows; it changes on
every sweep that removes some, so a board drops older pages it loaded). Conversation items carry `worktree` (slug or null) and `copy_path` (where its copy is, or null):
after stop or archive the board tells the user the copy is theirs to keep or remove (FR-072).

## Search

`GET /api/v1/search?q=&project=&space=&member=&since=&until=&author=me|agent&cursor=` — `space=`
keeps that space's projects (with `project=` outside it: no results); 404 `unknown_space`;
`board.read`. `q` is plain text (quoted for FTS5 by the server; operators are not exposed).
Results `{conversation, project, member, created_at, excerpt:{text, highlights:[[start,end]…]}}`,
50 per page, newest first, plus `"scope":"records_and_titles"`. 400 `query_too_short` (< 2
characters).

## Brief

Every route answers with the brief as it is now: `{revision: int|null, instructions, docs:[{name,size}],
updated_at: str|null, updated_by: display name|null}` (`updated_by` is null for a CLI change or an
edit found on disk). Changes are the owner's (`brief.edit`); reading is `board.read`.

- `GET /api/v1/projects/{p}/brief` → 200; 409 `brief_unreadable` when the brief folder in config
  holds a link or a badly named file (Rubban never reads through it).
- `PUT /api/v1/projects/{p}/brief` with `{instructions, base_revision: int|null}` → 200; 409
  `stale_revision` (`params.revision` = the current one) on a concurrent edit; 400
  `instructions_too_long` (> 16 KB of UTF-8), `bad_text` (NUL), `bad_request`; 413
  `instructions_too_long` when the body itself passes 64 KB (read in chunks, before parsing).
- `PUT /api/v1/projects/{p}/brief/docs/{name}` with the raw file as the body
  (`application/octet-stream`; no multipart parser, so no new dependency) → 200; 400 `bad_name`
  (`[A-Za-z0-9._-]{1,100}`), 409 `too_many_docs` (50), 413 `docs_too_large` (10 MB in all). A
  document with an existing name replaces it.
- `DELETE /api/v1/projects/{p}/brief/docs/{name}` → 200; 404 `unknown_doc`.

Each change is a new revision, and every open board is sent the conversation items that started
with a brief (`{"type":"conversation", …}`), so `brief_outdated` updates without a reload. Conversation items carry `brief_revision_started` (null: not given),
`brief_revision_current` and `brief_outdated` (started ≠ current; FR-052). A start, resume or
branch whose brief cannot be read is refused with 409 `brief_invalid` (`params.reason`).

## Live (WebSocket, changed)

Every message gains `"project"`. New messages:
- `{"type":"summary","projects":[…]}` on connect, on change, and at least every 10 s;
- `{"type":"conversation","conversation":{…}}` when any list-visible field changes;
- `{"type":"record","conversation":"…","messages":[…]}` for new rows of a conversation the client
  opened (`{"type":"open","conversation":"…"}` from the client; one at a time).
001 `cards` and `threads` messages remain for the conversation's running launch.
