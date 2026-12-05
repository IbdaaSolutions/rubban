// Thin client for the Rubban service (contracts/service-api.md). Same origin, cookie session,
// CSRF header on every state change. Errors carry stable codes that the UI translates.

export type Lane = "working" | "waiting_on_me" | "ready_to_review" | "idle" | "offline" | "unknown";

export const LANES: readonly Lane[] = [
  "waiting_on_me",
  "ready_to_review",
  "working",
  "idle",
  "unknown",
  "offline",
];

export interface CardData {
  id: string;
  name: string;
  kind: "member_session" | "lead_session";
  // 012 FR-036 (assumed field): on a lead's card, whether the roster Rubban gives a lead now
  // differs from the one this session started with (the service compares launch_record.roster_hash);
  // null or absent: not known.
  roster_changed?: boolean | null;
  lane: Lane;
  reason: string | null;
  error: boolean;
  origin: string | null;
  source: string | null;
  observed_at: string | null;
  age_seconds: number | null;
  // The session's own claude.ai link while its latest hook says Remote Control is on, else null.
  remote_control: { url: string; kind: "session" } | null;
  terminal_available: boolean;
  terminal_state: "ready" | "off";
  composer_available: boolean;
  composer_block_reason: string | null;
  // Why Interrupt (one Escape, stopping the current turn) is unavailable, or null when it is not.
  interrupt_block_reason: string | null;
  // What the session's latest hook said (002 research F-rc): Claude Code tells every hook whether
  // the session has an active Remote Control connection. "unknown" before any hook since the
  // service started, never guessed. The name is the title it was given, when known.
  remote_control_state: "on" | "off" | "unknown";
  remote_control_name: string | null;
  // Which hook said it ("hook:<event>") and when (Constitution V); null before any hook.
  remote_control_source: string | null;
  remote_control_observed_at: string | null;
  // "on" or "off" while a change the board asked for has no later hook yet, else null.
  remote_control_requested: "on" | "off" | null;
  remote_control_requested_at: string | null; // when the board asked (ISO), while requested
  // Why Remote Control cannot be turned on in this running session now (its documented
  // /remote-control command, typed like a message), or null when it can (D-27).
  remote_control_on_block_reason: string | null;
  // Why it cannot be turned off now (its status panel's "Disconnect this session"), or null.
  remote_control_off_block_reason: string | null;
  // Who the turn the session is on answers (never what was asked): while working or waiting.
  turn_from: TurnFrom | null;
  message_policy: "accept" | "hold" | "refuse" | "unknown";
  tool: string | null; // what a waiting session asks permission for, when known
  permission: { request: string; tool: string | null; command: string | null; digest: string | null } | null;
  can_answer: boolean; // the owner allows answering permission requests from the board
  // 005: the --model= the session was launched with (its source: launch settings), else null.
  model?: string | null;
  turn_started_at?: string | null; // when the open turn began (its prompt), else null
  session?: string; // its tmux session name
  path?: string | null; // the folder the session was started in
  // 006: who locked the session's conversation and when; while set, every route that would touch
  // the session answers 409 locked (stop, restart, resume and the terminal are not affected).
  session_lock: SessionLock | null;
  // Why Retry / Compact / Restart / attaching an image is unavailable now, or null when it is not.
  retry_block_reason: string | null;
  compact_block_reason: string | null;
  restart_block_reason: string | null;
  attach_block_reason: string | null;
  // 008: the newest status-line sample of the card's current Claude session (research U1, U8a),
  // or null with why (usage_missing). Absent from a service without 008, which reads as unknown.
  usage?: CardUsage | null;
  usage_missing?: UsageMissing | null;
  // When a Rate-limited session's full plan window resets (ISO), only from a full window still in
  // the future (research U6); else null.
  rate_limit_resets_at?: string | null;
  effort?: string | null;
  // Whether the project shows cost: a null usage.cost_usd then reads "—, not reported" rather than
  // the cost fact being hidden. Absent (a service without it) reads as not shown.
  cost_shown?: boolean;
  // 004 US3 (research P5.5): the open turn's last observed tool, how many tools it started and
  // when it was asked (ISO); null when no turn is open. Absent from a service without 004.
  progress?: CardProgress | null;
  // 007: the project's workbench tools that are on (research W1); absent or empty: none.
  tools?: string[];
  // 010 FR-021 (T060 MEASURED): the mode the session's own hooks last reported, with its source
  // and age; every field null before any hook reports one and while the card is offline. Shown
  // only: nothing on the board acts on it (Constitution IV). Absent from an older service.
  permission_mode?: CardPermissionMode | null;
}

/** What the open turn has done so far (004 US3): tool names only, never input or output. */
export interface CardProgress {
  tool: string | null;
  count: number;
  since: string;
}

/** Why a card has no usage sample (008 research U6). */
export type UsageMissing = "too_old" | "started_before" | "owner_off" | "owner_unsupported" | "managed" | "not_reported";

/** A session's newest usage sample (008 data-model "Card fields"): Claude Code's own figures from
 * its status-line input. A null field was not reported. cost_usd is null unless the project shows
 * cost. Context is the current window, lines are cumulative for the session. */
export interface CardUsage {
  at: string;
  age_seconds: number | null;
  stale: boolean;
  source: "statusline";
  model: string | null;
  effort: string | null;
  context_pct: number | null;
  context_tokens: number | null;
  context_size: number | null;
  lines_added: number | null;
  lines_removed: number | null;
  cost_usd: number | null;
}

/** One plan window (5-hour or weekly): used % (an integer) and its reset time (ISO, or null). */
export interface PlanWindow {
  pct: number;
  resets_at: string | null;
  /** Where the reading came from: Claude Code's status line, the one source there is (said in
   *  usage.plan.source beside the windows). Absent from a service older than 008's final form. */
  source?: "statusline";
}

/** The account-wide plan windows from the newest sample (008 US4), with when it was received. */
export interface PlanUsage {
  five: PlanWindow | null;
  week: PlanWindow | null;
  at: string;
  age_seconds: number | null;
}

export type UsageRange = "7d" | "30d" | "all";

export interface UsageQuery {
  range: UsageRange;
  space?: string;
  project?: string;
  member?: string;
  model?: string;
  q?: string;
}

/** GET /api/v1/usage (008 contracts/service-api.md). Days are sample-attributed (research U5);
 * cost fields are null where the project does not show cost; turns are Stop observations Rubban
 * saw. There are no token totals (research U1). */
export interface UsageReport {
  range: UsageRange;
  from: string | null;
  to: string | null;
  cost_shown: boolean;
  source: string;
  turns_source: string;
  // Lines are added plus removed. Lines and active time are null where Claude Code never reported
  // them (never 0, Constitution V), like cost; the cost fields are null when no project in scope
  // shows cost. A change is null when the earlier week is zero.
  headline: {
    cost: number | null;
    last7: number | null;
    prev7: number | null;
    change_pct: number | null;
    lines: number | null;
    lines_last7: number | null;
    lines_prev7: number | null;
    lines_change_pct: number | null;
    cache_ratio: number | null;
  };
  days: { day: string; cost: number | null; lines_added: number | null; lines_removed: number | null; active_ms: number | null }[];
  models: { model: string; cost: number | null; active_ms: number | null; conversations: number }[];
  projects: { project: string; cost: number | null; lines_added: number | null; conversations: number }[];
  members: { project: string; member: string | null; cost: number | null; lines_added: number | null; conversations: number }[];
  conversations: {
    id: string;
    title: string;
    project: string;
    member: string | null;
    model: string | null;
    cost: number | null;
    lines_added: number | null;
    lines_removed: number | null;
    context_tokens: number | null;
    turns: number | null;
    last_day: string | null;
  }[];
  without_usage: number;
}

/** A conversation's session lock (006): a display name and an ISO time. */
export interface SessionLock {
  by: string;
  by_removed?: boolean;
  at: string;
}

/** An uploaded image (006): shown by name and size, fetched through attachmentUrl(id). */
export interface Attachment {
  id: string;
  name: string;
  size: number;
  media_type: string;
}

/** A saved prompt (006). The scope is fixed at creation; created_by is a display name, null when
 * the service cannot name its author, and created_by_removed says the author was removed. */
export interface Prompt {
  id: string;
  scope: "project" | "member" | "lead";
  member: string | null;
  label: string;
  text: string;
  created_by: string | null;
  created_by_removed?: boolean;
  created_at: string;
  updated_at: string | null;
}

/** Who ended a session, when Rubban ended it itself (005 FR-010): a rub command or the board. */
export interface StopRecord {
  source: "cli" | "board";
  at: string;
}

export interface TurnFrom {
  kind: "board" | "session" | "lead" | "member" | "other";
  name: string | null; // the member's name, for "member"
}

export interface RoomMessage {
  id: string;
  author: "user" | "lead" | "agent";
  user: string | null;
  user_removed: boolean;
  mine: boolean;
  mentions: string[];
  text: string;
  truncated: boolean;
  missed: boolean;
  origin: string | null; // for a reply: where its turn came from, e.g. "message:<sender>"
  created_at: string;
  attachments: Attachment[]; // 006: images sent with the message, in order
  kind?: string | null; // 006: "retry" on a Retry message, else null
  // 004 US4: files a reply names inside its own conversation's folder, found when served; absent
  // for your own messages and for replies with none.
  files?: FileRef[];
}

/** A file named in a reply (004 US4, research P3). ``kind`` is a hint; serving decides. */
export type FileKind = "video" | "audio" | "image" | "pdf" | "text" | "other";
export interface FileRef {
  path: string; // as written in the reply
  rel: string; // relative to the conversation's folder: what the files route takes
  size: number;
  kind: FileKind;
}

// A durable conversation (002 data-model, contracts/service-api.md "Conversations"). `running` is
// whether a live launch is bound to it now; `state` is what Rubban recorded.
/** A conversation with the newest thing its session said, cut to a line's worth (Overview). */
export type LatestReply = ConversationItem & { reply: { text: string; at: string } };

