# rubban-service API

Each porter keeps its own section.

## service-projects (manage, usage, memory, prs, prompts, routes_projects, ticket_routes)

Routes: `routes_projects::routes()` and `ticket_routes::routes()` (`Router<AppState>`), same paths,
methods, codes and authorised `Action` as app.py 1620-1779, 1895-2110, 2281-3231 and
ticket_routes.py. Uses `terminal::{PartnerLocks, Terminals}` from the board's ext map; finds `gh`
on first use and keeps `prs::Prs` in `board.ext` (no start-up wiring needed).

### `manage` (the one writer for project files; blocking, call in `spawn_blocking`)
- `ManageError::{Refused{code, params, current}, Other(anyhow)}`: `.code() .params() .current()
  .status()` (HTTP) `.exit_code()` (CLI: 2/3/4) `.validation()`; `R<T>`; `Done{workspace,
  revision, live, undecided, overlaps, deleted}`; `Confirmed{subject, subject_path, project,
  agent, path}`; `LeadChange{enabled, model: Option<Option<String>>, folder: Option<Option<PathBuf>>,
  inherit}`; `source` is `"board"` | `"cli"`.
- projects: `create_project(locs, &data, source, user, require_scan_folder, &confirmed)`,
  `change_project(locs, project, |data| .., source, user, revision, record_with)` (`None` =
  `settings_diff`, `Some(record_nothing)`), `archive_project`, `restore_project`,
  `remove_project(.., clear_records)`, `confirm_overlaps(locs, &ws, &confirmed)` (`rub init`),
  `revision_of`, `settings_values`, `settings_diff`.
- members: `add_member(locs, project, &data, source, user, revision, require_scan_folder,
  &confirmed)`, `edit_member(.., name, fields, ..)`, `edit_members(.., &[(name, fields)], ..,
  skip_missing)`, `rename_member(.., old, new, ..)`, `archive_member`, `restore_member(..,
  &confirmed)`, `relocate_member(.., name, &path, .., require_scan_folder, &confirmed)`,
  `remove_member(.., clear_records)`, `refresh_member(.., id|name|"lead", ..)`,
  `set_lead(locs, project, &LeadChange, ..)`.
- lifecycle: `activity(conn, project, name, starting) -> Activity`, `finish_interrupted_renames(locs,
  None)` (**service-core: call at service start**, as Python does).
- scan folders / discovery: `add_scan_folder`, `remove_scan_folder`, `scan_folders`, `browse`,
  `scan(locs, raw, show_folded)`, `inherited`, `barrier(locs) -> Flock`, `responsible_app()`.
- views: `agents_view`, `observe_agent`, `member_name`, `member_settings`, `settings_view`,
  `overlap_view`; consts `LEAD`, `PARTNER_SUFFIX`, `EDITABLE`, `LEAD_EDITABLE`, `HOST_WIDE`.

### `usage`
- `card_fields(conn, &launch, &card, &obs, now, show_cost) -> Result<Value>` (an object),
  `session_reset(conn, &launch, &card) -> Result<Option<String>>`,
  `plan_json(conn, now: Option<_>) -> Result<Value>` (`Null` = none), `plan_signature(&Value)`,
  `report(conn, &Scope, range, today) -> Result<Value>`, `Scope{projects, show_cost, member, model, q}`,
  `range_days`, `missing`, `rate_limited`, `rate_limit_reset`, `stale`, `card_sample`, `SOURCE`.

### `memory`, `prs`, `prompts`
- `memory::{listing(member, config, ambiguous) -> Vec<Entry>, Entry::json(now), open_entry ->
  Result<OwnedFd, NotFoundError>, content(fd, name) -> Result<Option<Value>, CredentialsError>,
  entry_name, ambiguous(member, &others), memory_name}`.
- `prs::{Prs::new(gh), Prs::{cached, keep, lock_for, release_lock}, find_gh, fetch(gh, folder) -> Value,
  run (fixed argv only, cleared environment), parse_prs, checks, outcome}`.
- `prompts::{check_new(&body, &ws) -> NewPrompt, check_change(&body), prompt_json(&p, &names),
  label_problem, prompt_text_problem, PromptInvalidError{code}, LABEL_MAX}`.

