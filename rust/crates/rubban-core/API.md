# rubban-core API

## Config side

Python names kept in snake_case. Errors with a `.code` are structs/enums with a `code` field.

### `paths`
- `Locations { config, state, runtime }` + `workspaces() service_config() database() spool() ingest_socket() workspace_state(ws) lead_dir(ws) brief_source(ws) brief_snapshots(ws) plan_versions() attachments()`
- `resolve() -> Locations` (RUBBAN_CONFIG_DIR/STATE_DIR/RUNTIME_DIR, else platformdirs 4.x: XDG_*_HOME if absolute, else `~/Library/Application Support/rubban` (macOS, both) / `~/.config/rubban`, `~/.local/state/rubban`; runtime `/tmp/rubban-<uid>`)
- `LocationError { Unsafe(UnsafeLocationError{code,path}), Io }` with `.code() -> Option<&str>`, `.is_not_found()`; `paths::Result<T>`
- `ensure_private_dir(&Path)`, `write_private_file(&Path, &[u8])`, `prepare(&locs, &[PathBuf])`, `check_locations(&locs, &[PathBuf])`, `source_tree()`
- `dir_at(Root::Path(&p) | Root::Fd(raw), &[parts], create) -> OwnedFd`, `write_at(fd, name, data)`, `read_at(fd, name, limit) -> Option<Vec<u8>>`
- helpers: `home_dir()`, `expand_user(&str)`, `absolute(&Path)`, `resolve_path(&Path)` (Python `Path.resolve()`, non-strict), `is_within`, `DIR_MODE`, `FILE_MODE`

### `hostos`
- `MACOS`, `LINUX`, `interface_addresses() -> Vec<(iface, addr)>`, `open_argv(path) -> Vec<String>`
- `which(name) -> Option<PathBuf>` (shutil.which), `run_capture(argv, stdin, timeout) -> io::Result<Completed{code,stdout,stderr,timed_out}>` (code 124 on timeout), `run_capture_env(.., env, cwd)`
- `shlex_quote`, `shlex_join`

### `messages`
- `msg!("ns:key", name = v, count = n) -> Result<String, MissingMessageError>`; `msg_in!(locale, "ns:key", ..)`
- fns: `msg(key, &[(&str, Arg)])`, `msg_in(locale, key, params)`, `value_in(locale, key) -> Option<String>`, `direction(locale) -> "ltr"|"rtl"`, `meta(locale)`, `active_locales()`, `catalogue_text(locale, ns) -> Option<String>` (raw JSON for `/i18n/...`), `catalogue_root() -> Option<PathBuf>` (only when `RUBBAN_I18N_DIR` is set; else the embedded catalogue from build.rs), `SOURCE_LOCALE`, `Arg::{Int,Text}` (From ints/&str/String/&Path)

### `launch::lock` (guards: held until dropped)
- `LockError { WorkspaceLocked, Resetting, BarrierBusy, Location, Io }`
- `hold(locs, ws, release, mark_on_entry) -> Hold` then `hold.finish()` (clears the running record for a stop); `acquire`, `release`, `mark_running`, `running(locs) -> Vec<String>`, `holder`
- `launching(locs, ws, name, wait: Duration) -> Flock` (`LAUNCH_WAIT` = 15 s; zero = one attempt), `launch_in_progress`, `config(locs, ws) -> Flock`, `service(locs) -> Flock`
- `reset_barrier(locs, BarrierMode::{Shared,Exclusive}, wait) -> Flock`, `RESET_MARKER`

### `launch::tmux` (all return `Result<_, TmuxError{code,detail}>`)
- server per thread: `on_server(Server::{Main,Partner,Console}) -> ServerGuard`, `partner_server()`, `console_server()`, `current_server()`, `on_partner_server()`, `Server::parse/as_str`
- `list_sessions() find(name) owned_sessions(ws)` -> `Session{name, workspace, member}`; `windows(session)` -> `Window{name,index,pane_pid,dead,exit_status}`
- `create_session(name, ws, member, cwd, window, argv, &BTreeMap env)` (+ `create_session_args` for tests), `add_window`, `add_window_argv`, `kill_window`, `kill_session`, `kill_owned(ws) -> Vec<String>`, `capture(session, window, history)`, `read_format(target, fmt)`, `paste(session, text, window)`, `press_enter/escape/up(session, window)`, `claude_dead(session, window)`
- viewers: `viewer_name()`, `control_argv(session, window, viewer)`, `view_argv(session, window)`, `input_lines(pane, bytes)`, `kill_viewer`, `kill_orphan_viewers`
- consoles: `create_console(name, cwd, argv, env)`, `console_sessions`, `console_pane(name) -> Option<(pid, epoch)>`, `kill_console`
- `fresh(argv, env)`, `session_name(ws, member)`, consts `TAG_WS TAG_MEMBER CLAUDE_WINDOW CONSOLE_WINDOW CONSOLE_TAG VIEWER_PREFIX BRIDGE_ENV NOT_INHERITED INPUT_CHUNK`; `console_conf()` writes the embedded `console.tmux.conf` to `<state>/console.tmux.conf`