export interface ConversationItem {
  id: string;
  project: string;
  // 011 (contracts/api.md): its ticket and thread reference, once the service sends them.
  ticket?: string | null;
  ref?: string | null;
  thread_ref?: string | null;
  // 013: how its ticket ended, while the ticket is closed or archived (null: open).
  ticket_outcome?: TicketOutcomeValue | null;
  ticket_outcome_days?: number | null; // the auto-close period, with inactive
  member: string | null; // null: the lead
  former_member: boolean;
  title: string; // may be "": the board shows its own wording for an untitled conversation
  title_source: string | null;
  state: "running" | "stopped" | "archived";
  start_mode: "normal" | "plan";
  origin: string | null;
  origin_id: string | null;
  worktree: string | null;
  copy_path?: string | null; // where its own copy is (US8): kept after stop or archive
  created_at: string;
  last_activity_at: string;
  pinned: boolean;
  pruned: boolean;
  pruned_at?: string | null; // the last time retention removed rows from it; null: never
  running: boolean; // only once its session was seen (pane alive or SessionStart)
  starting: boolean; // recorded and launched, its session not seen yet
  resume_failed: string | null;
  // Where the state came from and when (Constitution V, FR-081): "board", "cli", "tmux" or
  // "hook:<event>"; both null when no lifecycle event was observed.
  state_source: string | null;
  state_at: string | null;
  // Whether Claude Code can probably bring it back (null while running). "available" is a
  // candidate signal from the files Claude Code keeps, never a promise.
  resumable: { value: "available" | "no" | "unknown"; reason: string | null } | null;
  // The permission mode the session itself last reported (FR-040, research F8): null value when
  // none was seen. Absent from a service that does not report it, which reads the same: unknown.
  permission_mode?: PermissionMode | null;
  // The brief revision this conversation started with, recorded once (FR-052; null: none given),
  // and whether the project's brief has moved on since. Never which instructions are in effect.
  brief_revision_started?: number | null;
  brief_outdated?: boolean;
  brief_revision_current?: number | null;
  session_lock: SessionLock | null; // 006: as on the card
  // 012 FR-036, research R3 (assumed field): where the lead ran for this conversation. A lead in a
  // folder the owner chose writes plans to Claude Code's own folder, so no plan document is shown.
  lead_folder_kind?: "rubban" | "chosen" | null;
}

/** A project's brief (US6, FR-050): kept in Rubban's own config, never in a member. */
export interface Brief {
  revision: number | null; // null: never saved
  instructions: string;
  docs: { name: string; size: number }[];
  updated_at: string | null;
  updated_by: string | null;
}

export interface PermissionMode {
  value: string | null; // Claude Code's own name for it: "plan", "default", "acceptEdits", …
  source: string | null; // "hook:<Event>" (or "hook") that reported it
  at: string | null;
}

/** The same on a card (010 FR-021), with its age on the service clock when the card was sent. */
export interface CardPermissionMode extends PermissionMode {
  age_seconds: number | null;
}

export type StartMode = "normal" | "plan";

/** Who marked a plan reviewed, and when (FR-042). */
export interface PlanReview {
  id?: string;
  target_kind: "reply" | "plan_file";
  target_ref: string; // a reply's id, or "<file name>@<sha256>" of a plan document
  user: string | null;
  at: string;
}

/** The latest plan document of a lead plan conversation (FR-045): a copy Rubban keeps, labelled. */
export interface PlanDocument {
  name: string;
  sha256: string;
  created_at: string;
  text: string;
  truncated: boolean;
  reviewed: { user: string | null; at: string } | null;
}

/** Step 1 of "Start implementation": which conversation holds each chosen member's folder. */
export interface ImplementHolder {
  member: string;
  holding: { conversation: string; start_mode: StartMode } | null;
}

export interface ImplementResult {
  member: string;
  outcome: "started" | "stop_failed" | "start_failed";
  conversation?: string;
  code?: string;
  params?: { conversation?: string; project?: string; title?: string }; // folder_held names the holder
}

// Search (FR-030, FR-031): titles and Rubban's records only. Highlights count code points.
export interface SearchHit {
  kind: "message" | "title";
  conversation: string;
  title: string;
  project: string;
  member: string | null;
  author: "user" | "lead" | "agent" | null;
  created_at: string;
  ref?: string | null; // 011: its conversation's thread reference (HA-3-site), when it has one
  excerpt: { text: string; highlights: [number, number][] };
}

export interface SearchQuery {
  q: string;
  project?: string;
  space?: string;
  member?: string;
  lead?: boolean;
  since?: string;
  until?: string;
  author?: "me" | "agent";
  cursor?: string | null;
}

// A conversation's observed lifecycle (FR-036): kinds, sources and times, never content.
export interface TimelineEvent {
  at: string;
  kind: string;
  source: string;
  detail: Record<string, unknown>;
  // 006: who locked or unlocked the conversation (a display name; null when unknown), and
  // whether that user was removed since.
  user?: string | null;
  user_removed?: boolean;
}

// Saved start settings (FR-019). There is deliberately no permission field.
export interface Preset {
  name: string;
  mode: StartMode;
  model: string | null;
  brief: boolean;
  side_windows: boolean;
}

export interface ProjectDetail extends WorkspaceInfo {
  // worktree_root: where Claude Code puts this member's copies, as the service reports it (US8).
  // remote_control: the member's own choice (null: the project's); _effective: what its next session gets (D-27).
  members: {
    name: string;
    role: string;
    path: string;
    brief: boolean;
    worktrees: boolean;
    worktree_root?: string;
    remote_control?: boolean | null;
    remote_control_effective?: boolean;
  }[];
  history: { max_age_days: number; max_messages: number };
  board: { start_conversations: boolean };
  remote_control?: boolean;
  lead_remote_control_effective?: boolean;
  show_cost?: boolean; // 008: show Claude Code's cost estimate for this project (default off)
  tools?: Tools; // 007: the workbench switches (research W1, W9.12)
  tickets: TicketSettings; // 011: the project's conversation settings
  server_lead_may_add_agents?: boolean; // what a project that follows the server gets
}

/** 011: the project's conversation settings the board may change (the prefix is the CLI's). */
export interface TicketSettings {
  lead_may_add_agents: boolean | null; // null: as the server says
  folder_limit: number; // running threads one folder may hold, 1-8
  prefix?: string | null;
  // 013 FR-020: close conversations left without activity this many days (1-365); null: off.
  auto_close_days?: number | null;
}

// 007 (research W1): the project's workbench tools, each off until the owner turns it on. Notes
// are pinned on files, so the service refuses notes without files (needs_files).
export const TOOL_NAMES = ["files", "notes", "prs", "memory", "partner"] as const;
export type ToolName = (typeof TOOL_NAMES)[number];
export type Tools = Record<ToolName, boolean>;

// 007 US2 (research W4, W9.5): a member's open PRs, read through the owner's own gh on the host.
export type PrChecks = "passing" | "failing" | "pending" | "none" | "unknown";
export type PrReview = "approved" | "changes_requested" | "review_required";
export interface PullRequest {
  number: number;
  title: string;
  url: string | null; // https only, or null
  branch: string | null;
  updated_at: string | null;
  review: PrReview | null;
  checks: { state: PrChecks; failing: string[] };
}
export type PrsError = "gh_missing" | "gh_signed_out" | "no_github_remote" | "gh_timeout" | "gh_failed" | "missing_path";
export type PrsResult = { prs: PullRequest[]; repo: string | null; at: string } | { error: PrsError; at: string };

// 007 US3 (research W5, W9.1, W9.2): a member's instruction and auto-memory files, read-only.
export interface MemoryFile {
  id: string;
  label: string;
  kind: "instructions" | "memory";
  size: number;
  mtime: string;
  stale: boolean;
  /** Listed but not shown (the service will not open it): a link from elsewhere, or a file that
   *  looks like sign-in credentials. Such a file has no open action. */
  refused?: MemoryRefusal | null;
}

export type MemoryRefusal = "linked" | "credentials" | "too_large";

/** One change to a project's settings, as the service recorded it (research W1). */
export interface SettingsChange {
  key: string; // "tools.files", "history.max_age_days", "show_cost", "partner_opened"…
  value: unknown;
  source?: "board" | "cli" | null; // 012 FR-028: where it was made; null: before 012, not known
  user: string | null;
  user_removed: boolean;
  at: string;
}

// 007 US1 (research W2, W9.6 to W9.8): the files a conversation's replies named, each with the
// versions seen. Only the version the file matches now is ``present``: Rubban never copies files.
export interface FileMark {
  mark: "approved" | "changes";
  user: string | null;
  user_removed: boolean;
  mine: boolean;
  at: string;
}
export interface FileVersion {
  id: string;
  n: number;
  of: number;
  v: string; // "<mtime_ns>-<size>": the files route's ``v``
  mtime: string;
  size: number;
  current: boolean;
  present: boolean;
  seen_at: string;
  mark: FileMark | null;
}
export interface WorkbenchFile {
  rel: string;
  name: string;
  kind: FileKind | null; // null while the file is missing
  size: number;
  present: boolean;
  versions: FileVersion[];
}
export type NoteKind = "image" | "video" | "pdf" | "text" | "other";
export interface FileNote {
  id: string;
  version_id: string;
  rel: string;
  kind: NoteKind;
  x_pct: number;
  y_pct: number;
  t_ms: number | null;
  page: number | null;
  text: string;
  state: "unsent" | "sending" | "sent";
  author: string | null;
  author_removed: boolean;
  mine: boolean;
  created_at: string;
  sent_at: string | null;
}
export interface NewNote {
  version_id: string;
  kind: NoteKind;
  x_pct: number;
  y_pct: number;
  t_ms?: number | null;
  page?: number | null;
  text: string;
}

export interface ConversationRecord {
  conversation: ConversationItem;
  record: { messages: RoomMessage[]; before: string | null };
  plan?: PlanDocument | null;
  reviews?: PlanReview[];
}

export interface Me {
  // 011: the signed-in user's id, when the service sends it (the last conversation opened on this
  // device is remembered per user); absent from older services, then the username is used.
  id?: string;
  username: string;
  display_name: string;
  locale: string | null;
  theme: "system" | "light" | "dark";
  // 010: the colour palette (ember, slate, tide, candy, pop or matrix; default ember). Typed loosely: a value saved by
  // a newer board is a string this board may not know, and falls back to the default (theme.ts).
  palette?: string;
  // Comic style (comic.css), independent of the palette; absent from an older service: off.
  comic?: boolean;
  // 014: the cloud halo (halo.css); absent from an older service: on.
  halo?: boolean;
  is_owner: boolean;
  csrf: string;
  // 004 US4 (research P5.2): this browser is on the board's own computer and the owner turned
  // "Open on this computer" on. Absent from a service without 004: not offered.
  local?: boolean;
  // 009: the rub console, for the owner only: on, off (the service's switches), or unavailable
  // (tmux missing on the host). Absent for everyone else: no console entry is shown.
  console?: "on" | "off" | "unavailable";
}

// 009 contracts/console-api.md: this sign-in's rub console.
export interface ConsoleState {
  state: "none" | "running" | "unavailable";
  reason: "tmux_missing" | null;
  project: string | null;
}

export interface LocaleInfo {
  code: string;
  dir: "ltr" | "rtl";
  native_name: string;
}

// One project on Home (002 US3, data-model "Project summary"): observed, never assumed.
export interface ProjectSummary {
  project: string;
  state: "running" | "partly" | "stopped";
  configured: boolean;
  needs_you: number;
  // Counted by the header's rule (waiting, ready to review, failed turn, unknown not starting).
  // error is read when present: a failed turn says so, as on the card.
  needs_you_items: (NeedsYouItem | AgentRequestItem)[];
  // 005: one row per running or Rubban-stopped session (lead first), for Running now and Quiet.
  sessions?: SessionRow[];
  running_sessions: number;
  expected_sessions: number;
  last_activity_at: string | null;
  space?: string | null; // the space it is in (a name); null or absent: in none
}

