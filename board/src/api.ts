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
  terminal_state: "ready" | "off" | "missing";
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
}

// A durable conversation (002 data-model, contracts/service-api.md "Conversations"). `running` is
// whether a live launch is bound to it now; `state` is what Rubban recorded.
export interface ConversationItem {
  id: string;
  project: string;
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
}

export interface ConversationRecord {
  conversation: ConversationItem;
  record: { messages: RoomMessage[]; before: string | null };
  plan?: PlanDocument | null;
  reviews?: PlanReview[];
}

export interface Me {
  username: string;
  display_name: string;
  locale: string | null;
  theme: "system" | "light" | "dark";
  is_owner: boolean;
  csrf: string;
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
  needs_you_items: NeedsYouItem[];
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
}

export interface NeedsYouItem extends SessionFacts {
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
  members?: { name: string; role: string; path: string; stopped?: StopRecord | null }[];
  lead?: { enabled: boolean; running: boolean; stopped?: StopRecord | null; path?: string };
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
  if (!response.ok) throw new ApiError(response.status, data.error?.code ?? "unknown_error", data.error?.params ?? {});
  return data as T;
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
  updateMe: (patch: { locale?: string; theme?: string }) => call<{ ok: boolean }>("PATCH", "/api/v1/me", patch),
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
  // "requested", or "confirm_in_session": Claude Code asks once, and that is answered in the session.
  // name titles the session on claude.ai and in the Claude app.
  remoteControlOn: (id: string, name: string) =>
    call<{ outcome: "requested" | "confirm_in_session" }>("POST", `/api/v1/cards/${encodeURIComponent(id)}/remote-control`, { name }),
  // "requested_off": "Disconnect this session" was chosen; the session's next hook says it is off.
  remoteControlOff: (id: string) =>
    call<{ outcome: "requested_off" }>("POST", `/api/v1/cards/${encodeURIComponent(id)}/remote-control/off`),
  compose: (id: string, text: string) =>
    call<{ outcome: string }>("POST", `/api/v1/cards/${encodeURIComponent(id)}/compose`, { text }),
  // Project-bound: always say which project, never rely on the service's default.
  roomSend: (project: string, mentions: string[], text: string) =>
    call<{ outcome: string }>("POST", `/api/v1/room?project=${encodeURIComponent(project)}`, { mentions, text }),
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
  conversations: (project: string, q: { member?: string; lead?: boolean; cursor?: string | null; archived?: boolean }) => {
    const params = new URLSearchParams();
    if (q.lead) params.set("lead", "1");
    else if (q.member) params.set("member", q.member);
    if (q.archived) params.set("archived", "1");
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
  ) =>
    call<{ conversation: ConversationItem; warning: string | null; members?: ImplementResult[] }>(
      "POST",
      `/api/v1/projects/${encodeURIComponent(project)}/conversations`,
      {
        ...who,
        ...start,
        ...(copy ? { worktree: copy.worktree, ...(copy.confirm ? { confirm: true } : {}) } : {}),
        ...launchRemoteControl(remoteControl),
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
    change: { history?: { max_age_days: number; max_messages: number }; start_conversations?: boolean; remote_control?: boolean },
  ) =>
    call<{ history: ProjectDetail["history"]; board: ProjectDetail["board"]; remote_control: boolean }>(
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
  ) => {
    const body = {
      ...(confirmUnknown ? { confirm_unknown: true } : {}),
      ...launchRemoteControl(remoteControl),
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
  users: () =>
    call<{ users: { id: string; username: string; display_name: string; is_owner: boolean }[] }>(
      "GET",
      "/api/v1/users",
    ),
  addUser: (username: string, password: string) => call<{ id: string }>("POST", "/api/v1/users", { username, password }),
  removeUser: (id: string) => call<{ ok: boolean }>("DELETE", `/api/v1/users/${encodeURIComponent(id)}`),
  revokeUser: (id: string) => call<{ ok: boolean }>("POST", `/api/v1/users/${encodeURIComponent(id)}/revoke`),
};

/** Which conversation a live thread shows, and whether retention shortened it (FR-006). */
export interface ThreadMeta {
  conversation: string | null;
  pruned: boolean;
  started_at?: string | null; // when the thread's conversation began (005 status bar)
}

export type LiveMessage =
  | { type: "hello"; server_time: string }
  | { type: "summary"; projects: ProjectSummary[]; spaces_revision?: string | null }
  | ({ type: "workspace"; project?: string | null } & WorkspaceInfo)
  | { type: "cards"; project?: string | null; cards: CardData[] }
  | { type: "threads"; project?: string | null; threads: Record<string, RoomMessage[]>; meta?: Record<string, ThreadMeta> }
  | { type: "conversation"; project: string; conversation: ConversationItem }
  | { type: "pong" };

export interface LiveConnection {
  stop: () => void;
  /** Send now if connected; nothing is queued (XII). Callers re-send what matters on reconnect. */
  send: (message: Record<string, unknown>) => void;
}

/** Live feed with reconnect. Never queues actions: while disconnected the UI says so (XII).
 *  onOpen runs on every (re)connect, so the viewer can say again which project it views. */
export function connectLive(
  onMessage: (m: LiveMessage) => void,
  onState: (online: boolean) => void,
  onOpen: (send: (message: Record<string, unknown>) => void) => void = () => undefined,
): LiveConnection {
  let socket: WebSocket | null = null;
  let stopped = false;
  let retry = 1000;
  let timer: number | undefined;

  const retryLater = () => {
    if (stopped) return;
    timer = window.setTimeout(open, retry);
    retry = Math.min(retry * 2, 15000);
  };
  const open = () => {
    if (stopped) return;
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    socket = new WebSocket(`${proto}//${location.host}/api/v1/live`);
    socket.onopen = () => {
      retry = 1000;
      onState(true);
      onOpen(send);
    };
    socket.onmessage = (e) => onMessage(JSON.parse(String(e.data)) as LiveMessage);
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
  open();
  return {
    send,
    stop: () => {
      stopped = true;
      if (timer !== undefined) window.clearTimeout(timer);
      socket?.close();
    },
  };
}