### `launch::resumable`
- `check(&Conversation, Option<&[u32]>) -> Resumable{value, reason}`, `claude_home()`, `encoded(&Path)`, `transcript_path(folder, sid, home)`, `copy_folder(member, slug)`, `WORKTREES`

### `versioncheck`
- `minimum(tool)`, `CAPABILITIES`, `capability(name)`, `parse_version`, `meets`, `evaluate(tool, Option<&str>) -> ToolCheck{tool,status,found,required}`, `check_tool`, `supports(cap, Option<&[u32]>)`, `version_args(tool)`, `Status`, `SignIn` (`as_str()` gives the Python values), `parse_auth_status`, `check_sign_in`

### `autostart` (service.runner is passed in: `trait ServiceRunner { running_pid, stop, wait_running, start_detached }`)
- `server_registration(locs)`, `app_registration()`, `Registration{file,content,command}`, `is_ours`, `enable_server(locs, &runner)`, `disable_server()`, `enable_app()`, `disable_app()`, `start/stop/restart(locs, &runner)`, `status(locs, &runner) -> Value`, `runs_this`, `loaded`, `running_under_job`, `note_supervised_start`, `clear_supervised_starts`, `supervised_failure`, `job_environment`, `server_file`, `app_file`
- `set_service_command(Vec<String>)` (default `[current_exe, "serve"]`), `service_command()`; `AutostartError{Job, StillRunning, NotOurs, ..}`; `plist_dumps`/`plist_loads`, `shlex_split`

### `config::models`
- models (all `Serialize` = `model_dump(mode="json", by_alias=True)`): `Workspace`, `Member`, `StartCommand`, `Lead`, `OverlapConfirmation`, `History`, `Tools`, `TicketsCfg`, `BoardCfg`, `Preset`, `Service`, `Listen{host: Hosts::{One,Many}, port}`, `SessionCfg`, `AuthCfg`, `TerminalCfg`, `ConsoleCfg`, `ComposerCfg`, `ServiceBoardCfg`, `AccessCfg`, `ServiceTicketsCfg` (`Service.tickets`: the projects' default for `lead_may_add_agents`; a project's own is `Option<bool>`, None = as the server says)
- validation from JSON data: `validate_workspace(&Value, Option<&Locations>)`, `validate_service(&Value)`, `Member::validate(&Value, &[])`; errors are `ConfigError{code, detail, loc: Option<Loc>}` with pydantic's codes (`string_pattern_mismatch`, `extra_forbidden`, `missing`, …) and `loc_str(&loc)`
- files: `load_workspace(path, locs)`, `load_service(path)`, `dump_workspace(&ws)`, `save_workspace(locs, &ws) -> Result<PathBuf, SaveError>`, `list_workspaces(locs, include_archived)`, `every_protected_root(locs, skip_unreadable)`, `toml_to_json`, `dumps_toml`
- `Workspace::{ticket_prefix, member, remote_control_for, protected_roots, new}`, `Member::new`, `Tools::{on, enabled}`, `with_ids`, `new_member_id`, `derive_prefix`, `prefix_clashes`, `lead_folder_is_rubbans`, `check_lead_folder`, `normpath`, `lead_may_add(server, project, conversation) -> (bool, source)` (the most specific setting that is set wins; source `"conversation"`/`"project"`/`"server"`)
- addresses: `private_address`, `parse_ip`, `canonical_ip -> Option<IpAddr>`, `canonical_network -> Option<Network{addr,prefix}>` (`contains`, `version`), `https_origin`
- consts: `SLUG`, `slug_re()`, `member_id_re()`, `RESERVED_MEMBER_NAMES`, `RESERVED_PROJECT_NAMES`, `TOOL_NAMES`, `LEAD_PARTICIPANT`, `COPY_WINDOW_PREFIX`, `PRIVATE`, `ACCESS_ANY`, `ACCESS_PROXY_ONLY`