/** Session facts shared by needs-you items and session rows (005). Never a command (Principle VI). */
export interface SessionFacts {
  name: string;
  kind: CardData["kind"];
  reason: string | null;
  error?: boolean;
  source?: string | null;
  observed_at?: string | null;
  age_seconds?: number | null;
  turn_from?: TurnFrom | null;
  terminal_state?: CardData["terminal_state"];
  remote_control_url?: string | null;
  // 006, as on the card, when the summary carries them (otherwise read from the live card).
  session_lock?: SessionLock | null;
  retry_block_reason?: string | null;
  rate_limit_resets_at?: string | null; // 008, as on the card, when the summary carries it
  permission_mode?: CardPermissionMode | null; // 010, as on the card, when the summary carries it
}

/** 011 FR-014: the Lead asks to bring an agent into its conversation; the user decides. */
export interface AgentRequestItem {
  kind: "agent_request";
  request: string;
  ticket: string;
  ref: string;
  title: string;
  agent: string;
  requested_at: string;
  holders: TicketHolder[]; // where the agent runs now (approving may switch or run alongside)
  // Why approving as is would be refused: busy in another conversation, or its folder is full
  // (then only switching can make room); null: nothing holds it.
  code?: "busy_elsewhere" | "folder_held" | null;
}

export interface NeedsYouItem extends SessionFacts {
  ref?: string | null; // 011: the conversation thread it belongs to (FR-018)
  lane: Lane;
  card: string;
  tool?: string | null; // the tool a waiting session asks for: its name only
}

export interface SessionRow extends SessionFacts {
  card: string | null; // null: stopped, no launch runs
  lane: Lane | null;
  stopped: StopRecord | null;
  model?: string | null;
}

/** Versions for the app footer (005 FR-024). */
export interface About {
  rubban: string;
  claude: { version: string | null; minimum: string; meets: boolean | null };
}

/** A group of projects (US7, FR-060): organisation only, nothing is shared between them. */
export interface Space {
  name: string;
  title: string;
  projects: string[];
  missing: string[]; // named in the space but not a project now: kept, shown as such
}

export interface WorkspaceInfo {
  workspace: string | null;
  /** archived_at (012 FR-015): set when the agent is archived; absent from an older service. */
  members?: { name: string; role: string; path: string; stopped?: StopRecord | null; archived_at?: string | null }[];
  lead?: { enabled: boolean; running: boolean; stopped?: StopRecord | null; path?: string };
}

// 011 contracts/api.md: a ticket (on the board, a "conversation" shown with its reference) and
// the agents taking part. The lead is the agent "". Refs and thread ids are labels for people,
// shown untranslated and direction-isolated; the ids stay the keys.
export type RosterState = "running" | "starting" | "stopped" | "not_started" | "busy_elsewhere" | "removed";

export interface RosterAgent {
  agent: string; // "" = the lead
  former_member: boolean;
  address: string; // its session's name for native messaging (FR-025)
  thread_ref: string | null;
  thread_id: string | null; // e.g. "HA-3-site"; null: no thread in this ticket yet
  conversation: string | null;
  card: string | null; // its running session's launch id (CardData.id); null: none runs for it
  state: RosterState;
  added_by: string;
  added_how: string;
  added_at: string;
  removed_at: string | null;
  // Where its state comes from (Constitution V): its thread's newest lifecycle event ("cli",
  // "board", "tmux", "hook:…"), else "roster" with when it joined or left; a card says more.
  state_source?: string | null;
  state_at?: string | null;
  // The conversations it runs in instead, while it has no running thread here (FR-016).
  busy_in?: TicketHolder[];
  // Other running threads in its folder (FR-023); null: it is alone there.
  shared_folder?: SharedFolder | null;
}

export type WriteState = "read_only" | "changing_now" | "may_change" | "unknown";

export interface SharedFolder {
  level: "info" | "caution";
  others: { conversation: string; agent: string | null; ref: string | null; title: string | null; write_state: WriteState; since: string | null }[];
}

export interface TicketItem {
  id: string;
  project: string;
  number: number;
  ref: string;
  title: string; // may be "": the board shows its own wording for an untitled conversation
  title_source: "first_message" | "session" | "user" | "migrated";
  title_settled: boolean;
  state: "open" | "closed" | "archived";
  started_agent: string; // "" = the lead
  roster: RosterAgent[];
  created_at: string;
  last_activity_at: string;
  // 013 (plan "API (board)"): how it ended while closed or archived, the tickets it replaced, and
  // the Lead's current suggestion. Absent from an older service, which reads as none.
  outcome?: TicketOutcome | null;
  replaces?: TicketLink[];
  suggestion?: TicketSuggestion | null;
}

/** 013: the outcomes a user (or the Lead's suggestion) may choose. */
export const CLOSE_OUTCOMES = ["done", "dropped", "replaced"] as const;
export type CloseOutcome = (typeof CLOSE_OUTCOMES)[number];
/** Every recorded outcome: the chosen ones, auto-close's, and none chosen (FR-004). */
export const OUTCOME_VALUES = [...CLOSE_OUTCOMES, "inactive", "not_recorded"] as const;
export type TicketOutcomeValue = (typeof OUTCOME_VALUES)[number];

/** Another ticket named by an outcome: its id, reference and title as written. */
export interface TicketLink {
  id: string;
  ref: string;
  title: string;
}

export interface TicketOutcome {
  value: TicketOutcomeValue;
  note: string | null; // as written (FR-002); null once the conversation's records are cleared
  replaced_by: TicketLink | null; // `replaced` only; null there too once that ticket is removed
  days: number | null; // `inactive` only: the period used
  source: string; // "board", "cli", "rubban" or "migrated"
  suggested: boolean; // the user confirmed the Lead's suggestion
  at: string | null;
}

export interface TicketSuggestion {
  outcome: CloseOutcome;
  note: string | null;
  replaced_by: TicketLink | null;
  at: string;
}

/** What closing (or changing how it ended) sends; `replaced_by` is a ticket id or reference. */
export interface OutcomeBody {
  outcome: CloseOutcome;
  replaced_by?: string | null;
  note?: string | null;
}

export interface TicketThread {
  conversation: string;
  agent: string;
  thread_ref: string;
  thread_id: string;
  state: ConversationItem["state"];
  created_at: string;
}

export interface TicketDetail extends TicketItem {
  lead_may_add: boolean | null;
  lead_may_add_effective: boolean;
  /** Which setting decided it: the most specific one that is set. */
  lead_may_add_source: "conversation" | "project" | "server";
  threads: TicketThread[];
}

/** A typed reference resolved: its ticket, and for a thread reference that exact conversation. */
export interface RefResolution {
  ticket: string;
  ref: string;
  conversation: string | null;
  agent: string | null;
}

/** What holds a busy agent or a full folder (409 busy_elsewhere / folder_held). */
export interface TicketHolder {
  conversation: string;
  ref: string | null;
  title: string | null;
  project: string | null;
}

// --- 012 setup (contracts/api.md, "As built in T018") ------------------------------------------

/** What a folder holds, as `rub init` detects it (codes, worded by the catalogue). */
export type FolderSignal = "git" | "claude_md" | "agents_md" | "claude_dir" | "specify";

/** A folder the owner allowed the board to look inside, with where it was added from. */
export interface ScanFolder {
  path: string;
  added_at?: string;
  source?: string;
}

/** One level of a scan folder: its folders, each present, refused by the system or unreadable. */
export interface Browse {
  path: string;
  state: string;
  entries: { name: string; path: string; state: "present" | "refused" | "unreadable"; signals: FolderSignal[] }[];
}

/** A candidate agent folder of a scan (FR-006): the suggested name, what was found there, the
 *  repository it sits in (folded unless asked for), the agents already using it (FR-018a) and
 *  whether Claude Code has run there before (the trust prompt). */
export interface Candidate {
  path: string;
  name: string;
  signals: FolderSignal[];
  depth: number;
  inside?: string;
  already_in?: { project: string; agent: string }[];
  seen_before: boolean;
}

export interface ScanResult {
  folder: string;
  status: "complete" | "stopped_early";
  bound?: "depth" | "count" | "time";
  entries: { path: string; state: "refused" | "missing" }[];
  candidates: Candidate[];
}

/** An instruction file a session in a folder would load from outside it (FR-013). */
export interface InheritedFile {
  path: string;
  kind: "claude_md" | "claude_local_md" | "agents_md" | "rules" | "import";
  origin: string; // "user" or "parent:<dir>"
  effects: ("hides_member_agents_md" | "fallback_only")[];
  excludable: boolean;
  why?: string; // why it cannot be excluded: "import" or "user_rules"
  via?: string; // the file that imports it
}

export type ReadinessResult = "found" | "too_old" | "missing" | "unknown";

export interface ReadinessCheck {
  id: string; // "listen", "claude", "tmux"
  result: ReadinessResult;
  found?: string;
  needed?: string;
  source: string;
  mode?: "loopback" | "private" | "addresses";
  address?: string | null;
  checked_at?: string;
}

/** An agent's or the lead's folder as the readiness check found it (codes, worded by the board):
 *  `state` from the folder itself, `seen_before` (Claude Code ran there) from Claude Code's
 *  project history, each with its source and when it was checked. Never "trusted" (FR-025). */
export interface ReadinessFolder {
  project: string;
  agent: string; // "" for the lead
  kind?: "agent" | "lead";
  state: string; // "present" | "missing" | "unreadable" | "refused"
  state_source?: string;
  seen_before: string; // "yes" | "no" | "unknown"
  source: string;
  observed_at?: string;
  checked_at?: string;
}

/** What Rubban can verify about the host (research R8), each line with its source and time. */
export interface Readiness {
  checked_at: string;
  groups: { group: string; checks: ReadinessCheck[] }[];
  folders?: ReadinessFolder[];
}

/** 012 US8: how many records "Delete removed records now" deleted, per kind. */
export interface PurgeCounts {
  agents: number;
  projects: number;
  threads: number;
  tickets: number;
  attachments: number;
}

// 015 US3/US4 (contracts/api.md): Server settings, owner only. Addresses, ports and URLs are data.

/** Where the server listens: this computer only, every private address, or chosen addresses. */
// "127.0.0.1", "private", one other private address (written by hand or `rub server listen`), or a list.
export type ListenHost = string | string[];

/** A private address of this computer now, with its interface's name (offered for listening). */
export interface ListenCandidate {
  interface: string;
  address: string;
}

export interface ServerListen {
  now: string[]; // "address:port" the server is bound to
  saved: { host: ListenHost; port: number };
  missing: string[]; // saved addresses the server could not listen on at its last start
  restart_needed: boolean;
  candidates: ListenCandidate[];
}

export type AccessMode = "any" | "proxy_only";

export interface ServerAccess {
  mode: AccessMode;
  public_url: string;
  require_https: boolean;
}

/** The last request's outcome: served, or the access gate's refusal reason (research D7). */
export type PeerOutcome = "served" | "blocked" | "direct_refused" | "not_https" | "wrong_host";