## service-core (app, auth, authz, access, proxyheaders, setup, server_routes, runner, ingest, live, summary, reconcile, remote, readiness, credentials)

Contract and conventions: top doc comment of `src/app.rs`. Python line ranges ported: app.py
1–739, room GET/DELETE, readiness, danger, users, live WS, console-off, static catch-all.

### `app`
- `Board::new(conn, locs, service) -> Arc<Board>`; `board.db()` (std MutexGuard — never across
  `.await`, never while calling `live::*` that take `&Board`), `service()`, `set_service`,
  `trusted()`, `claude_version()`, `workspace(Option<&str>)`, `projects()`, `active_projects(archived)`,
  type map `ext::<T>() / ext_get / ext_set`; fields `locs, remote, live, access, reset_note,
  restart, settings_seen`. `AppState = Arc<Board>`.
- `Conn` (connect info: remote + local addr; serve with `into_make_service_with_connect_info::<Conn>()`), `conn_of(&Extensions)`.
- `Req` extractor: `method headers peer local path query ws_gate`; `header`, `query_param`,
  `cookie`, `header_map`, `origin(&board)`, `session(&board)`, `guard(&board, Option<Action>, write, target) -> ApiResult<Session>`, `viewed(&board)`, `opens_locally(&board)`.
- `allowed(&s, action, target)`, `error(status, code, params)`, `err(status, code)`, `ApiError::header`,
  `ApiResult<T = Response>`, `ok_json`, `json_status`, `json_object(&[u8])`, `capped_body/capped_json(Body, limit)`, `BodyTooLarge`.
- `launch_remote_control(&body) -> ApiResult<RemoteControlChoice{Follow, Switch(bool), Named(String)}>`, `rc_name`,
  `tool_on`, `tool_switches`, `ticket_settings`, `removed_project_json`, `active_locales()`,
  `signed_in(board, user, origin, body, status)`, `board_index(headers)`, `static_dir()` (`RUBBAN_STATIC_DIR`, else the
  source tree's `src/rubban/service/static`, else `static/` beside the executable).
- `ConsoleSwitch` (for `/me`), consts `COOKIE CSRF_HEADER WS_CLOSE_FORBIDDEN BRIEF_BODY_MAX PROMPT_BODY_MAX ATTACHMENT_HEADERS ROOM_EVERYONE DANGER_CONFIRM_KEY REPLIES_SHOWN REPLY_PROJECTS_MAX REPLY_CHARS`.
- `create_app(board) -> Router` (runs `prepare`: unsent-upload sweep, file-note release, interrupted reset/renames).
- `app::deps`: adapters into other porters' modules (usage, files, plans, workbench_files,
  attachments, terminal, console, prs, composer) and `attach_services(&board)` (service start).