### `config::service_file` (toml_edit, comments kept)
- `update(path, |doc| -> anyhow::Result<()>, Option<&dyn Fn(&Service) -> anyhow::Result<()>>) -> anyhow::Result<Service>` (a refusal downcasts to `ConfigError`)
- `table(doc, name)`, `set_listen(doc, &Hosts, port)`, `set_access(doc, vec![(key, toml_edit::Value)])`, `set_tickets(doc, bool)`, `strings(&[String])`, `edit_list`, `removal_matches(raw, ranges)`, `remove_matching`, `reset_network`, `unwrap(doc)`

### `config::spaces`
- `Space{name,title,projects}`, `SpacesError{code, params}`; `load`, `revision`, `add`, `update(locs, name, title, position)`, `remove`, `set_projects`, `move_project` (Python `move`), `space_of`, `space_json`, `view`, `ordered`, `valid_name`

### `config::brief`
- `BriefError{code, params}` inside `brief::Error{Brief, Store, Location, Lock, Io}`
- `read_brief` (Python `read`), `save_instructions(locs, conn, ws, text, base_revision, user_id)`, `add_doc`, `remove_doc`, `for_launch -> Option<Given>`, `deliver(locs, ws, launch_id, &given) -> Delivered`, `sweep_launch_copies`, `snapshot_dir`, `valid_name`, `canonical_json`

### `discovery`
- `candidates`: `SkipSet::{new, default_for(Option<&Locations>), hit}`, `scan(folder, ScanOptions{max_depth,max_dirs,time_limit,clock,skip})`, `discover(root, depth)`, `browse(folder, skip, limit)`, `signals_for`, `is_skipped`, `seen_state`, `seen_before`, `candidate_view`, `scan_view`, `slugify`, `unique_names`, `abspath`; types `Candidate`, `Entry`, `Scan`, `Browse`, `BrowseEntry`
- `inheritance`: `scan(member, home, claude_dir) -> Vec<Source>`, `Source::excludable()`, `Kind`, `Effect`, `view`, `why_fixed`, `excludes_for`
- `observe`: `observe(path, state, kept, decided, claude_dir) -> Observation`, `all_decided`, `decisions(&[Value])`, `view`, `Inherited`
- `overlaps`: `Folders::{new, load(locs, include_archived, replacing), check(project, participants), already_in}`, `Participant`, `Overlap::view`, `relation`, `participants_of`, `confirmation_entries`, `unconfirmed`, `views`, `key`

## Store side

Python names kept. Every store function takes `&rusqlite::Connection` from `store::db::connect`
and returns `store::db::Result<T>` (`Result<T, StoreError>`). `Option<&str>` stands for a Python
keyword argument defaulting to None (`at: None` = now); many-argument writers take a struct
(`NewLaunch`, `NewObservation`, `CreateConversation`, `NewMessage`, `NewRoomMessage`,
`NewAttachment`, `NewFileNote`, `ConversationQuery`, `SearchQuery`; `Default` = Python defaults).
Records derive `Serialize` with Python field names. Timestamps are the ISO strings Python
writes, except `Launch.started_at/ended_at`, `Obs.at`, `last_opened` (`DateTime<FixedOffset>`).

### `store::db`
- `connect(&Path)` (0600 file, 0700 dir, WAL, foreign keys, secure_delete, `.init-lock` flock,
  migrates), `migrate`, `SCHEMA_VERSION = 26`, `NO_SESSION`, `new_id` (UUIDv7), `now`,
  `realpath` (Python non-strict), `clean_detail(&Map)`, `keep_scalars(&Map, allowed)`, `DETAIL_KEYS`.
- `StoreError`: `Sqlite`, `Io`, `UnsafeLocation{code,path}`, `Value(code)` (ValueError),
  `Integrity`, `Conversation{code,conversation_id}`, `FolderHeld{folder,holder,holders}`,
  `AlreadyInTicket{holder}`, `Prompt`, `Attachment`, `Note`, `AgentName{code,name}`,
  `BadCursor`; `.code()`, `.is_conversation_error()`. `From<paths::LocationError>`.
- `py::{dumps, dumps_unicode, dumps_compact, dumps_strs, fromisoformat, isoformat, minus,
  splitlines}`: byte-identical Python `json.dumps` / `datetime.isoformat` output.

