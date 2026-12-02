# rubban-launch API

Port of `src/rubban/launch/{argv,settings,project,lead,partner,conversation,agents_probe}.py`.
Python names kept (private `_x` helpers are private here too). Blocking (sqlite + tmux): the
service calls these inside `spawn_blocking`. Every function takes `&rusqlite::Connection`.

## Errors (`conversation`)
- `LaunchRefusedError { code: String, params: serde_json::Map }` (Python `.code`, `.params`);
  `new(code)`, `with(code, [(k, v), ..])`.
- `LaunchError { Refused, Store(StoreError), Tmux(TmuxError), Lock(LockError), Location, Brief }`;
  `.refused() -> Option<&LaunchRefusedError>`, `.code()`, `.is_workspace_locked()` (Python's
  `lock.WorkspaceLockedError` escaping). `conversation::Result<T>`.
- `repo.ConversationError` raised by Python (e.g. `request_not_pending`, `bad_outcome`,
  outcome checks) arrives as `LaunchError::Store(StoreError::Conversation{..})`.

## `argv`
- `LEAD_NAME`, `REMOTE_CONTROL_FLAG`, `REMOTE_CONTROL_NAME_MAX`, `WORKTREES`, `copy_folder(member, slug)`
- `Remote { Off, On, Title(String) }` = Python `bool | str` (`is_on()` = truthiness; `From<bool>`)
- `remote_control_name_problem(name) -> Option<&str>` (`rc_name_empty|rc_name_too_long|rc_name_invalid`)
- `claude_executable() -> Result<String, ClaudeMissingError>`
- `build(&Build) -> Result<Vec<String>, BuildError>`; `Build::new(name, settings_file)` then set
  `model, session: SessionArgs{session_id, resume, fork}, plan, brief_file, brief_docs, worktree,
  remote_control`; `build_with(exe, &Build)` for tests.

## `settings`
- `EVENTS`, `hook_command(ws, member, socket, spool, token, launch)`, `build(hook, excludes,
  plans_directory, remote_control, status_line: Option<J>) -> J` (ordered JSON; `J::dumps_indent2()`
  = Python `json.dumps(indent=2)`, `J::dumps()` = `json.dumps`), `plans_directory(launch)`,
  `PLANS_FOLDER`, `new_token()`, `token_hash(token)`
- `write(locs, ws, member, excludes, token, launch, plans_directory, remote_control,
  status_line: Option<&OwnerStatusLine>) -> paths::Result<PathBuf>`
- status line: `Outcome`, `OwnerStatusLine{outcome, command, padding, refresh_interval, layer}`,
  `owner_status_line(folder, config_dir, managed_path, local)`, `status_command(socket, token,
  launch, owner)`, `status_line_entry`, `statusline_state(Option<&OwnerStatusLine>) -> &str`,
  `status_line_record(settings_file)`, `shown_status_line(state, settings_path) -> ShownStatusLine{outcome, layer}`,
  `OUTCOMES`, `LAYERS`, `SHOWN_OUTCOMES`, `MANAGED_SETTINGS`