/** One TCP peer the server has seen since it started (data-model "Peer record"; in memory only). */
export interface ServerPeer {
  peer: string;
  requests: number;
  refused: number;
  first_seen: number; // epoch seconds, the service's clock
  last_seen: number;
  forwarded: boolean;
  claimed_host: string | null;
  claimed_proto: string | null;
  claimed_for: string | null;
  trusted: boolean;
  blocked: boolean;
  local: boolean;
  outcome: PeerOutcome | string;
}

export interface ServerView {
  version: string;
  started_at: number; // when this server process started (seconds since the epoch): changes on every restart
  peer_limit: number; // how many recent peers the server keeps
  listen: ServerListen;
  access: ServerAccess;
  trusted_proxies: string[];
  blocked: string[];
  tickets: { lead_may_add_agents: boolean }; // the default for projects that set none
  you: { peer: string; via_proxy: boolean; local: boolean };
  peers: ServerPeer[];
}

export type PeerAction = "trust" | "untrust" | "block" | "unblock";

// 017 app updates (contracts/updates-api.md): settings in updates.toml, the desktop app's last
// check in updates.json, and a request the desktop app picks up on its next poll. From the release
// host: version strings, the notes link and (018) the release's notes, shown only in ReleaseNotes.
export type UpdateWhenFound = "notify" | "download" | "install_next_start";
export type UpdateChannel = "stable" | "prerelease";
export type UpdateApp = "rust-macos" | "python-macos" | "python-deb" | "python-clone";
export interface UpdateSettings {
  /** null: the owner has not been asked yet (checks are off). */
  check: boolean | null;
  asked: boolean;
  when_found: UpdateWhenFound;
  channel: UpdateChannel;
  skipped: string | null;
}
export interface UpdateState {
  checked_at: string | null;
  result: "up_to_date" | "available" | "failed" | "off" | null;
  failure: string | null;
  installed: string | null;
  app: UpdateApp | null;
  can_install: boolean;
  /** 018: ``notes`` is the release's own Markdown (at most 32 KB; ``notes_cut`` when shortened). */
  offered: { version: string; prerelease: boolean; notes_url: string; file_name: string | null; notes?: string | null; notes_cut?: boolean } | null;
  pending: { version: string; verified: boolean; signed_by_team: boolean } | null;
  /** 018: ``step`` while busy, and ``done``/``total`` bytes while downloading. */
  install: {
    state: "failed" | "rolled_back" | "downloading" | "installing";
    reason?: string | null;
    version?: string | null;
    step?: UpdateStep | null;
    done?: number | null;
    total?: number | null;
  } | null;
}
export type UpdateStep = "download" | "verify" | "unpack" | "check" | "swap" | "restart";

export interface UpdatesView {
  managed: boolean;
  settings: UpdateSettings;
  settings_error: "invalid_value" | "invalid_toml" | "unreadable" | null;
  state: UpdateState | null;
  request: "check" | "install" | null;
  can_change: boolean;
}
export type UpdateSettingsChange = Partial<Pick<UpdateSettings, "check" | "when_found" | "channel" | "skipped">>;

/** An overlap of a new project's folder with another participant's (FR-037, FR-038). */
export interface OverlapItem {
  subject: string;
  subject_path: string;
  project: string;
  agent: string;
  path: string;
  kind?: string;
}

export interface NewAgentBody {
  name: string;
  path: string;
  role: string;
  model: string | null;
  start_commands: { name: string; command: string }[];
  inherit: string[];
  detected: FolderSignal[];
}

export interface NewProjectBody {
  name: string;
  root: string;
  prefix: string | null;
  lead: { enabled: boolean; folder?: string | null; inherit?: string[]; overlap_confirmed?: OverlapItem[] };
  members: NewAgentBody[];
  tickets: { folder_limit: number; lead_may_add_agents: boolean | null };
  remote_control: boolean;
}

// --- 012 agents and projects (contracts/api.md, "Agents" and "Projects") -------------------------

export type FolderState = "present" | "missing" | "unreadable" | "refused";

/** What the service last saw of an agent's (or the lead's) folder, with when (FR-018). */
export interface FolderObservation {
  state: FolderState;
  signals_changed: boolean;
  undecided: string[]; // inherited files found since the owner last decided (excluded until kept)
  seen_before: "yes" | "no" | "unknown" | boolean | null;
  observed_at: string | null;
  signals?: FolderSignal[];
}

export interface LiveThread {
  conversation: string;
  ref: string | null;
}

export interface AgentSettings {
  id: string;
  name: string;
  path: string;
  role: string;
  model: string | null;
  start_commands: { name: string; command: string }[];
  inherit: string[];
  detected?: FolderSignal[];
  brief: boolean;
  worktrees: boolean;
  remote_control: boolean | null;
  bypass_permissions?: boolean;
  archived_at: string | null;
  live: LiveThread[];
  observation: FolderObservation | null;
}

export interface LeadSettings {
  enabled: boolean;
  model: string | null;
  folder: string | null; // null: Rubban's own folder
  folder_kind: "rubban" | "chosen";
  inherit: string[];
  remote_control?: boolean | null;
  live?: LiveThread[];
  observation: FolderObservation | null;
}

export interface AgentsView {
  revision: string;
  lead: LeadSettings;
  agents: AgentSettings[];
}

export type AgentChanges = Partial<Pick<AgentSettings, "name" | "role" | "model" | "start_commands" | "inherit" | "brief" | "worktrees" | "remote_control">>;

export interface LeadChanges {
  enabled?: boolean;
  model?: string | null;
  folder?: string | null;
  inherit?: string[];
  overlap_confirmed?: OverlapItem[];
}

export interface RemovedProject {
  name: string;
  prefix: string;
  removed_at: string;
  expires_at: string | null;
}

export type AddChoice = "start" | "switch" | "alongside";
/** A launch's answer to a busy agent (011 FR-020); null: none chosen yet. */
export type BusyLaunchChoice = "switch" | "alongside" | null;
/** The two are exclusive: the service refuses both (400). */
function busyBody(choice: BusyLaunchChoice): Record<string, boolean> {
  return choice ? { [choice]: true } : {};
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly params: Record<string, unknown>;

  constructor(status: number, code: string, params: Record<string, unknown> = {}) {
    super(code);
    this.status = status;
    this.code = code;
    this.params = params;
  }
}

let csrf: string | null = null;

/** Live messages held for the next frame (live.tsx) are drawn before any answer is handled, so
 *  the board sees them in the order they arrived: a reply that came before an action's answer is
 *  never drawn with or after it (a thread's notice gives way to newer messages only). */
export const liveOrder = { flush: (): void => undefined };

export function setCsrf(token: string | null): void {
  csrf = token;
}

async function call<T>(method: string, path: string, body?: unknown, retried = false): Promise<T> {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["content-type"] = "application/json";
  if (method !== "GET" && csrf) headers["x-rubban-csrf"] = csrf;
  let response: Response;
  try {
    response = await fetch(path, {
      method,
      headers,
      credentials: "same-origin",
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "network");
  }
  const data = (await response.json().catch(() => ({}))) as {
    error?: { code: string; params?: Record<string, unknown> };
    notice?: string;
  } & Record<string, unknown>;
  liveOrder.flush();
  if (!response.ok) {
    // A notice (e.g. worktrees_write_inside_member) is a question to confirm, carried as a code.
    const code = data.error?.code ?? data.notice ?? "unknown_error";
    // A page left open across a sign-in refresh holds an old CSRF token: fetch the current one
    // once and retry. Nothing was done by the refused request, so retrying is safe.
    if (code === "csrf" && !retried) {
      const me = await fetch("/api/v1/me", { credentials: "same-origin" }).catch(() => null);
      if (me?.ok) {
        csrf = ((await me.json()) as { csrf: string }).csrf;
        return call<T>(method, path, body, true);
      }
    }
    // A notice's own fields (e.g. the copy's path) travel as its params.
    const rest = Object.fromEntries(Object.entries(data).filter(([k]) => k !== "error" && k !== "notice"));
    throw new ApiError(response.status, code, data.error?.params ?? (data.notice ? rest : {}));
  }
  return data as T;
}

/** A reference document's raw bytes (PUT, never multipart): same session, CSRF and error codes
 * as every other call. */
async function putFile<T>(path: string, file: File): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      method: "PUT",
      headers: { "content-type": "application/octet-stream", ...(csrf ? { "x-rubban-csrf": csrf } : {}) },
      credentials: "same-origin",
      body: file,
    });
  } catch {
    throw new ApiError(0, "network");
  }
  const data = (await response.json().catch(() => ({}))) as { error?: { code: string; params?: Record<string, unknown> } };
  liveOrder.flush();
  if (!response.ok) throw new ApiError(response.status, data.error?.code ?? "unknown_error", data.error?.params ?? {});
  return data as T;
}

/** An image's raw bytes (006), with upload progress, so XMLHttpRequest rather than fetch. Same
 * session, CSRF, error codes and one CSRF retry as call(). */
function postImage(path: string, file: File, onProgress?: (fraction: number) => void, signal?: AbortSignal, retried = false): Promise<Attachment> {
  return new Promise<Attachment>((resolve, reject) => {
    if (signal?.aborted) {
      reject(new ApiError(0, "aborted"));
      return;
    }
    const xhr = new XMLHttpRequest();
    xhr.open("POST", path);
    xhr.withCredentials = true;
    xhr.setRequestHeader("content-type", file.type);
    if (csrf) xhr.setRequestHeader("x-rubban-csrf", csrf);
    const onAbort = () => xhr.abort();
    signal?.addEventListener("abort", onAbort, { once: true });
    const done = () => signal?.removeEventListener("abort", onAbort);
    if (onProgress) {
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable && e.total > 0) onProgress(e.loaded / e.total);
      };
    }
    xhr.onerror = () => {
      done();
      reject(new ApiError(0, "network"));
    };
    xhr.onabort = () => {
      done();
      reject(new ApiError(0, "aborted"));
    };
    xhr.onload = () => {
      liveOrder.flush();
      done();
      let data: { error?: { code: string; params?: Record<string, unknown> } } & Record<string, unknown> = {};
      try {
        data = JSON.parse(xhr.responseText || "{}") as typeof data;
      } catch {
        data = {};
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        onProgress?.(1);
        resolve(data as unknown as Attachment);
        return;
      }
      const code = data.error?.code ?? "unknown_error";
      if (code === "csrf" && !retried) {
        // As call(): an old token after a sign-in refresh; nothing was stored, so retrying is safe.
        fetch("/api/v1/me", { credentials: "same-origin" })
          .then(async (me) => {
            if (!me.ok) throw new Error("me");
            csrf = ((await me.json()) as { csrf: string }).csrf;
            resolve(await postImage(path, file, onProgress, signal, true));
          })
          .catch((err: unknown) =>
            reject(err instanceof ApiError ? err : new ApiError(xhr.status, code, data.error?.params ?? {})),
          );
        return;
      }
      reject(new ApiError(xhr.status, code, data.error?.params ?? {}));
    };
    xhr.send(file);
  });
}