### `state` (service/state.py)
`Lane` (`as_str`), `Obs`, `Card` (`age_seconds`), `derive(obs, launched_at, ended_at,
last_opened_at, now)`, `moves_past`, `LIVENESS, REQUESTS, RESUMED, TURN_ACTIVITY, TURN_END,
BOARD_ALLOWED, BOARD_DENIED, BOARD_INTERRUPTED, NO_SIGNAL_GRACE, STALE_WORKING, STALE_TOOL`.

### `store::repo` (submodules re-exported at `repo::`)
- tx: `transaction(conn, || -> Result<T>)` (BEGIN IMMEDIATE, savepoint when nested).
- launches: `Launch` (`name, side, remote_control, model, remote_control_name`), `SIDE_KINDS`,
  `record_launch`, `set_permission_mode`, `active_launches`, `live_launch_ids`, `get_launch`,
  `find_session_launch`, `end_launch`, `stop_source`, `last_stop`, `mark_exited`, `exited`,
  `bind_claude_session`.
- observations/dialogs: `add_observation`, `observations`, `pending_request`, `answered`,
  `latest_prompt`, `request_prompt`, `dialog_fingerprint`, `remember_command`, `remember_dialog`,
  `dialog_command`, `forget_all_dialogs`, `forget_ended_dialogs`, `forget_dialogs`,
  `last_liveness`, `liveness`, `last_opened`, `mark_opened`.
- threads (001): `ROOM`, `ROOM_KEEP_MAX/DAYS`, `RoomMessage`, `add_room_message`, `prune_room`,
  `room_messages`, `room_version`, `clear_room`, `thread_conversation`, `conversation_version`,
  `latest_conversation`, `conversation_ids`, `STATE_EVENTS`, `last_lifecycle`.
- conversations: `Conversation`, `ConversationPage`, `MessagePage`, `LifecycleEvent`,
  `create_conversation`, `get_conversation`, `conversation_by_session`, `bind_conversation`,
  `link_launch`, `first_launch_session`, `session_conversation`, `current_session`,
  `bind_launch_session`, `open_launch_session`, `reopen_launch_session`,
  `add_past_launch_session`, `launch_sessions`, `current_session_since`, `close_launch_sessions`,
  `conversation_launches`, `conversation_sessions`, `is_live`, `mark_running`, `mark_stopped`,
  `archive_conversation`, `unarchive_conversation`, `set_resume_failed`, `rename_conversation`,
  `title_from_text`, `title_from_first_message`, `TITLE_MAX`, `TITLE_FROM_MESSAGE_MAX`,
  `LIST_PAGE`, `LIFECYCLE_DETAIL_KEYS`.
- record: `add_conversation_message`, `prune_conversation`, `clear_conversation`,
  `conversation_message`, `conversation_messages`, `recent_replies`, `list_conversations`;
  `PlanVersion`, `add_plan_version`, `plan_versions`, `touch_plan_version`,
  `delete_plan_version`, `clear_plan_versions`.
- claims: `claim_folder(folder, cid, launch, at, limit)`, `canonical_folder`, `normalise_claims`,
  `folder_holders`, `folder_holder`, `launch_claims`, `release_claim`, `release_ended_claims`,
  `move_claim`.
- pins/reviews/lifecycle/brief: `pin_conversation`, `unpin_conversation`,
  `pinned_conversations`, `Review`, `mark_reviewed`, `is_reviewed`, `reviews`, `clear_reviews`,
  `plan_member_conversations`, `add_lifecycle_event(conn, cid, kind, source, user_id, detail,
  at)`, `lifecycle_events`, `BriefRevision`, `add_brief_revision`, `latest_brief_revision`,
  `briefed_conversations`, `current_brief_revision`, `conversation_timeline -> Vec<Value>`.
- prompts: `SavedPrompt`, `PROMPT_LIMIT`, `list_prompts`, `get_prompt`, `add_prompt`,
  `update_prompt`, `delete_prompt`.
- attachments: `Attachment`, `MAX_ATTACHMENT_BYTES`, `UNSENT_PER_USER`, `UNSENT_TOTAL_BYTES`,
  `unsent_usage`, `add_attachment`, `get_attachment`, `reserve_attachments`,
  `release_attachments`, `mark_sent`, `message_exists`, `attachments_for_messages`,
  `orphaned_attachments`, `release_stale_reservations`, `delete_attachment_rows`,
  `delete_conversation_attachments`.
- locks: `SessionLock`, `launch_ticket`, `launch_conversation_of`, `open_lock`, `session_locks`,
  `clear_session_locks`, `lock_conversation`, `unlock_conversation`.