- **Hook program** (the only deliberate difference from Python's file): Python writes
  `<python> -m rubban.hookfwd --ws … --member … --socket … --spool … [--token=…] [--launch=…]`;
  Rust writes `<dir of current_exe>/rub-hook` + the same arguments (`hook_program()`; falls back
  to `rub-hook` on PATH). The status line runs `<dir of current_exe>/rub-status --socket … --token=…
  --launch=… [--owner-command=…]` (`status_program()`), as agreed with rubban-cli.
  Override with
  `set_hook_program(words)` / `set_status_program(words)`; `beside_executable(name)`.

## `conversation`
- consts `LEAD`, `LAUNCH_ENV`, `TOKEN_ENV`; `Started{conversation_id, launch_id, outcome}`
- `claude_version()`, `set_claude_version_reader(Option<fn() -> Option<Vec<u32>>>)` (tests). Each
  entry point reads `claude --version` once per operation (thread-local).
- options: `StartOpts{member, mode="normal", origin="cli", user_id, related_to, preset, plan_of,
  plan_members, under_lock, worktree, remote_control: Option<Remote>, ticket, added_how="choice",
  bootstrap, alongside}` (`Default`); `Opts{origin, user_id, allow_unknown, remote_control,
  alongside, mode}` for `resume/branch/restart/related`.
- `start(locs, conn, ws, &StartOpts)`, `resume(.., cid, &Opts)`, `restart(.., cid, &Opts)`,
  `branch(.., cid, &Opts)`, `related(.., cid, &Opts)` → `Result<Started>`
- `stop(conn, ws, cid, origin, user_id, locs: Option<&Locations>) -> Result<bool>`;
  `stop_now(conn, ws, cid, origin, user_id)` (Python `_stop`, lock already held)
- tickets: `join(locs, conn, ws, ticket, member, origin, user_id, alongside, added_how)`,
  `decide_request(locs, conn, ws, request_id, approve, choice, origin, user_id) -> AgentRequest`,
  `close_ticket(locs, conn, ws, ticket, origin, user_id, outcome, note, replaced_by, suggested) -> Vec<String>`,
  `reopen_ticket(locs, conn, ws, ticket, resume_threads, origin, user_id) -> Vec<ThreadOutcome>`,
  `archive_ticket(conn, ws, ticket, origin, user_id)`, `resolve_ticket(conn, ws, text) -> String`,
  `outcome_view(conn, &Ticket, prefix) -> Value`, `auto_close(conn, ws, at) -> Vec<String>`,
  `busy_check`, `switch_away(locs, conn, ws, member, keep_ticket, origin, user_id)`, `event_source`
- plans: `start_lead_plan(locs, conn, ws, &[members], origin, user_id) -> (Started, Vec<MemberOutcome>)`,
  `implement(locs, conn, ws, cid, &[(member, Option<holder>)], origin, user_id) -> Vec<MemberOutcome>`,
  `holding(conn, ws, member) -> Option<Conversation>`; `MemberOutcome{member, outcome, conversation, code, params}`
- guard/helpers: `launch_guard(locs, project, name) -> LaunchGuard` (drop releases),
  `require_active(ws, member)`, `fresh_workspace(locs, ws, member) -> Workspace`,
  `effective_folder_limit(locs, folder, current) -> i64`, `resume_preflight(locs, conn, ws, cid,
  origin, allow_unknown, running_ok) -> Conversation`, `live_launch(conn, cid) -> Option<Launch>`,
  `running_in_window(conn, ws, member) -> Option<String>`, `add_side_windows(conn, ws, &Member, session)`,
  `copy_folder`, `copy_window(slug)`, `lead_dir`
- low level (rarely needed): `launch_locked(locs, conn, ws, LaunchArgs)`, `ConversationSource`, `BriefFor`

## `lead`
- `LEAD`, `lead_dir`, `STALE_FILES`, `roster_hash(ws)`, `roster(ws, plan_members, Option<&Delivered>)`,
  `clear_folder`, `start(locs, conn, ws, origin, resume, bootstrap) -> LeadStart{outcome, detail}`,
  `LEAD_OUTCOMES`, `TicketPrompt{r#ref, address, starting, lead, roster, rub}`, `ticket_text`,
  `rub_command()` (rub beside current_exe, else PATH, else current_exe), `write_prompt(locs, ws,
  launch_id, ticket, brief_text, lead_text)`, `stop(conn, ws, locs, origin) -> bool`

## `project`
- `MemberStart{outcome, detail}`, `start_member(locs, conn, ws, &Member, origin, resume)`,
  `refusal_outcome(code)`, `FAILED`, `MEMBER_OUTCOMES`
- `ProjectStartOpts{origin, no_lead, only, resume_last, all_members}` (`Default`),
  `start_project(locs, conn, ws, &opts) -> ProjectStart{members: Vec<(name, outcome)>, lead, detail}`
- `resume_outcome`, `last_resumable(conn, ws, member, version) -> Option<String>`
- `ProjectStop{killed, copies}`, `stop_sessions(conn, project, name, origin, locs, &mut ProjectStop)`,
  `stop_project(conn, project, origin, locs) -> ProjectStop`

## `partner`
- `KIND`, `WINDOW`, `SUFFIX`, `PartnerError{Code(String), Other(LaunchError)}` (`.code()`),
  `Opened{card, reused}`, `session_name`, `shell()`, `live_launch(conn, ws, member)`,
  `open_shell(locs, conn, ws, &Member) -> Result<Opened, PartnerError>`, `kill(&Launch)`,
  `windows(&Launch)`, `gone(&Launch, &[Window])`, `unwanted(Option<&Workspace>, &Launch)`

## `agents_probe`
- `others_working(folder, version, &HashSet<String>) -> Option<bool>`, `TIMEOUT`