/** Uploads one image to a card's or a conversation's session (006): an unsent upload until a
 * compose names its id. Progress is a fraction from 0 to 1. */
export function uploadAttachment(
  target: { card: string } | { conversation: string },
  file: File,
  onProgress?: (fraction: number) => void,
  signal?: AbortSignal,
): Promise<Attachment> {
  const base = "card" in target ? `/api/v1/cards/${encodeURIComponent(target.card)}` : `/api/v1/conversations/${encodeURIComponent(target.conversation)}`;
  return postImage(`${base}/attachments?name=${encodeURIComponent(file.name)}`, file, onProgress, signal);
}

/** Removes an unsent upload of one's own (006). */
export function removeAttachment(id: string): Promise<unknown> {
  return call<unknown>("DELETE", `/api/v1/attachments/${encodeURIComponent(id)}`);
}

/** Where an attachment's image is served (006), for an img src. */
export function attachmentUrl(id: string): string {
  return `/api/v1/attachments/${encodeURIComponent(id)}`;
}

/** Where a file named in a reply is served (004 US4): inline where the service allows it, or
 *  as a download. */
export function fileUrl(conversation: string, rel: string, download = false, version: string | null = null): string {
  const q = new URLSearchParams({ conversation, path: rel });
  if (version) q.set("v", version); // 007 W9.8: that version only, else 409 stale_version
  if (download) q.set("download", "1");
  return `/api/v1/files?${q.toString()}`;
}

/** Whether a named file is still there (one byte asked for, so nothing large is read): "gone"
 *  on 404, never a copy kept from before; any other refusal is thrown with its code. */
export async function fileStatus(conversation: string, rel: string, version: string | null = null): Promise<"ok" | "gone"> {
  let response: Response;
  try {
    response = await fetch(fileUrl(conversation, rel, false, version), {
      credentials: "same-origin",
      cache: "no-store",
      headers: { range: "bytes=0-0" },
    });
  } catch {
    throw new ApiError(0, "network");
  }
  // 416: an empty file, which is there.
  if (response.ok || response.status === 416) {
    await response.body?.cancel().catch(() => undefined);
    return "ok";
  }
  if (response.status === 404) return "gone";
  const data = (await response.json().catch(() => ({}))) as { error?: { code: string } };
  throw new ApiError(response.status, data.error?.code ?? "unknown_error");
}

/** The attachments field of a compose body (006): ids of this user's unsent uploads to the same
 * conversation, 0-5. Always passed by the caller (none: []); left out of the body when empty. */
function withAttachments(attachments: readonly string[]): { attachments?: readonly string[] } {
  return attachments.length > 0 ? { attachments } : {};
}

/** A launch's one-off Remote Control choice (D-27): left out, off, on, or on with a title. */
function launchRemoteControl(choice: boolean | string | null): Record<string, unknown> {
  if (choice === null) return {};
  if (typeof choice === "string") return { remote_control: true, remote_control_name: choice };
  return { remote_control: choice };
}

/** Why a Remote Control title cannot be used (the service checks the same), or null. */
export const RC_NAME_MAX = 80;
export function rcNameProblem(name: string): string | null {
  const clean = name.trim();
  if (!clean) return "rc_name_empty";
  if ([...clean].length > RC_NAME_MAX) return "rc_name_too_long";
  // As Python's str.isprintable: no control, format or unassigned characters, and no separator
  // but the plain space.
  if (/[\p{C}\p{Zl}\p{Zp}]|(?! )\p{Zs}/u.test(clean)) return "rc_name_invalid";
  if (clean.startsWith("-")) return "rc_name_invalid"; // as the service: never read as an option
  return null;
}