- usage: `USAGE_COLUMNS`, `UsageSample`, `PlanUsage`, `UsageDailyRow`, `record_usage(conn,
  launch, session, &Map, at, branch_first, local: Option<FixedOffset>)`, `usage_for_session`,
  `plan_usage`, `clear_usage`, `prune_usage`, `prune_unbound_usage`, `usage_workspaces`,
  `usage_daily_rows`, `latest_conversation_samples`, `stop_counts`, `active_conversations`.
- settings/files: `SettingsChange`, `LIFECYCLE_SETTINGS`, `SETTING_SOURCES`,
  `add_settings_change`, `settings_changes`, `FileVersion`, `record_file_version`,
  `conversation_has_message`, `file_versions`, `get_file_version`, `FileNote`, `NoteFields`,
  `add_file_note`, `get_file_note`, `file_notes`, `update_file_note`, `delete_file_note`,
  `reserve_file_notes`, `release_file_notes`, `mark_file_notes_sent`,
  `release_sending_file_notes`, `FileMark`, `set_mark`, `file_marks`, `clear_workbench`,
  `copy_folders`, `MAX_VERSIONS`, `MAX_UNSENT`.
- console: `ConsoleLine`, `record_console_line`, `finish_console_line`, `console_lines`,
  `prune_console_lines`.
- tickets: `Ticket`, `RosterEntry`, `AgentRequest`, `TicketEvent`, `TICKET_EVENT_DETAIL_KEYS`,
  `REQUEST_EXPIRY`, `create_ticket`, `get_ticket`, `require_ticket`, `ticket_by_number`,
  `prefix_owner`, `reserve_prefix`, `unused_bootstrap`, `list_tickets`, `ticket_cursor`,
  `touch_ticket`, `add_ticket_event(conn, tid, kind, source, agent, user_id, detail, at)`,
  `ticket_events`, `roster`, `in_roster`, `add_to_roster`, `remove_from_roster`,
  `ticket_conversations`, `latest_thread`, `thread_by_ref`, `thread_refs`, `running_threads`,
  `set_ticket_title`, `record_title_reply`, `set_ticket_state`, `set_lead_may_add`.
- outcomes: `OUTCOMES`, `USER_OUTCOMES`, `OUTCOME_SOURCES`, `OUTCOME_NOTE_MAX`, `check_outcome`,
  `set_outcome`, `suggest_close`, `dismiss_suggestion`, `ticket_outcome`, `replacing`,
  `clear_ticket_notes`, `auto_close_candidates`, `drop_empty_tickets`, `EMPTY_GRACE_SECONDS`.
- agent requests: `create_agent_request`, `get_agent_request`, `decide_agent_request`,
  `pending_agent_requests`, `expire_agent_requests`.
- agents/projects (012): `ScanFolder`, `add_scan_folder`, `remove_scan_folder`, `scan_folders`,
  `inside_scan_folder`, `name_held`, `resolve_agent_name`, `rename_agent`, `RemovedAgent`,
  `mark_removed_agent`, `removed_agents`, `RemovedProject`, `mark_removed_project`,
  `removed_project`, `removed_projects`, `removed_project_holding`, `FolderObservation`,
  `put_folder_observation`, `folder_observation`, `alias_thread_ref`.
- purge: `Purged` (`counts`), `purge_removed(conn, workspace, agent, project)`,
  `removed_agent_last_activity`, `project_last_activity`.

### `store::search`
`fts_query`, `SearchHit`, `SearchPage`, `SearchQuery`, `search(conn, text, workspaces, &q)`, `PAGE`.

### `store::tickets` (pure)
`LEAD_AGENT`, `LEAD_THREAD`, `TITLE_MAX`, `TITLE_REPLIES`, `RefQuery`, `format_ref`, `thread_id`,
`address`, `parse_ref`, `next_thread_ref`, `without_title_line`, `title_marker`.

### `store::reset`
`RESET_FILE`, `DRAIN_TIMEOUT`, `KEPT`, `ResetError{Blocked{sessions,unknown}, Busy, ..}`,
`purge(conn, locs, workspace, agent, project)`, `purge_files`, `status`, `in_progress`,
`live_sessions`, `stop_names`, `delete_rows`, `delete_files`, `Done`,
`ResetHooks{on_phase, stop, alive, drain_timeout}`, `run(conn, locs, by, hooks)`,
`finish_interrupted`. `hooks.stop` must do Python's `stop_everything`: `stop_project` for each of
`stop_names` under `lock::hold(release=true)`, then `console.kill_leftovers`.