- `app::more::stop_everything(conn, locs, origin)` (the reset's stop hook; usable by `rub reset`).

### `auth` / `authz` / `setup`
- argon2-cffi-compatible: `hash_password`, `verify_password`, `needs_rehash`, `authenticate(conn, user, pw)`,
  `authenticate_with(|| conn, user, pw)` (shared connection: taken for the row and the rehash, never through the verify),
  `create_user[_hashed]`, `get_user`, `find_user`, `list_users`, `display_names`, `set_password[_hashed]`,
  `remove_user`, `update_preferences(conn, id, Preferences{..})`, sessions `start_session`, `session_for`,
  `session_alive`, `csrf_ok`, `end_session`, `revoke_user_sessions`, throttle `throttled_for`, `record_failure`,
  `clear_failures`, `normalise`, `token_urlsafe`, `MIN_PASSWORD`, `METHODS`; `User`, `Session`.
- `authz::{Action (as_str = Python values), OWNER_ONLY, authorize}`.
- `setup::{issue(conn) -> secret, link(url, secret), valid, owner_exists, create_owner -> Result<User, SetupError>, PATH}`.

### `access` / `proxyheaders`
- `access::gate` (outermost middleware), `Access::{decide, would_refuse, record, view, recheck, refresh_own, is_local, is_trusted, is_blocked}`,
  `WsGate` (in request extensions on WebSocket upgrades: select on `gate.killed()` and close 1008), `claims`, `header_map`, `MAX_PEERS`, `WS_POLICY_CLOSE`.
- `proxyheaders::{Origin, resolve, origin_allowed, networks, trusted_peer, forwarded_elements}`.

### `live` (feeds keyed by a u64 id in `board.live`)
- pushes: `broadcast(&board)`, `broadcast_summaries`, `push_conversation(&board, cid)`, `close_sessions(&board, &[sid])`, `close_socket`, `user_session_ids`.
- feeds: `Live::add(session) -> (id, mpsc::Receiver<Outgoing>, Arc<Notify>)` (a queue of `FEED_QUEUE` = 256; a feed that
  fills it is dropped and the Notify ends its writer), `Live::session_ids()`; a failed query while building an update closes that feed with 1011.
- views (`conn` versions for callers holding the lock): `card_json`, `cards_for`, `workspace_json`, `conversation_json(board, conn, c, pins, ws, names)`,
  `ticket_json(board, t, ws, detail)`, `room_json(board, ws, viewer, thread, cid, chosen).await`, `thread_conversation`, `thread_meta`, `thread_names`,
  `messages_json`, `message_json`, `found_files`, `review_json`, `plan_ref`, `plan_json`, `refresh_plan`, `reviewed_plan_text`,
  `project_summary`, `project_summaries`, `board_spaces`, `summary_message`, `reset_json`, `history -> Limits`, `project_config`,
  `observed_alive`, `permission_mode`, `session_lock_json`, `session_control`, `write_state`, `shared_folder`, `busy_in`, `agent_state`, `live_launch`.

### `summary`, `ingest`, `reconcile`, `remote`, `readiness`, `credentials`
- `summary::{project_summary(conn, name, ws, user_id, space, control, composer_enabled), turn_from, needs_you, lock_json, public_origin, launch_permission_mode, card_permission_mode, unknown_mode}` (shared with the CLI).
- `ingest::{Ingest::new(locs).handle(conn, remote, line, spooled) -> (counted, Vec<Effect>), replay_spool, flush_usage, keep_only_usage, from_board, observation_kind, clean_usage, MAX_LINE}`; `ingest::Service` (socket server + effects).
- `reconcile::{Reconciler::new(ws, locs).tick(conn)` (CLI) / `plan` + `read` + `apply` (service), `sweep_retention`, `match_trust_dialog}`.
- `remote::{RemoteControl, RcState, RC_SESSION, LINK}`; `readiness::{readiness, folder_state, FolderState, listening_mode, tool_check}`;
  `credentials::{credential_name, protected_component, protected_folders, protected_path, verdict, looks_json, CREDENTIALS, TOO_LARGE}`.

### `runner` (same files as Python)
- `main_entry() -> i32` (`python -m rubban.service`), `run_foreground(locs, on_listening)`, `serve`, `start_detached`, `stop`,
  `running_pid`, `wait_running`, `listening_url`, `service_url`, `board_url`, `listen_addresses`, `board_sockets`,
  `running_install`, `foreign_version`, `pidfile`, `addresses_file`, `auto_close_all`, `Runner` (`autostart::ServiceRunner`), `RunError::AlreadyRunning`.

### Room
- `GET`/`DELETE /api/v1/room` are in `app::more`; `POST /api/v1/room` is service-conversation's (`routes_conversation`).

## service-conversation (routes_conversation, composer, attachments, plans, files, workbench_files, terminal, termbridge, console)

Routes: `routes_conversation::routes()` (app.py 740-1619, 3232-4003: compose, interrupt, retry,
compact, lock/unlock, remote-control, permission, attachments, files, notes/marks, conversation
list/get/patch/pin/record/timeline/start/resume/branch/related/stop/restart/reviews/implement,
replies, threads, POST /api/v1/room). Shared: `routes_conversation::{refused(&Board, &LaunchRefusedError) -> ApiError,
refusal_status(code), refusal_params}`. `terminal::routes()` (`GET /term/{card_id}/ws`, merge only when
`[terminal] enabled`), `console::routes()` (`/api/v1/console` GET/POST/DELETE, `/console/ws`; merge
only when console and terminal are on, and `ext_set(Arc::new(ConsoleManager::new(idle, terminals)))`).
Path params are named `{card_id} {conversation_id} {project} {attachment_id} {note_id} {thread}`.

### `composer` (the only module that presses Enter, Escape or Up)
- `composer(&AppState) -> Arc<Composer>` (one per service, in ext via `ComposerCell`); `Conn` trait
  (`impl` for `Board` and `Mutex<Connection>`), `Db = Arc<dyn Conn>`; `RcSwitch` (impl for `RemoteControl`).
- `Composer::{deliver(user, &launch, text, conversation), retry, interrupt, compact(user, &launch, capable),
  remote_control_on(&launch, &dyn RcSwitch, name), remote_control_off, answer(user, &launch, request,
  decision, digest, enabled)} -> Result<Outcome{outcome, code}, StoreError>`; `holding(resolve) ->
  Result<Held{cid}, UnsettledError>` (keep `Held` while changing things); `keep_only(&live)`; `card_of`.
- Pure: `text_problem`, `MAX_CHARS`, `RETRY_TEXT`, `COMPACT_TEXT`, `parse_dialog`, `command_digest`,
  `answerable`, `rc_panel_cursor`, `may_interrupt`, `holds_only/holds_exactly/shows_pasted`,
  `dialog_wanted/bind_dialog/remember_dialog(conn, &launch)`, card blocks `block_reason,
  remote_control_block, interrupt_block, retry_block, compact_block, attach_block`.

### `attachments`, `plans`, `files`, `workbench_files`
- `attachments::{UploadSlots (ext), store(&Db, &locs, stream, cid, launch, user, name, limit),
  resolve_for_send, delivered_text, release, read, delete_upload, delete_for_conversation,
  remove_folder, sweep(conn, locs), sweep_unsent(conn, locs, at, strays), sweep_strays, clean_name,
  sniff, path_of, MAX_BYTES, MAX_PER_MESSAGE}`.
- `plans::{capture(conn, locs, launch, cid, max_age) -> Option<PlanVersion>, capture_open, expire,
  latest -> Option<(PlanVersion, String)>, read_text, clear, clear_record(conn, locs, cid, attachment_folder)}`.
- `files::{FileRef, Opened, Root, Budget, NotFound, conversation_root, parts_of, open_root, walk(&Root, &[impl AsRef<str>], one_name),
  open_file, references, candidates, sniff, magic, decode_text, byte_range, chunks (Stream), preview,
  disposition, is_local(peer, trusted_peer), openable, real_path, launch, HEADERS, INLINE}`; `files::at`
  (crate-private descriptor helpers).
- `workbench_files::{token, parse_token, matches, modified, note_problem, quoted, wire, fitting,
  stat_files, reply_files, record_found, numbered, grouped, files_json, note_json, mark_json,
  position, NOTE_*, MARKS, MAX_LISTED, Names}`.

### `terminal`, `termbridge`, `console`
- `terminal::{close_launch(&Board, id, code).await (no-op when off); Terminals (ext): stop_all, close_sessions(&[sid]), close_dead_sessions(&Board),
  close_launch(id, code); PartnerLocks (ext): get(project); close_ws(&WsSink, code) (at most 1 s, then the socket's bridge is ended); origin_ok; with_gate}`.
- `termbridge::{TmuxViewer::new(Target, Arc<SizeRegistry>, wish) -> Arc; start; run(&dyn Peer); close;
  type_bytes -> bool (false: close 1011); wish_size; stats}`, `WsSink = Arc<WsSocket>` built with
  `ws_sink(split_sink)` (keepalive ping, `WS_MAX_SIZE` 1 MiB on the upgrade), `bridge(rx, &sink, &viewer, &ended, on_key) -> close code`,
  `Target{server, session, window}`, `StartError`, `close_code_for`, `parse_size`, `size_from_query`,
  `is_typing`, `is_motion`, `CLOSE_*`. Lines to tmux are built only from validated integers, the
  `%pane`/`@window` ids tmux reported, and hex (`tmux::input_lines`).
- `console::{ConsoleManager::new(idle_minutes, Arc<Terminals>): open, get, end(sid, code), tick(&Board),
  end_all; stop_program(name); kill_leftovers() (blocking: at every service start); unavailable();
  switch(&Board) -> "on"|"off"|"unavailable" (for ConsoleSwitch)}`.