export const api = {
  login: (username: string, password: string) =>
    call<{ csrf: string }>("POST", "/api/v1/auth/login", { username, password }),
  logout: () => call<{ ok: boolean }>("POST", "/api/v1/auth/logout"),
  me: () => call<Me>("GET", "/api/v1/me"),
  // 004 US4: a text file's read-only preview (at most 1 MB), and Open on this computer.
  filePreview: (conversation: string, rel: string, version: string | null = null) =>
    call<{ text: string; truncated: boolean }>(
      "GET",
      `/api/v1/files?${new URLSearchParams({ conversation, path: rel, preview: "1", ...(version ? { v: version } : {}) }).toString()}`,
    ),
  // 007 US1: the Files tool (versions), notes and marks; each 404s while its tool is off.
  workbenchFiles: (conversation: string) =>
    call<{ files: WorkbenchFile[]; more: boolean; at?: string }>("GET", `/api/v1/conversations/${encodeURIComponent(conversation)}/files`),
  notes: (conversation: string, rel: string, version: string) =>
    call<{ notes: FileNote[] }>(
      "GET",
      `/api/v1/conversations/${encodeURIComponent(conversation)}/notes?${new URLSearchParams({ rel, version }).toString()}`,
    ),
  addNote: (conversation: string, note: NewNote) =>
    call<{ note: FileNote }>("POST", `/api/v1/conversations/${encodeURIComponent(conversation)}/notes`, note),
  editNote: (id: string, change: { text?: string; x_pct?: number; y_pct?: number; t_ms?: number | null; page?: number | null }) =>
    call<{ note: FileNote }>("PATCH", `/api/v1/notes/${encodeURIComponent(id)}`, change),
  deleteNote: (id: string) => call<unknown>("DELETE", `/api/v1/notes/${encodeURIComponent(id)}`),
  sendNotes: (conversation: string, version_id: string) =>
    call<{ outcome: "delivered"; sent: number }>("POST", `/api/v1/conversations/${encodeURIComponent(conversation)}/notes/send`, { version_id }),
  markVersion: (conversation: string, version_id: string, mark: FileMark["mark"] | null) =>
    call<{ mark: FileMark | null }>("PUT", `/api/v1/conversations/${encodeURIComponent(conversation)}/marks`, { version_id, mark }),
  // 007 US2 to US4: a member's PRs & CI, Memory and partner shell; each 404s while its tool is off.
  memberPrs: (project: string, member: string) =>
    call<PrsResult>("GET", `/api/v1/projects/${encodeURIComponent(project)}/members/${encodeURIComponent(member)}/prs`),
  memberMemory: (project: string, member: string) =>
    call<{ files: MemoryFile[]; memory_ambiguous: boolean; at?: string }>(
      "GET",
      `/api/v1/projects/${encodeURIComponent(project)}/members/${encodeURIComponent(member)}/memory`,
    ),
  memberMemoryFile: (project: string, member: string, id: string) =>
    call<{ text: string; truncated: boolean; size: number }>(
      "GET",
      `/api/v1/projects/${encodeURIComponent(project)}/members/${encodeURIComponent(member)}/memory/${encodeURIComponent(id)}`,
    ),
  openPartner: (project: string, member: string) =>
    call<{ card: string; reused: boolean }>(
      "POST",
      `/api/v1/projects/${encodeURIComponent(project)}/members/${encodeURIComponent(member)}/partner`,
    ),
  // A plain shell of the owner's own, another each time, in a member's folder or (null) the lead's;
  // 404 while the partner tool is off. Reached like a partner shell (cardTerminal).
  openShell: (project: string, member: string | null) =>
    call<{ card: string }>("POST", `/api/v1/projects/${encodeURIComponent(project)}/shells`, { member }),
  closeShell: (project: string, card: string) =>
    call<{ ok: boolean }>("DELETE", `/api/v1/projects/${encodeURIComponent(project)}/shells/${encodeURIComponent(card)}`),
  settingsHistory: (project: string) =>
    call<{ changes: SettingsChange[] }>("GET", `/api/v1/projects/${encodeURIComponent(project)}/settings/history`),
  // ``v``: the version shown (007), so a file changed since is refused (409 stale_version).
  fileOpen: (conversation: string, rel: string, v: string | null = null) =>
    call<{ outcome: "opened" }>("POST", "/api/v1/files/open", v === null ? { conversation, path: rel } : { conversation, path: rel, v }),
  updateMe: (patch: { locale?: string; theme?: string; palette?: string; comic?: boolean; halo?: boolean }) => call<{ ok: boolean }>("PATCH", "/api/v1/me", patch),
  locales: () => call<{ locales: LocaleInfo[]; source: string }>("GET", "/api/v1/locales"),
  workspace: () => call<WorkspaceInfo>("GET", "/api/v1/workspace"),
  cards: (project?: string) =>
    call<{ cards: CardData[] }>("GET", project ? `/api/v1/cards?project=${encodeURIComponent(project)}` : "/api/v1/cards"),
  thread: (project: string, thread: string) =>
    call<{ messages: RoomMessage[] }>(
      "GET",
      `/api/v1/threads/${encodeURIComponent(thread)}?project=${encodeURIComponent(project)}`,
    ),
  room: (project: string) => call<{ messages: RoomMessage[] }>("GET", `/api/v1/room?project=${encodeURIComponent(project)}`),
  about: () => call<About>("GET", "/api/v1/about"),
  opened: (id: string) => call<{ ok: boolean }>("POST", `/api/v1/cards/${encodeURIComponent(id)}/opened`),
  answerPermission: (id: string, request: string, digest: string, decision: "allow" | "deny") =>
    call<{ outcome: string }>("POST", `/api/v1/cards/${encodeURIComponent(id)}/permission`, { request, digest, decision }),
  interrupt: (id: string) =>
    call<{ outcome: string }>("POST", `/api/v1/cards/${encodeURIComponent(id)}/interrupt`),
  // 009: the rub console of this sign-in: its state, open (reuses a running one), end.
  console: () => call<ConsoleState>("GET", "/api/v1/console"),
  openConsole: (project: string | null) => call<ConsoleState>("POST", "/api/v1/console", { project }),
  endConsole: () => call<{ ok: boolean }>("DELETE", "/api/v1/console"),
  // "requested", or "confirm_in_session": Claude Code asks once, and that is answered in the session.
  // name titles the session on claude.ai and in the Claude app.
  remoteControlOn: (id: string, name: string) =>
    call<{ outcome: "requested" | "confirm_in_session" }>("POST", `/api/v1/cards/${encodeURIComponent(id)}/remote-control`, { name }),
  // "requested_off": "Disconnect this session" was chosen; the session's next hook says it is off.
  remoteControlOff: (id: string) =>
    call<{ outcome: "requested_off" }>("POST", `/api/v1/cards/${encodeURIComponent(id)}/remote-control/off`),
  // attachments (006): ids of this user's unsent uploads to the same conversation, 0-5.
  compose: (id: string, text: string, attachments: readonly string[]) =>
    call<{ outcome: string }>("POST", `/api/v1/cards/${encodeURIComponent(id)}/compose`, { text, ...withAttachments(attachments) }),
  // 006: Retry, Compact, Restart and the session lock, for a card (its conversation) and for a
  // conversation. Restart's confirmUnknown is the same choice as conversationAction's.
  retry: (id: string) => call<{ outcome: "delivered" }>("POST", `/api/v1/cards/${encodeURIComponent(id)}/retry`),
  compact: (id: string) => call<{ outcome: "sent" }>("POST", `/api/v1/cards/${encodeURIComponent(id)}/compact`),
  restart: (id: string, confirmUnknown = false) =>
    call<{ outcome: "restarted"; card: string }>(
      "POST",
      `/api/v1/cards/${encodeURIComponent(id)}/restart`,
      confirmUnknown ? { confirm_unknown: true } : {},
    ),
  lock: (id: string) => call<{ session_lock: SessionLock | null }>("POST", `/api/v1/cards/${encodeURIComponent(id)}/lock`),
  unlock: (id: string) => call<{ session_lock: SessionLock | null }>("POST", `/api/v1/cards/${encodeURIComponent(id)}/unlock`),
  conversationCompose: (id: string, text: string, attachments: readonly string[]) =>
    call<{ outcome: string }>("POST", `/api/v1/conversations/${encodeURIComponent(id)}/compose`, {
      text,
      ...withAttachments(attachments),
    }),
  conversationRetry: (id: string) =>
    call<{ outcome: "delivered" }>("POST", `/api/v1/conversations/${encodeURIComponent(id)}/retry`),
  conversationCompact: (id: string) =>
    call<{ outcome: "sent" }>("POST", `/api/v1/conversations/${encodeURIComponent(id)}/compact`),
  conversationRestart: (id: string, confirmUnknown = false) =>
    call<{ outcome: "restarted"; card: string }>(
      "POST",
      `/api/v1/conversations/${encodeURIComponent(id)}/restart`,
      confirmUnknown ? { confirm_unknown: true } : {},
    ),
  conversationLock: (id: string) =>
    call<{ session_lock: SessionLock | null }>("POST", `/api/v1/conversations/${encodeURIComponent(id)}/lock`),
  conversationUnlock: (id: string) =>
    call<{ session_lock: SessionLock | null }>("POST", `/api/v1/conversations/${encodeURIComponent(id)}/unlock`),
  // Project-bound: always say which project, never rely on the service's default.
  // 011: with the open conversation, mentioned members not running there start first; a busy
  // one is refused (409 busy_elsewhere, holders in params) and nothing is pasted.
  roomSend: (project: string, mentions: string[], text: string, attachments: readonly string[], ticket: string | null = null) =>
    call<{ outcome: string }>("POST", `/api/v1/room?project=${encodeURIComponent(project)}`, {
      mentions,
      text,
      ...withAttachments(attachments),
      ...(ticket ? { ticket } : {}),
    }),
  // Saved prompts (006): the project's, a member's and the lead's, in one list.
  prompts: {
    list: (project: string) =>
      call<{ prompts: Prompt[] }>("GET", `/api/v1/projects/${encodeURIComponent(project)}/prompts`),
    create: (project: string, body: { scope: Prompt["scope"]; member?: string; label: string; text: string }) =>
      call<Prompt>("POST", `/api/v1/projects/${encodeURIComponent(project)}/prompts`, body),
    update: (project: string, id: string, patch: { label?: string; text?: string }) =>
      call<Prompt>("PATCH", `/api/v1/projects/${encodeURIComponent(project)}/prompts/${encodeURIComponent(id)}`, patch),
    remove: (project: string, id: string) =>
      call<unknown>("DELETE", `/api/v1/projects/${encodeURIComponent(project)}/prompts/${encodeURIComponent(id)}`),
  },
  roomClear: (project: string) => call<{ ok: boolean }>("DELETE", `/api/v1/room?project=${encodeURIComponent(project)}`),
  threadClear: (project: string, thread: string) =>
    call<{ ok: boolean }>(
      "DELETE",
      `/api/v1/threads/${encodeURIComponent(thread)}?project=${encodeURIComponent(project)}`,
    ),
  projects: () => call<{ projects: ProjectSummary[] }>("GET", "/api/v1/projects"),
  // Start answers per member (and the lead) with an outcome key; a refusal inside is not an error
  // status, so the board must read it. detail (when sent) names a holder for folder_held.
  projectAction: (project: string, action: "start" | "stop") =>
    call<{
      summary: ProjectSummary;
      members?: Record<string, string>;
      lead?: string | null;
      detail?: Record<string, { conversation?: string; project?: string }>;
      // Stop only: conversations in separate copies it ended. Their copies stay (FR-072).
      copies?: { conversation: string; member: string; worktree: string; copy_path: string }[];
    }>("POST", `/api/v1/projects/${encodeURIComponent(project)}/${action}`),
  replies: (projects: readonly string[]) =>
    call<{ items: LatestReply[] }>("GET", `/api/v1/replies?${projects.map((p) => `project=${encodeURIComponent(p)}`).join("&")}`),
  conversations: (
    project: string,
    q: { member?: string; lead?: boolean; cursor?: string | null; archived?: boolean; outcome?: TicketOutcomeValue | null },
  ) => {
    const params = new URLSearchParams();
    if (q.lead) params.set("lead", "1");
    else if (q.member) params.set("member", q.member);
    if (q.archived) params.set("archived", "1");
    if (q.outcome) params.set("outcome", q.outcome); // 013 FR-031: archived ones included
    if (q.cursor) params.set("cursor", q.cursor);
    return call<{ items: ConversationItem[]; next_cursor: string | null }>(
      "GET",
      `/api/v1/projects/${encodeURIComponent(project)}/conversations?${params.toString()}`,
    );
  },
  conversation: (id: string, before?: string | null) =>
    call<ConversationRecord>(
      "GET",
      `/api/v1/conversations/${encodeURIComponent(id)}${before ? `?before=${encodeURIComponent(before)}` : ""}`,
    ),
  // With a preset the mode is the preset's (FR-019): only one of the two is sent.
  // `with` (FR-041): members who each start their own plan conversation, for a lead plan only.
  startConversation: (
    project: string,
    who: { member: string } | { lead: true },
    start: { mode: StartMode; with?: string[] } | { preset: string },
    // In its own copy (US8), for an opted-in member only. A copy not made yet is first refused
    // with the notice worktree_created_inside_member (params.path); confirm starts it anyway.
    copy: { worktree: string; confirm: boolean } | null = null,
    // This launch only (D-27); null follows the member's or the project's setting; a name turns
    // it on with that title.
    remoteControl: boolean | string | null = null,
    // 011 FR-020: the user's choice for an agent busy in another conversation: run beside its
    // thread there, or switch (the service stops that thread, its record kept, then starts this).
    busyChoice: BusyLaunchChoice = null,
  ) =>
    call<{ conversation: ConversationItem; warning: string | null; members?: ImplementResult[] }>(
      "POST",
      `/api/v1/projects/${encodeURIComponent(project)}/conversations`,
      {
        ...who,
        ...start,
        ...(copy ? { worktree: copy.worktree, ...(copy.confirm ? { confirm: true } : {}) } : {}),
        ...launchRemoteControl(remoteControl),
        ...busyBody(busyChoice),
      },
    ),
  renameConversation: (id: string, title: string) =>
    call<{ conversation: ConversationItem }>("PATCH", `/api/v1/conversations/${encodeURIComponent(id)}`, { title }),
  archiveConversation: (id: string, archived: boolean) =>
    call<{ conversation: ConversationItem }>("PATCH", `/api/v1/conversations/${encodeURIComponent(id)}`, { archived }),
  pinConversation: (id: string, pinned: boolean) =>
    call<{ conversation: ConversationItem }>(pinned ? "PUT" : "DELETE", `/api/v1/conversations/${encodeURIComponent(id)}/pin`),
  clearRecord: (id: string) =>
    call<{ removed: number; conversation: ConversationItem }>("DELETE", `/api/v1/conversations/${encodeURIComponent(id)}/record`),
  // FR-042: marks one exact reply or plan document version; 409 stale_target when it changed.
  review: (id: string, target: { target_kind: PlanReview["target_kind"]; target_ref: string }) =>
    call<{ review?: PlanReview }>("POST", `/api/v1/conversations/${encodeURIComponent(id)}/reviews`, target),
  // FR-044, R19: without confirm it only lists who holds each folder; with confirm it stops those
  // and starts normal conversations, answering with the plan text as a draft that is never sent.
  implementCheck: (id: string, members: string[]) =>
    call<{ members: ImplementHolder[] }>("POST", `/api/v1/conversations/${encodeURIComponent(id)}/implement`, { members }),
  // holders: what step 1 showed holding each member's folder, so nothing the user did not see is
  // stopped (409 holder_changed when it changed since).
  implement: (id: string, members: string[], holders: Record<string, string | null>) =>
    call<{ results: ImplementResult[]; draft: string }>(
      "POST",
      `/api/v1/conversations/${encodeURIComponent(id)}/implement`,
      { members, confirm: true, holders },
    ),
  timeline: (id: string) => call<{ events: TimelineEvent[] }>("GET", `/api/v1/conversations/${encodeURIComponent(id)}/timeline`),
  search: (query: SearchQuery) => {
    const params = new URLSearchParams({ q: query.q });
    for (const k of ["project", "space", "member", "since", "until", "author", "cursor"] as const) {
      const v = query[k];
      if (v) params.set(k, v);
    }
    if (query.lead) params.set("lead", "1");
    return call<{ hits: SearchHit[]; next_cursor: string | null; scope: string }>("GET", `/api/v1/search?${params.toString()}`);
  },
  project: (project: string) => call<ProjectDetail>("GET", `/api/v1/projects/${encodeURIComponent(project)}`),
  presets: (project: string) =>
    call<{ presets: Preset[] }>("GET", `/api/v1/projects/${encodeURIComponent(project)}/presets`),
  savePreset: (project: string, preset: Preset, existing: string | null) =>
    existing === null
      ? call<{ presets: Preset[] }>("POST", `/api/v1/projects/${encodeURIComponent(project)}/presets`, preset)
      : call<{ presets: Preset[] }>(
          "PUT",
          `/api/v1/projects/${encodeURIComponent(project)}/presets/${encodeURIComponent(existing)}`,
          preset,
        ),
  deletePreset: (project: string, name: string) =>
    call<{ presets: Preset[] }>("DELETE", `/api/v1/projects/${encodeURIComponent(project)}/presets/${encodeURIComponent(name)}`),
  projectSettings: (
    project: string,
    change: {
      history?: { max_age_days: number; max_messages: number };
      start_conversations?: boolean;
      remote_control?: boolean;
      show_cost?: boolean;
      tools?: Partial<Tools>;
      tickets?: Partial<Pick<TicketSettings, "lead_may_add_agents" | "folder_limit" | "auto_close_days">>;
    },
  ) =>
    call<{
      history: ProjectDetail["history"];
      board: ProjectDetail["board"];
      remote_control: boolean;
      show_cost?: boolean;
      tools?: Tools;
      tickets?: TicketSettings;
    }>(
      "PATCH",
      `/api/v1/projects/${encodeURIComponent(project)}/settings`,
      change,
    ),
  brief: (project: string) => call<Brief>("GET", `/api/v1/projects/${encodeURIComponent(project)}/brief`),
  // base_revision: the revision the editor showed; 409 stale_revision when someone saved since.
  saveBrief: (project: string, instructions: string, base_revision: number | null) =>
    call<Brief>("PUT", `/api/v1/projects/${encodeURIComponent(project)}/brief`, { instructions, base_revision }),
  // Named by the file's own name; a document of that name is replaced.
  addBriefDoc: (project: string, file: File) =>
    putFile<Brief>(`/api/v1/projects/${encodeURIComponent(project)}/brief/docs/${encodeURIComponent(file.name)}`, file),
  removeBriefDoc: (project: string, name: string) =>
    call<Brief>("DELETE", `/api/v1/projects/${encodeURIComponent(project)}/brief/docs/${encodeURIComponent(name)}`),
  memberSettings: (
    project: string,
    member: string,
    change: { brief?: boolean; worktrees?: boolean; confirm?: boolean; remote_control?: boolean | null },
  ) =>
    call<{ name: string; brief: boolean; worktrees: boolean; remote_control: boolean | null; remote_control_effective: boolean }>(
      "PATCH",
      `/api/v1/projects/${encodeURIComponent(project)}/members/${encodeURIComponent(member)}`,
      change,
    ),
  // confirmUnknown: the user chose to try although Rubban cannot tell whether Claude Code still
  // has the conversation (FR-013); without it the service refuses an unknown one.
  // remoteControl: this launch only (D-27); null leaves it to the settings; a name turns it on.
  conversationAction: (
    id: string,
    action: "resume" | "branch" | "related" | "stop",
    confirmUnknown = false,
    remoteControl: boolean | string | null = null,
    busyChoice: BusyLaunchChoice = null, // 011 FR-020, as for startConversation
  ) => {
    const body = {
      ...(confirmUnknown ? { confirm_unknown: true } : {}),
      ...launchRemoteControl(remoteControl),
      ...busyBody(busyChoice),
    };
    return call<{ conversation: ConversationItem }>(
      "POST",
      `/api/v1/conversations/${encodeURIComponent(id)}/${action}`,
      Object.keys(body).length ? body : undefined,
    );
  },
  spaces: () => call<{ spaces: Space[]; unassigned: string[] }>("GET", "/api/v1/spaces"),
  createSpace: (name: string, title: string) => call<{ space: Space }>("POST", "/api/v1/spaces", { name, title }),
  updateSpace: (name: string, change: { title?: string; position?: number }) =>
    call<unknown>("PATCH", `/api/v1/spaces/${encodeURIComponent(name)}`, change),
  // Its projects become unassigned, never deleted (FR-060).
  deleteSpace: (name: string) => call<unknown>("DELETE", `/api/v1/spaces/${encodeURIComponent(name)}`),
  // The space's whole list, in order; a project listed here leaves any other space.
  setSpaceProjects: (name: string, projects: string[]) =>
    call<unknown>("PUT", `/api/v1/spaces/${encodeURIComponent(name)}/projects`, { projects }),
  // 008: the account-wide plan windows (null when no sample is newer than 6 h), and the usage page.
  planUsage: () => call<PlanUsage | null>("GET", "/api/v1/usage/plan"),
  usage: (query: UsageQuery) => {
    const params = new URLSearchParams({ range: query.range });
    for (const k of ["space", "project", "member", "model", "q"] as const) {
      const v = query[k];
      if (v) params.set(k, v);
    }
    return call<UsageReport>("GET", `/api/v1/usage?${params.toString()}`);
  },
  users: () =>
    call<{ users: { id: string; username: string; display_name: string; is_owner: boolean }[] }>(
      "GET",
      "/api/v1/users",
    ),
  addUser: (username: string, password: string) => call<{ id: string }>("POST", "/api/v1/users", { username, password }),
  removeUser: (id: string) => call<{ ok: boolean }>("DELETE", `/api/v1/users/${encodeURIComponent(id)}`),
  revokeUser: (id: string) => call<{ ok: boolean }>("POST", `/api/v1/users/${encodeURIComponent(id)}/revoke`),
  // 012 (contracts/api.md, as built in T018): the setup link's account form, the only write
  // without sign-in; the answer signs the new owner in (its CSRF token, as sign-in's).
  setupOwner: (secret: string, username: string, password: string) =>
    call<{ user: { id: string; username: string; is_owner: boolean }; csrf: string }>("POST", "/api/v1/setup/owner", {
      secret,
      username,
      password,
    }),
  // The owner's setup routes: scan folders, browsing inside them, scans, inherited files,
  // readiness and a new project. Every path is the host's own, shown as data.
  scanFolders: () => call<ScanFolder[]>("GET", "/api/v1/scan-folders"),
  addScanFolder: (path: string) => call<ScanFolder>("POST", "/api/v1/scan-folders", { path }),
  removeScanFolder: (path: string) => call<unknown>("DELETE", `/api/v1/scan-folders?path=${encodeURIComponent(path)}`),
  browse: (path: string) => call<Browse>("GET", `/api/v1/folders/browse?path=${encodeURIComponent(path)}`),
  scan: (folder: string, showFolded = false) => call<ScanResult>("POST", "/api/v1/scan", { folder, show_folded: showFolded }),
  inherited: (folder: string) => call<InheritedFile[]>("GET", `/api/v1/inherited?folder=${encodeURIComponent(folder)}`),
  readiness: (project: string | null = null) =>
    call<Readiness>("GET", project === null ? "/api/v1/readiness" : `/api/v1/readiness?project=${encodeURIComponent(project)}`),
  // 012 US8, the danger zone (owner): the password and the typed word the page asked for, with
  // the language the page asked in (the service compares the word with that locale's).
  purgeRemoved: (password: string, confirm: string, locale: string) =>
    call<{ deleted: Partial<PurgeCounts> }>("POST", "/api/v1/danger/purge-removed", { password, confirm, locale }),
  resetRubban: (password: string, confirm: string, locale: string) =>
    call<{ phase?: string; kept?: string[] }>("POST", "/api/v1/danger/reset", { password, confirm, locale }),
  // 015 US3/US4, Server settings (owner): every change carries the owner's password (403
  // bad_password). Access and peer changes apply at once and answer with the GET body; a
  // listening change is saved for the next restart (409 would_lock_out unless confirmed).
  server: () => call<ServerView>("GET", "/api/v1/server"),
  setServerAccess: (password: string, change: Partial<ServerAccess>, confirm = false) =>
    call<ServerView>("PUT", "/api/v1/server/access", { password, ...change, ...(confirm ? { confirm: true } : {}) }),
  // untrust: 409 would_lock_out when this page comes through that proxy, unless confirmed.
  serverPeer: (password: string, peer: string, action: PeerAction, typed = false, confirm = false) =>
    call<ServerView>("POST", "/api/v1/server/peers", {
      password,
      peer,
      action,
      ...(typed ? { typed: true } : {}),
      ...(confirm ? { confirm: true } : {}),
    }),
  setServerListen: (password: string, host: ListenHost, port: number, confirm = false) =>
    call<ServerView>("PUT", "/api/v1/server/listen", { password, host, port, ...(confirm ? { confirm: true } : {}) }),
  setServerTickets: (password: string, leadMayAddAgents: boolean) =>
    call<ServerView>("PUT", "/api/v1/server/tickets", { password, lead_may_add_agents: leadMayAddAgents }),
  restartServer: (password: string) => call<{ restarting: boolean }>("POST", "/api/v1/server/restart", { password }),
  // 017: app updates. Reading is for anyone signed in; changes need the Server settings rights.
  updates: () => call<UpdatesView>("GET", "/api/v1/updates"),
  setUpdateSettings: (change: UpdateSettingsChange) => call<UpdatesView>("PUT", "/api/v1/updates/settings", change),
  requestUpdate: (action: "check" | "install") => call<UpdatesView>("POST", "/api/v1/updates/request", { action }),
  createProject: (body: NewProjectBody) =>
    call<{ project: string; revision: string | null; overlaps: OverlapItem[] }>("POST", "/api/v1/projects", body),
  // 012: archived and removed projects, and archiving, restoring and removing one (owner).
  archivedProjects: () => call<{ projects: ProjectSummary[] }>("GET", "/api/v1/projects?archived=1"),
  removedProjects: () => call<RemovedProject[]>("GET", "/api/v1/removed-projects"),
  archiveProject: (project: string) => call<unknown>("POST", `/api/v1/projects/${encodeURIComponent(project)}/archive`),
  restoreProject: (project: string) => call<unknown>("POST", `/api/v1/projects/${encodeURIComponent(project)}/restore`),
  removeProject: (project: string, clearRecords: boolean) =>
    call<{ cleared: Record<string, number> }>("DELETE", `/api/v1/projects/${encodeURIComponent(project)}`, { clear_records: clearRecords }),
  // 012: a project's agents and lead. Reading is for anyone signed in; every change is the owner's
  // and carries the revision it was made against (409 stale with the current view, FR-016).
  agents: (project: string) => call<AgentsView>("GET", `/api/v1/projects/${encodeURIComponent(project)}/agents`),
  addAgent: (project: string, revision: string, member: NewAgentBody, confirmed: readonly OverlapItem[] = []) =>
    call<{ agent?: AgentSettings; revision?: string }>("POST", `/api/v1/projects/${encodeURIComponent(project)}/agents`, {
      revision,
      member,
      ...(confirmed.length ? { overlap_confirmed: confirmed } : {}),
    }),
  editAgent: (project: string, id: string, revision: string, changes: AgentChanges, confirm = false) =>
    call<{ applies_to?: "new_threads"; live?: LiveThread[]; revision?: string }>(
      "PATCH",
      `/api/v1/projects/${encodeURIComponent(project)}/agents/${encodeURIComponent(id)}`,
      { revision, changes, ...(confirm ? { confirm: true } : {}) },
    ),
  agentAction: (project: string, id: string, action: "archive" | "restore", revision: string, confirmed: readonly OverlapItem[] = []) =>
    call<{ revision?: string }>("POST", `/api/v1/projects/${encodeURIComponent(project)}/agents/${encodeURIComponent(id)}/${action}`, {
      revision,
      ...(confirmed.length ? { overlap_confirmed: confirmed } : {}),
    }),
  relocateAgent: (project: string, id: string, revision: string, path: string, confirmed: readonly OverlapItem[] = []) =>
    call<{ undecided?: string[]; revision?: string }>("POST", `/api/v1/projects/${encodeURIComponent(project)}/agents/${encodeURIComponent(id)}/relocate`, {
      revision,
      path,
      ...(confirmed.length ? { overlap_confirmed: confirmed } : {}),
    }),
  refreshAgent: (project: string, id: string, revision: string) =>
    call<{ revision?: string }>("POST", `/api/v1/projects/${encodeURIComponent(project)}/agents/${encodeURIComponent(id)}/refresh`, { revision }),
  removeAgent: (project: string, id: string, revision: string, clearRecords: boolean) =>
    call<{ revision?: string }>("DELETE", `/api/v1/projects/${encodeURIComponent(project)}/agents/${encodeURIComponent(id)}`, {
      revision,
      clear_records: clearRecords,
    }),
  setLead: (project: string, revision: string, changes: LeadChanges) =>
    call<{ revision?: string }>("PATCH", `/api/v1/projects/${encodeURIComponent(project)}/lead`, { revision, ...changes }),
  // 011 FR-014: the user's answer to a lead's request for an agent.
  decideRequest: (id: string, decision: "approve" | "decline", choice: AddChoice = "start") =>
    call<{ request: string; decision: string }>("POST", `/api/v1/agent-requests/${encodeURIComponent(id)}`, { decision, choice }),
  // 011: tickets ("conversations" on the board). Opening one never starts a session (FR-017).
  tickets: {
    list: (project: string, state: "open" | "closed" | "archived" | "all" = "open", before: string | null = null) =>
      call<{ items: TicketItem[]; next: string | null }>(
        "GET",
        `/api/v1/projects/${encodeURIComponent(project)}/tickets?${new URLSearchParams({ state, ...(before ? { before } : {}) }).toString()}`,
      ),
    get: (id: string) => call<TicketDetail>("GET", `/api/v1/tickets/${encodeURIComponent(id)}`),
    resolve: (project: string, ref: string) =>
      call<RefResolution>("GET", `/api/v1/projects/${encodeURIComponent(project)}/refs/${encodeURIComponent(ref)}`),
    rename: (id: string, title: string) => call<TicketDetail>("PATCH", `/api/v1/tickets/${encodeURIComponent(id)}`, { title }),
    // Adds and starts (or resumes) its thread. Without a choice a busy agent is refused (409
    // busy_elsewhere, holders in params) for the user to choose switch or alongside.
    addAgent: (id: string, agent: string, choice: AddChoice | null = null) =>
      call<{ conversation: string; ticket: TicketDetail }>(
        "POST",
        `/api/v1/tickets/${encodeURIComponent(id)}/agents`,
        choice ? { agent, choice } : { agent },
      ),
    // Owner only: lets the Lead bring agents in without asking (null: as the project says).
    setLeadMayAdd: (id: string, value: boolean | null) =>
      call<TicketDetail>("PATCH", `/api/v1/tickets/${encodeURIComponent(id)}`, { lead_may_add: value }),
    // Close stops its running threads (records kept); reopen starts nothing unless resume. 013:
    // with how it ended (the outcome is checked before anything stops); `suggested` when the
    // user confirmed the Lead's suggestion.
    close: (id: string, body: (OutcomeBody & { suggested?: boolean }) | null = null) =>
      call<{ ticket: TicketDetail; result: { stopped: string[] } }>(
        "POST",
        `/api/v1/tickets/${encodeURIComponent(id)}/close`,
        body ?? undefined,
      ),
    // 013 FR-005: change how a closed or archived conversation ended (409 not_closed otherwise).
    setOutcome: (id: string, body: OutcomeBody) => call<TicketDetail>("PUT", `/api/v1/tickets/${encodeURIComponent(id)}/outcome`, body),
    // 013 FR-012: the Lead's suggestion is no longer current; nothing closes.
    dismissSuggestion: (id: string) => call<TicketDetail>("DELETE", `/api/v1/tickets/${encodeURIComponent(id)}/suggestion`),
    reopen: (id: string, resume: boolean) =>
      call<{ ticket: TicketDetail; result: { threads: { agent: string; conversation: string; outcome: string }[] } }>(
        "POST",
        `/api/v1/tickets/${encodeURIComponent(id)}/reopen`,
        { resume },
      ),
    // Stops its thread and takes it out; its records stay (FR-012).
    removeAgent: (id: string, agent: string) =>
      call<TicketDetail>("DELETE", `/api/v1/tickets/${encodeURIComponent(id)}/agents/${encodeURIComponent(agent)}`),
  },
};

