# Contract — board service (002 additions and changes)

Extends [../../001-rub-mvp/contracts/service-api.md](../../001-rub-mvp/contracts/service-api.md).
Auth, CSRF, forwarded headers, cookies, origin checks and the error shape
(`{"error":{"code","params"}}`, text from the catalogue) are unchanged. Every new route requires
sign-in and calls `authorize(user, action, target)`; new actions are listed per route.

`{p}` = project (workspace slug), `{c}` = conversation id.

## Projects and spaces

| Method + path | Action | Purpose |
|---|---|---|
| `GET /api/v1/projects` | `board.read` | Summaries (data-model "Project summary") for every project, grouped by space order. |
| `POST /api/v1/projects/{p}/start` / `stop` | `project.start` / `project.stop` | FR-024. 202; 403 `board_start_disabled` (start); 409 `project_busy` (per-project lock), `folder_held` (`params.conversation`); partial results as `{"members":{"app":"started|failed:<code>"}}`. |
| `GET /api/v1/projects/{p}` | `board.read` | 001 `GET /workspace` body for that project plus `history`, `board.start_conversations`, per-member `brief`, `worktrees`. |
| `GET /api/v1/spaces` | `board.read` | `{spaces:[{name, title, projects:[…], missing:[…]}], unassigned:[…]}` in file order. |
| `POST /api/v1/spaces` | `space.edit` (owner) | `{name, title}` → 201 `{space}`; 400 `bad_slug`, `title_too_long`; 409 `space_exists`. |
| `PATCH /api/v1/spaces/{s}` | `space.edit` | `{title?, position?}` → 200; 404 `unknown_space`. |
| `DELETE /api/v1/spaces/{s}` | `space.edit` | 204; projects become unassigned, never deleted (FR-060). |
| `PUT /api/v1/spaces/{s}/projects` | `space.edit` | `{projects:[…]}` (ordered) → 200; a project listed here is removed from any other space. |
| `PATCH /api/v1/projects/{p}/settings` | `project.settings` (owner) | `{history?:{max_age_days, max_messages}, start_conversations?}` → 200 (writes the workspace TOML; FR-006, FR-018); 400 `out_of_range`. |
| `GET/POST /api/v1/projects/{p}/presets` · `PUT/DELETE …/presets/{name}` | `board.read` / `project.settings` | FR-019: preset fields per contracts/workspace-config.md; 400 for any unknown field (no permission field exists). |
| `PATCH /api/v1/projects/{p}/members/{m}` | `project.settings` (owner) | `{brief?: bool, worktrees?: bool}` → 200 (FR-051, US8). Turning `worktrees` on returns `{notice:"worktrees_write_inside_member"}` for the board to show before saving is confirmed (`confirm: true` required). |

`GET /api/v1/workspace` (001) stays as an alias returning the first running project, for old
boards; the new board does not use it.

## Conversations

| Method + path | Action | Purpose |
|---|---|---|
| `GET /api/v1/projects/{p}/conversations?member=&lead=&state=&before=&limit=` | `board.read` | List items (data-model), newest activity first, paged by `before` (cursor = last_activity_at,id). Pinned flag is the viewer's. |
| `POST /api/v1/projects/{p}/conversations` | `conversation.start` | `{member\|lead:true, mode:"normal"\|"plan", with?:[member…] (lead plan only, FR-041), worktree?, preset?}`. 202 `{conversation}`; 403 `board_start_disabled` (FR-018); 409 `folder_held` (`params.conversation`, `params.project`), `worktrees_not_enabled`, `unsupported` (`params.capability`), `project_stopped_member_missing`. |
| `GET /api/v1/conversations/{c}` | `board.read` | Item + `record` (newest 200, `before` cursor for older), `pruned`, `plan` (latest plan document `{name, sha256, created_at, text, truncated, reviewed:{user,at}\|null}` or null), `reviews`. |
| `POST /api/v1/conversations/{c}/resume` | `conversation.resume` | 202; 403 `board_start_disabled`; 409 `not_resumable` (`params.reason`), `folder_held`, `running`. A launch failure answers 202 and is reported as a `resume_failed` lifecycle event and `resumable: {value:"no", reason:"failed"}`. |
| `POST /api/v1/conversations/{c}/related` | `conversation.start` | FR-013a: 202 `{conversation}` (origin `related`); same refusals as start. |
| `POST /api/v1/conversations/{c}/branch` | `conversation.branch` | `{worktree?}`. 202 `{conversation}` (the new one); same 403/409s. |
| `POST /api/v1/conversations/{c}/stop` | `conversation.stop` | 202; 409 `not_running`. |
| `PATCH /api/v1/conversations/{c}` | `conversation.rename` / `conversation.archive` | `{title?, archived?}`. 409 `running` for archive (FR-034). Title ≤ 200 chars, control characters refused. |
| `PUT` / `DELETE /api/v1/conversations/{c}/pin` | `conversation.pin` | Per viewer. |
| `DELETE /api/v1/conversations/{c}/record` | `conversation.clear` | FR-035: deletes record rows, plan documents and their index entries. |
| `POST /api/v1/conversations/{c}/compose` | `session.type` | 001 compose, addressed by conversation (its running launch). 409 `not_running` when stopped. 001 `/cards/{id}/compose` stays. |
| `POST /api/v1/conversations/{c}/reviews` | `plan.review` | `{target_kind:"reply"\|"plan_file", target_ref}`. 409 `stale_target` if the reply is gone or the file hash changed. |
| `GET /api/v1/conversations/{c}/timeline` | `board.read` | Lifecycle events + observations (kind, source, at), never content (FR-036). |
| `POST /api/v1/conversations/{c}/implement` | `conversation.start` + `conversation.stop` | FR-044, R19. Step 1 without `confirm`: 200 `{members:[{member, holding:{conversation, start_mode}\|null}]}`. Step 2 `{members:[…], confirm:true}`: stops the listed plan conversations, starts normal ones, 202 `{results:[{member, outcome:"started"\|"stop_failed"\|"start_failed", conversation?, code?}], draft}` (draft = plan text, not sent); 403 `board_start_disabled`. |

## Search

`GET /api/v1/search?q=&project=&space=&member=&since=&until=&author=me|agent&cursor=` —
`board.read`. `q` is plain text (quoted for FTS5 by the server; operators are not exposed).
Results `{conversation, project, member, created_at, excerpt:{text, highlights:[[start,end]…]}}`,
50 per page, newest first, plus `"scope":"records_and_titles"`. 400 `query_too_short` (< 2
characters).

## Brief

`GET /api/v1/projects/{p}/brief` (`board.read`) → `{revision, instructions, docs:[{name,size}],
updated_at, updated_by}`. `PUT /api/v1/projects/{p}/brief` (`brief.edit`, owner) with
`{instructions, base_revision}` → 409 `stale_revision` on a concurrent edit.
`POST /api/v1/projects/{p}/brief/docs` (multipart, ≤ 10 MB total) and `DELETE …/docs/{name}`.

## Live (WebSocket, changed)

Every message gains `"project"`. New messages:
- `{"type":"summary","projects":[…]}` on connect, on change, and at least every 10 s;
- `{"type":"conversation","conversation":{…}}` when any list-visible field changes;
- `{"type":"record","conversation":"…","messages":[…]}` for new rows of a conversation the client
  opened (`{"type":"open","conversation":"…"}` from the client; one at a time).
001 `cards` and `threads` messages remain for the conversation's running launch.