/** Which conversation a live thread shows, and whether retention shortened it (FR-006). */
export interface ThreadMeta {
  conversation: string | null;
  pruned: boolean;
  started_at?: string | null; // when the thread's conversation began (005 status bar)
}

/** New messages for a thread the viewer holds; `from` is the oldest one still kept. */
export interface ThreadAppend {
  from: string | null;
  messages: RoomMessage[];
}

/** A thread after an append: the held messages from `from` on, then the new ones. */
export function appendThread(held: RoomMessage[], add: ThreadAppend): RoomMessage[] {
  const at = add.from === null ? held.length : held.findIndex((m) => m.id === add.from);
  return [...held.slice(Math.max(0, at)), ...add.messages];
}

export type LiveMessage =
  // features: what this service offers beyond the shared contract (the Rust service: "shells").
  | { type: "hello"; server_time: string; features?: string[] }
  // 012: `reset` while Rubban is being reset (its phase), null otherwise.
  | { type: "summary"; projects: ProjectSummary[]; spaces_revision?: string | null; reset?: { phase: string } | null }
  | ({ type: "workspace"; project?: string | null } & WorkspaceInfo)
  | { type: "cards"; project?: string | null; cards: CardData[] }
  | {
      type: "threads";
      project?: string | null;
      threads: Record<string, RoomMessage[]>;
      meta?: Record<string, ThreadMeta>;
      /** Threads the viewer already holds: keep its messages from `from` on, then add these. */
      append?: Record<string, ThreadAppend>;
    }
  | { type: "conversation"; project: string; conversation: ConversationItem }
  // The summary and cards were checked and have not changed (only their ages moved on).
  | { type: "unchanged"; project?: string | null; refresh?: boolean }
  // 008: the plan windows, on change and on connect; null when none is newer than 6 h. Carried
  // as `plan`; a message with the windows' own fields at its top level is read the same.
  | ({ type: "plan_usage"; plan?: PlanUsage | null } & Partial<PlanUsage>)
  // 011: the viewed ticket, on each snapshot while one is viewed ({"type":"view", ticket}).
  | { type: "ticket"; project: string | null; ticket: TicketDetail }
  | { type: "pong" };

/** The plan windows a plan_usage message carries (null: none to show). */
export function planOf(m: { plan?: PlanUsage | null } & Partial<PlanUsage>): PlanUsage | null {
  if (m.plan !== undefined) return m.plan;
  if (typeof m.at !== "string") return null;
  return { five: m.five ?? null, week: m.week ?? null, at: m.at, age_seconds: m.age_seconds ?? null };
}

export interface LiveConnection {
  stop: () => void;
  /** Send now if connected; nothing is queued (XII). Callers re-send what matters on reconnect. */
  send: (message: Record<string, unknown>) => void;
}

/** Live feed with reconnect. Never queues actions: while disconnected the UI says so (XII).
 *  onOpen runs on every (re)connect, so the viewer can say again which project it views. */
/** Both services send the live feed something at least every 10 s. A socket that has said nothing
 *  for this long is dead even if the browser still calls it open: after a sleep, a network change
 *  or a dropped remote link, TCP can lose the connection without telling either end, and the board
 *  would sit "online" while every update after that is lost. */
export const LIVE_SILENCE_MS = 35_000;
/** Back in view, back online, or a terminal just reached the service: a feed quiet this long is
 *  replaced at once rather than after the full silence. */
export const LIVE_STALE_ON_RETURN_MS = 15_000;

export function connectLive(
  onMessage: (m: LiveMessage) => void,
  onState: (online: boolean) => void,
  onOpen: (send: (message: Record<string, unknown>) => void) => void = () => undefined,
): LiveConnection {
  let socket: WebSocket | null = null;
  let stopped = false;
  let retry = 1000;
  let timer: number | undefined;
  let heard = 0; // when the current socket last said anything (or began to connect)

  const connected = () => socket?.readyState === WebSocket.OPEN || socket?.readyState === WebSocket.CONNECTING;
  const retryLater = () => {
    if (stopped || connected()) return;
    window.clearTimeout(timer);
    timer = window.setTimeout(open, retry);
    retry = Math.min(retry * 2, 15000);
  };
  const open = () => {
    if (stopped) return;
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    socket = new WebSocket(`${proto}//${location.host}/api/v1/live`);
    heard = Date.now();
    socket.onopen = () => {
      retry = 1000;
      heard = Date.now();
      onState(true);
      onOpen(send);
    };
    socket.onmessage = (e) => {
      heard = Date.now();
      onMessage(JSON.parse(String(e.data)) as LiveMessage);
    };
    socket.onclose = (e) => {
      onState(false);
      if (stopped) return;
      if (e.code === 4401) {
        window.dispatchEvent(new Event("rubban:signed-out"));
        return;
      }
      // A refused upgrade reaches the browser as 1006, not 4401: ask the API whether the
      // sign-in is still valid before retrying, so an expired board says so instead of
      // showing "offline" forever.
      api.me().then(retryLater, (err: unknown) => {
        if (stopped) return;
        if (err instanceof ApiError && err.status === 401) {
          window.dispatchEvent(new Event("rubban:signed-out"));
          return;
        }
        retryLater();
      });
    };
  };
  const send = (message: Record<string, unknown>) => {
    if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(message));
  };
  // A silent socket (open or still connecting) is dropped without waiting for its close, which a
  // dead connection may never deliver, and a new one opened: its snapshot brings the board up to date.
  const replaceIfSilent = (limit: number) => {
    if (stopped || !connected() || Date.now() - heard <= limit) return;
    const old = socket;
    socket = null;
    if (old) {
      old.onopen = old.onmessage = old.onclose = null;
      try {
        old.close();
      } catch {
        // already closing
      }
    }
    onState(false);
    window.clearTimeout(timer);
    open();
  };
  const watchdog = window.setInterval(() => replaceIfSilent(LIVE_SILENCE_MS), 5000);
  const returned = () => {
    if (document.visibilityState !== "hidden") replaceIfSilent(LIVE_STALE_ON_RETURN_MS);
  };
  window.addEventListener("focus", returned);
  window.addEventListener("online", returned);
  document.addEventListener("visibilitychange", returned);
  // A terminal has just got through: the service is there, so a waiting retry goes now, and "Reconnecting"
  // ends with the feed really back rather than up to 15 s later. A feed that claims to be open but
  // has gone quiet is replaced: the terminal working while the conversation stays still was that.
  const reached = () => {
    if (stopped) return;
    if (connected()) return replaceIfSilent(LIVE_STALE_ON_RETURN_MS); // open, but maybe dead
    window.clearTimeout(timer);
    open();
  };
  window.addEventListener("rubban:service-reached", reached);
  open();
  return {
    send,
    stop: () => {
      stopped = true;
      window.removeEventListener("rubban:service-reached", reached);
      window.removeEventListener("focus", returned);
      window.removeEventListener("online", returned);
      document.removeEventListener("visibilitychange", returned);
      window.clearInterval(watchdog);
      if (timer !== undefined) window.clearTimeout(timer);
      socket?.close();
    },
  };
}
