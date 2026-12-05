import type { Browse, Candidate, FolderSignal, FolderState, InheritedFile, NewProjectBody, OverlapItem, ReadinessCheck, ReadinessResult, ScanResult } from "../api";

// The setup wizard's rules (012 US2, FR-008, FR-010a, FR-012), kept pure so they are tested on
// their own (tests/unit/wizard.test.ts). Names, prefixes and validation follow the CLI exactly
// (config/models.py, discovery/candidates.py): the board says the same "no" the CLI says, before
// the service is asked, and the service still decides. Nothing here is user-visible text: every
// problem is a code the catalogue words (errors.<code>).

export const SLUG = /^[a-z0-9][a-z0-9-]{0,31}$/; // models.SLUG: names become CLI arguments
export const WINDOW_NAME = /^[a-z][a-z0-9-]{0,31}$/; // never numeric: tmux reads it as an index
export const COPY_WINDOW_PREFIX = "wt-"; // windows of conversations in separate copies
export const RESERVED_AGENT_NAMES: readonly string[] = ["lead", "all", "room"];
export const RESERVED_PROJECT_NAMES: readonly string[] = ["api", "term", "i18n", "console", "assets"];
export const ROLE_MAX = 500;
export const PREFIX = /^[A-Za-z]{1,6}$/;
export const FOLDER_LIMIT = { min: 1, max: 8, default: 3 } as const;
export const MIN_PASSWORD = 12; // auth.MIN_PASSWORD: the service says the same in its refusal
/** A new password and its confirmation: the form goes nowhere until they are the same, exactly
 * (no trimming: a space typed is part of the password). The confirmation is never sent. */
export function passwordsMatch(password: string, confirm: string): boolean {
  return password === confirm;
}
const NAME_MAX = 32;
// models._BYPASS after shell quotes and backslashes are removed: a side window never skips
// Claude's permission prompts (Constitution IV).
const SHELL_QUOTING = /["'\\]/g;
const BYPASS = /dangerously[-_]skip[-_]permissions|bypass[-_]?permissions/i;

/** candidates.slugify: lowercase, runs of anything else become "-", at most 32 characters. */
export function slugify(name: string): string {
  const slug = name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, NAME_MAX)
    .replace(/^-+|-+$/g, "");
  return slug || "member";
}

/** candidates.unique_names for one name: "api", "api-2"…, never taken and never reserved. */
export function uniqueName(name: string, taken: Iterable<string>): string {
  const used = new Set([...taken, ...RESERVED_AGENT_NAMES]);
  let candidate = name;
  for (let i = 2; used.has(candidate); i += 1) {
    const suffix = `-${i}`;
    candidate = `${name.slice(0, NAME_MAX - suffix.length)}${suffix}`;
  }
  return candidate;
}

/** models.derive_prefix: the initials of a name of two to four words, else its first two
 *  letters; "T" for a name with no letters. */
export function derivePrefix(slug: string): string {
  const words = slug.split(/[-_]/).filter((w) => /\p{L}/u.test(w));
  if (words.length >= 2 && words.length <= 4) return words.map((w) => [...w].find((c) => /\p{L}/u.test(c)) ?? "").join("").toUpperCase();
  const letters = [...slug].filter((c) => /[A-Za-z]/.test(c)).join("");
  return letters.slice(0, 2).toUpperCase() || "T";
}

const segments = (path: string): string[] => path.split("/").filter(Boolean);
const joinPath = (parts: readonly string[]): string => `/${parts.join("/")}`;

/** The last part of a path ("" for the top folder). */
export function baseName(path: string): string {
  return segments(path).at(-1) ?? "";
}

/** The parent of a path, or null at the top. */
export function parentOf(path: string): string | null {
  const parts = segments(path);
  return parts.length === 0 ? null : joinPath(parts.slice(0, -1));
}

/** Whether `path` is `folder` or inside it, by path parts (never by string prefix). */
export function isInside(path: string, folder: string): boolean {
  const p = segments(path);
  const f = segments(folder);
  return f.length <= p.length && f.every((s, i) => p[i] === s);
}

/** FR-010a: the suggested root, the nearest folder holding every chosen agent. */
export function suggestRoot(paths: readonly string[]): string | null {
  if (paths.length === 0) return null;
  const [first, ...rest] = paths.map(segments);
  let common = first ?? [];
  for (const p of rest) {
    let i = 0;
    while (i < common.length && i < p.length && common[i] === p[i]) i += 1;
    common = common.slice(0, i);
  }
  return joinPath(common);
}

/** The roots the owner may pick without typing a path: the suggestion and each folder above it,
 *  up to the outermost scan folder holding it (only the suggestion when none does). */
export function rootChoices(suggested: string | null, scanFolders: readonly string[]): string[] {
  if (suggested === null) return [];
  const holders = scanFolders.filter((f) => isInside(suggested, f));
  if (holders.length === 0) return [suggested];
  const outer = holders.reduce((a, b) => (segments(a).length <= segments(b).length ? a : b));
  const out: string[] = [];
  for (let p: string | null = suggested; p !== null && isInside(p, outer); p = parentOf(p)) out.push(p);
  return out;
}

export interface SideWindow {
  name: string;
  command: string;
}

/** One chosen folder, as the owner shapes it into an agent before Create. */
export interface AgentDraft {
  path: string;
  name: string;
  role: string;
  model: string;
  start_commands: SideWindow[];
  inherit: string[]; // inherited files kept; every other excludable file is excluded (FR-013)
  detected: FolderSignal[];
  seen_before: boolean | null; // null: not known
}

export interface ProjectDraft {
  name: string;
  root: string;
  prefix: string;
  // A suggestion follows the agents until the owner changes the field (FR-010a).
  name_set: boolean;
  root_set: boolean;
  prefix_set: boolean;
  lead_enabled: boolean;
  // 012 US7 (FR-035 to FR-038): where the lead runs. null: Rubban's own folder (the default); a
  // path: a folder the owner chose inside a scan folder, with the inherited files kept for it and
  // the agents whose folder overlaps it that the owner chose to keep beside it ("keep both").
  lead_folder: string | null;
  lead_inherit: string[];
  lead_kept: string[];
  folder_limit: number;
  lead_may_add_agents: boolean | null; // null: as the server says
  remote_control: boolean;
}

export const STEPS = ["readiness", "folders", "agents", "review", "lead", "project", "create"] as const;
export type Step = (typeof STEPS)[number];

/** The project draft (FR-008): what the owner chose, on this device only. Never a password, the
 *  setup link or its secret: the wizard never holds them, and `toStored` keeps named fields only. */
export interface WizardDraft {
  v: 1;
  step: Step;
  found: Candidate[];
  agents: AgentDraft[];
  project: ProjectDraft;
}

export function emptyDraft(): WizardDraft {
  return {
    v: 1,
    step: "readiness",
    found: [],
    agents: [],
    project: {
      name: "",
      root: "",
      prefix: "",
      name_set: false,
      root_set: false,
      prefix_set: false,
      lead_enabled: true,
      lead_folder: null,
      lead_inherit: [],
      lead_kept: [],
      folder_limit: FOLDER_LIMIT.default,
      lead_may_add_agents: null,
      remote_control: false,
    },
  };
}

/** The scanned folders kept, the same folder once (the newest scan's view of it wins). */
export function mergeFound(found: readonly Candidate[], scanned: readonly Candidate[]): Candidate[] {
  const fresh = new Set(scanned.map((c) => c.path));
  return [...found.filter((c) => !fresh.has(c.path)), ...scanned];
}

/** Tick a folder: an agent with the suggested name (unique among the chosen), no role, the
 *  default model, no side windows, and no inherited file kept (FR-013). */
export function tick(draft: WizardDraft, c: Candidate): WizardDraft {
  if (draft.agents.some((a) => a.path === c.path)) return draft;
  const name = uniqueName(c.name, draft.agents.map((a) => a.name));
  const agent: AgentDraft = {
    path: c.path,
    name,
    role: "",
    model: "",
    start_commands: [],
    inherit: [],
    detected: [...c.signals],
    seen_before: c.seen_before,
  };
  return withSuggestions({ ...draft, agents: [...draft.agents, agent] });
}

export function untick(draft: WizardDraft, path: string): WizardDraft {
  return withSuggestions({ ...draft, agents: draft.agents.filter((a) => a.path !== path) });
}

/** FR-010a: the root, name and prefix follow the chosen agents until the owner sets them. */
export function withSuggestions(draft: WizardDraft): WizardDraft {
  const p = { ...draft.project };
  if (!p.root_set) p.root = suggestRoot(draft.agents.map((a) => a.path)) ?? "";
  if (!p.name_set) p.name = p.root ? slugify(baseName(p.root)) : "";
  if (!p.prefix_set) p.prefix = p.name ? derivePrefix(p.name) : "";
  return { ...draft, project: p };
}

/** A side window's problem (models.StartCommand, Member._unique_windows), or null. */
export function windowProblem(w: SideWindow, others: readonly SideWindow[]): string | null {
  if (!WINDOW_NAME.test(w.name)) return "string_pattern_mismatch";
  if (w.name.startsWith(COPY_WINDOW_PREFIX)) return "start_command_name_reserved";
  if (w.name === "claude" || others.some((o) => o.name === w.name)) return "start_command_names_not_unique";
  if (w.command === "") return "string_too_short"; // StartCommand.command: min_length=1
  if (BYPASS.test(w.command.replace(SHELL_QUOTING, ""))) return "start_command_bypass";
  return null;
}

/** An agent's name problem among the others chosen, or null. */
export function nameProblem(name: string, others: readonly string[]): string | null {
  if (!SLUG.test(name)) return "string_pattern_mismatch";
  if (RESERVED_AGENT_NAMES.includes(name)) return "member_name_reserved";
  if (others.includes(name)) return "member_names_not_unique";
  return null;
}

/** Every problem of one agent, by field. */
export function agentProblems(agent: AgentDraft, otherNames: readonly string[]): { name: string | null; role: string | null; windows: (string | null)[] } {
  return {
    name: nameProblem(agent.name, otherNames),
    role: [...agent.role].length > ROLE_MAX ? "string_too_long" : null,
    windows: agent.start_commands.map((w, i) => windowProblem(w, agent.start_commands.filter((_, j) => j !== i))),
  };
}

export function agentOk(agent: AgentDraft, otherNames: readonly string[]): boolean {
  const p = agentProblems(agent, otherNames);
  return p.name === null && p.role === null && p.windows.every((w) => w === null);
}

export function agentsOk(agents: readonly AgentDraft[]): boolean {
  return agents.every((a, i) => agentOk(a, agents.filter((_, j) => j !== i).map((o) => o.name)));
}

/** The project step's problems, by field (models.Workspace, TicketsCfg). `taken`: the names of the
 *  projects the board can see, so a clash shows at the field before Create (the service still
 *  decides: it also knows archived and removed projects, and every prefix). */
export function projectProblems(
  p: ProjectDraft,
  taken: readonly string[] = [],
): { name: string | null; prefix: string | null; folder_limit: string | null; root: string | null } {
  return {
    name: !SLUG.test(p.name)
      ? "string_pattern_mismatch"
      : RESERVED_PROJECT_NAMES.includes(p.name)
        ? "project_name_reserved"
        : taken.includes(p.name)
          ? "name_taken"
          : null,
    prefix: p.prefix !== "" && !PREFIX.test(p.prefix) ? "ticket_prefix_invalid" : null,
    folder_limit:
      Number.isInteger(p.folder_limit) && p.folder_limit >= FOLDER_LIMIT.min && p.folder_limit <= FOLDER_LIMIT.max ? null : "out_of_range",
    root: p.root.startsWith("/") ? null : "path_not_absolute",
  };
}

/** FR-012: a project needs an agent or its lead. */
export function hasSomeone(draft: WizardDraft): boolean {
  return draft.agents.length > 0 || draft.project.lead_enabled;
}

/** Whether the owner may go on from a step. */
export function stepOk(draft: WizardDraft, step: Step, taken: readonly string[] = []): boolean {
  switch (step) {
    case "agents":
      return hasSomeone(draft);
    case "lead":
      return hasSomeone(draft) && unresolvedLeadOverlaps(draft).length === 0;
    case "review":
      return agentsOk(draft.agents);
    case "project":
    case "create":
      return (
        hasSomeone(draft) &&
        agentsOk(draft.agents) &&
        unresolvedLeadOverlaps(draft).length === 0 &&
        Object.values(projectProblems(draft.project, taken)).every((v) => v === null)
      );
    default:
      return true;
  }
}

// --- the lead's folder (012 US7, FR-035 to FR-038) ---------------------------------------------

/** How a chosen lead folder meets an agent's: the same folder (FR-037), or one inside the other
 *  (FR-038: "inside": the lead's folder lies inside the agent's; "around": it holds the agent's). */
export type OverlapKind = "same" | "inside" | "around";
export const OVERLAP_KINDS: readonly OverlapKind[] = ["same", "inside", "around"];

export function overlapKind(lead: string, agent: string): OverlapKind | null {
  if (isInside(lead, agent) && isInside(agent, lead)) return "same";
  if (isInside(lead, agent)) return "inside";
  if (isInside(agent, lead)) return "around";
  return null;
}

/** The draft's agents whose folder overlaps the chosen lead folder, by path parts. */
export function leadOverlaps(draft: WizardDraft): { agent: AgentDraft; kind: OverlapKind }[] {
  const folder = draft.project.lead_enabled ? draft.project.lead_folder : null;
  if (folder === null) return [];
  return draft.agents.flatMap((agent) => {
    const kind = overlapKind(folder, agent.path);
    return kind ? [{ agent, kind }] : [];
  });
}

/** The overlaps the owner has not answered yet: Next waits for keep both, drop the agent or
 *  another folder (FR-037: before anything is saved). */
export function unresolvedLeadOverlaps(draft: WizardDraft): { agent: AgentDraft; kind: OverlapKind }[] {
  return leadOverlaps(draft).filter((o) => !draft.project.lead_kept.includes(o.agent.path));
}

/** Choose where the lead runs: a new folder starts with nothing kept and nothing confirmed. */
export function withLeadFolder(draft: WizardDraft, folder: string | null): WizardDraft {
  if (draft.project.lead_folder === folder) return draft;
  return { ...draft, project: { ...draft.project, lead_folder: folder, lead_inherit: [], lead_kept: [] } };
}

/** Whether this folder is where the lead runs (a lead that is on, in a folder the owner chose). */
export function isLeadFolder(draft: WizardDraft, path: string): boolean {
  return draft.project.lead_enabled && draft.project.lead_folder === path;
}

/** The agents step's "Use as the lead's folder": the lead runs in this found folder, which is
 *  therefore no agent (a folder is one or the other from here, so "the same folder as an agent"
 *  never arises this way). At most one: choosing another moves the lead. The lead step then opens
 *  with it chosen, still warning about the agents inside it. */
export function leadHere(draft: WizardDraft, path: string): WizardDraft {
  const d = untick(draft, path);
  return withLeadFolder({ ...d, project: { ...d.project, lead_enabled: true } }, path);
}

/** "Use as an agent instead": the lead goes back to Rubban's own folder and the folder is ticked. */
export function agentHere(draft: WizardDraft, c: Candidate): WizardDraft {
  const d = draft.project.lead_folder === c.path ? withLeadFolder(draft, null) : draft;
  return tick(d, c);
}

/** "Keep both": the agent stays, and the overlap is confirmed for Create. */
export function keepBoth(draft: WizardDraft, agentPath: string): WizardDraft {
  if (draft.project.lead_kept.includes(agentPath)) return draft;
  return { ...draft, project: { ...draft.project, lead_kept: [...draft.project.lead_kept, agentPath] } };
}

/** "Drop the agent": the folder is the lead's alone. */
export function dropForLead(draft: WizardDraft, agentPath: string): WizardDraft {
  const d = untick(draft, agentPath);
  return { ...d, project: { ...d.project, lead_kept: d.project.lead_kept.filter((p) => p !== agentPath) } };
}

/** Create's 409 overlap_unconfirmed, when every overlap it names is one the owner already chose to
 *  keep at the lead step (the lead with an agent of this new project): Create may send them back
 *  confirmed at once. Anything else (another project's agent or lead) is shown to the owner. */
export function keptAtLeadStep(items: readonly OverlapItem[], draft: WizardDraft): boolean {
  const kept = new Set(draft.project.lead_kept);
  const mine = new Map(draft.agents.map((a) => [a.name, a.path]));
  return (
    items.length > 0 &&
    items.every((o) => (o.subject === "lead" || o.agent === "lead") && o.project === draft.project.name && kept.has(mine.get(o.subject === "lead" ? o.agent : o.subject) ?? "\u0000"))
  );
}

/** The draft with only what lies inside these scan folders (review E2): a folder the owner
 *  removed, or one gone from the list since the draft was kept, takes its candidates and ticked
 *  agents with it. The same draft when nothing changes; `dropped` names the agents unticked. */
export function onlyInside(draft: WizardDraft, scanFolders: readonly string[]): { draft: WizardDraft; dropped: AgentDraft[] } {
  const inside = (path: string) => scanFolders.some((f) => isInside(path, f));
  const found = draft.found.filter((c) => inside(c.path));
  const dropped = draft.agents.filter((a) => !inside(a.path));
  if (found.length === draft.found.length && dropped.length === 0) return { draft, dropped };
  return { draft: withSuggestions({ ...draft, found, agents: draft.agents.filter((a) => inside(a.path)) }), dropped };
}

/** An agent whose folder is gone (review W3): no longer ticked, and no longer offered. */
export function dropFolder(draft: WizardDraft, path: string): WizardDraft {
  return untick({ ...draft, found: draft.found.filter((c) => c.path !== path) }, path);
}

// --- where a refusal of Create sends the owner (review E2, W2, W3) -----------------------------

/** The project fields a refusal can name. */
export type ProjectField = "name" | "prefix" | "root";

const PROJECT_FIELD: Record<string, ProjectField> = {
  name_taken: "name",
  project_name_reserved: "name",
  prefix_taken: "prefix",
  ticket_prefix_invalid: "prefix",
};
// The service's `loc` for the project's own fields (contracts/api.md, as built).
const PROJECT_LOC: Record<string, ProjectField> = { name: "name", root: "root", "tickets.prefix": "prefix" };
// The agents' own rules (FR-012): a refusal of one goes back to the review step.
const AGENT_CODES = new Set([
  "member_name_reserved",
  "member_names_not_unique",
  "member_paths_not_unique",
  "start_command_bypass",
  "start_command_names_not_unique",
  "start_command_name_reserved",
  "bypass_permissions_not_supported",
]);

export type Route =
  | { to: "project"; field: ProjectField }
  | { to: "review"; agent: AgentDraft | null; field: string | null }
  | { to: "agents"; why: "outside" }
  | { to: "agents"; why: "gone"; agent: AgentDraft; path: string }
  | { to: "here" };

/** Where a refusal of Create is fixed: a project field, one agent's settings (named, with the
 *  field the service named), the agents step (a folder outside the scan folders, or an agent's
 *  folder gone), or the Create step itself. */
export function routeRefusal(code: string, params: Record<string, unknown>, draft: WizardDraft): Route {
  const str = (v: unknown): string | null => (typeof v === "string" && v !== "" ? v : null);
  const member = str(params.member);
  const loc = str(params.loc);
  const byName = member === null ? undefined : draft.agents.find((a) => a.name === member);
  const field = PROJECT_FIELD[code];
  if (field) return { to: "project", field };
  if (code === "outside_scan_folders") return { to: "agents", why: "outside" };
  if (code === "path_changed") {
    const path = str(params.path);
    const agent = byName ?? (path === null ? undefined : draft.agents.find((a) => a.path === path));
    if (agent) return { to: "agents", why: "gone", agent, path: path ?? agent.path };
    if (path !== null && path === draft.project.root) return { to: "project", field: "root" };
    return { to: "here" };
  }
  if (loc !== null && PROJECT_LOC[loc]) return { to: "project", field: PROJECT_LOC[loc] };
  const at = loc?.match(/^members\.(\d+)(?:\.([a-z_]+))?/);
  if (at || member !== null || AGENT_CODES.has(code)) {
    const agent = byName ?? (at ? draft.agents[Number(at[1])] : undefined) ?? null;
    return { to: "review", agent, field: at?.[2] ?? null };
  }
  return { to: "here" };
}

// --- the values each catalogue key family is built from (checked in tests/unit/wizard.test.ts) --

const all = <K extends string>(r: Record<K, 1>): K[] => Object.keys(r) as K[];
type Entry = ScanResult["entries"][number]["state"];
type BrowseState = Browse["entries"][number]["state"];
export const KEY_VALUES = {
  "wizard.step": [...STEPS],
  "wizard.readiness.result": all<ReadinessResult>({ found: 1, too_old: 1, missing: 1, unknown: 1 }),
  "wizard.readiness.mode": [...all<NonNullable<ReadinessCheck["mode"]>>({ loopback: 1, private: 1, addresses: 1 }), "unknown"],
  "wizard.readiness.group": ["board", "agents"],
  "wizard.readiness.from": ["settings", "service"],
  "wizard.scan.stopped": all<NonNullable<ScanResult["bound"]>>({ depth: 1, count: 1, time: 1 }),
  "wizard.scan.entry": all<Entry>({ refused: 1, missing: 1 }),
  "folder_picker.state": all<Exclude<BrowseState, "present">>({ refused: 1, unreadable: 1 }),
  inherited_kind: all<InheritedFile["kind"]>({ claude_md: 1, claude_local_md: 1, agents_md: 1, rules: 1, import: 1 }),
  "agent_editor.why": ["import", "user_rules", "other"],
  "agent_editor.effect": all<InheritedFile["effects"][number]>({ hides_member_agents_md: 1, fallback_only: 1 }),
  folder_signal: all<FolderSignal>({ git: 1, claude_md: 1, agents_md: 1, claude_dir: 1, specify: 1 }),
  "overlap.kind": [...OVERLAP_KINDS],
  "settings_project.change_key": [
    "member_add",
    "member_rename",
    "member_archive",
    "member_restore",
    "member_remove",
    "member_relocate",
    "member_edit",
    "lead_folder",
    "lead_inherit",
    "lead_enabled",
    "lead_model",
    "lead_remote_control",
    "project_create",
    "project_archive",
    "project_restore",
    "project_remove",
    "scan_folder_add",
    "scan_folder_rm",
    "tickets_prefix",
  ],
  "settings_project.change_source": ["board", "cli", "unknown"],
  "agents.folder_state": all<FolderState>({ present: 1, missing: 1, unreadable: 1, refused: 1 }),
  "agents.seen_before": ["yes", "no", "unknown"],
} as const;

/** Every refusal code the wizard and the setup page may word (errors.<code>). */
export const REFUSAL_CODES: readonly string[] = [
  ...Object.keys(PROJECT_FIELD),
  ...AGENT_CODES,
  "string_pattern_mismatch",
  "string_too_long",
  "string_too_short",
  "out_of_range",
  "extra_forbidden",
  "bad_request",
  "path_not_absolute",
  "path_changed",
  "folder_unreadable",
  "rubban_folder",
  "refused_by_system",
  "refused_by_system_no_app",
  "scan_folder_unknown",
  "outside_scan_folders",
  "not_a_folder",
  "overlap_unconfirmed",
  "unsafe_location",
  "lead_folder_rubban",
  "no_agents",
  "agent_live",
  "project_live",
  "stale",
  "name_held",
  "not_found",
  "resetting",
  "forbidden",
  "csrf",
  "network",
  "setup_invalid",
  "owner_exists",
  "user_exists",
  "username_required",
  "unknown_error",
];
/** Refusal codes worded with a count (errors.<code>_<plural form>). */
export const COUNTED_CODES: readonly string[] = ["password_too_short", "throttled"];
/** `unsafe_location.reason` (contracts/api.md, as built): each has its own sentence. */
export const UNSAFE_REASONS: readonly string[] = ["location_inside_protected_tree", "unsafe_parent", "not_a_real_directory", "wrong_owner", "wrong_mode"];

/** POST /projects (contracts/api.md, as built in T018), with the overlaps the owner confirmed. */
export function requestBody(draft: WizardDraft, confirmed: readonly OverlapItem[] = []): NewProjectBody {
  const p = draft.project;
  return {
    name: p.name,
    root: p.root,
    prefix: p.prefix === "" ? null : p.prefix.toUpperCase(),
    lead: {
      enabled: p.lead_enabled,
      ...(p.lead_enabled && p.lead_folder !== null ? { folder: p.lead_folder, inherit: [...p.lead_inherit] } : {}),
      ...(confirmed.length
        ? { overlap_confirmed: confirmed.map(({ subject, subject_path, project, agent, path }) => ({ subject, subject_path, project, agent, path })) }
        : {}),
    },
    // The lead's folder is no agent, unless the owner chose to keep both at the lead step (FR-037).
    members: draft.agents.filter((a) => !isLeadFolder(draft, a.path) || p.lead_kept.includes(a.path)).map((a) => ({
      name: a.name,
      path: a.path,
      role: a.role,
      model: a.model.trim() === "" ? null : a.model.trim(),
      start_commands: a.start_commands.map((w) => ({ name: w.name, command: w.command })),
      inherit: [...a.inherit],
      detected: [...a.detected],
    })),
    tickets: { folder_limit: p.folder_limit, lead_may_add_agents: p.lead_may_add_agents },
    remote_control: p.remote_control,
  };
}

// --- the draft on this device (FR-008) ---------------------------------------------------------

/** Per signed-in user, as lastTicket.ts keys its own. */
export const draftKey = (user: string): string => `rubban.wizard.draft.${user}`;

const str = (v: unknown): string => (typeof v === "string" ? v : "");
const bool = (v: unknown, fallback: boolean): boolean => (typeof v === "boolean" ? v : fallback);
const strings = (v: unknown): string[] => (Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : []);
const SIGNALS: readonly string[] = ["git", "claude_md", "agents_md", "claude_dir", "specify"];
const signals = (v: unknown): FolderSignal[] => strings(v).filter((s): s is FolderSignal => SIGNALS.includes(s));
const record = (v: unknown): Record<string, unknown> => (v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : {});

function candidateOf(v: unknown): Candidate | null {
  const c = record(v);
  if (!str(c.path).startsWith("/") || !str(c.name)) return null;
  const already = Array.isArray(c.already_in)
    ? c.already_in.map(record).map((a) => ({ project: str(a.project), agent: str(a.agent) })).filter((a) => a.project && a.agent)
    : [];
  return {
    path: str(c.path),
    name: str(c.name),
    signals: signals(c.signals),
    depth: typeof c.depth === "number" ? c.depth : 0,
    ...(str(c.inside) ? { inside: str(c.inside) } : {}),
    ...(already.length ? { already_in: already } : {}),
    seen_before: bool(c.seen_before, false),
  };
}

function agentOf(v: unknown): AgentDraft | null {
  const a = record(v);
  if (!str(a.path).startsWith("/")) return null;
  const windows = Array.isArray(a.start_commands)
    ? a.start_commands.map(record).map((w) => ({ name: str(w.name), command: str(w.command) }))
    : [];
  return {
    path: str(a.path),
    name: str(a.name),
    role: str(a.role),
    model: str(a.model),
    start_commands: windows,
    inherit: strings(a.inherit),
    detected: signals(a.detected),
    seen_before: typeof a.seen_before === "boolean" ? a.seen_before : null,
  };
}

/** The draft as stored: named fields only, so nothing else that reached the object (a password,
 *  a secret) is ever written (FR-008). */
export function toStored(draft: WizardDraft): string {
  const p = draft.project;
  const kept: WizardDraft = {
    v: 1,
    step: STEPS.includes(draft.step) ? draft.step : "readiness",
    found: draft.found.map(candidateOf).filter((c): c is Candidate => c !== null),
    agents: draft.agents.map(agentOf).filter((a): a is AgentDraft => a !== null),
    project: {
      name: str(p.name),
      root: str(p.root),
      prefix: str(p.prefix),
      name_set: bool(p.name_set, false),
      root_set: bool(p.root_set, false),
      prefix_set: bool(p.prefix_set, false),
      lead_enabled: bool(p.lead_enabled, true),
      lead_folder: typeof p.lead_folder === "string" && p.lead_folder.startsWith("/") ? p.lead_folder : null,
      lead_inherit: strings(p.lead_inherit),
      lead_kept: strings(p.lead_kept),
      folder_limit: typeof p.folder_limit === "number" ? p.folder_limit : FOLDER_LIMIT.default,
      lead_may_add_agents: typeof p.lead_may_add_agents === "boolean" ? p.lead_may_add_agents : null,
      remote_control: bool(p.remote_control, false),
    },
  };
  return JSON.stringify(kept);
}

/** A stored draft read back, or null when there is none or it is not one this board wrote. */
export function fromStored(text: string | null): WizardDraft | null {
  if (!text) return null;
  let raw: unknown;
  try {
    raw = JSON.parse(text);
  } catch {
    return null;
  }
  const d = record(raw);
  if (d.v !== 1) return null;
  const step = STEPS.find((s) => s === d.step) ?? "readiness";
  const base = emptyDraft();
  const p = record(d.project);
  return JSON.parse(
    toStored({
      v: 1,
      step,
      found: Array.isArray(d.found) ? (d.found as Candidate[]) : [],
      agents: Array.isArray(d.agents) ? (d.agents as AgentDraft[]) : [],
      project: { ...base.project, ...(p as Partial<ProjectDraft>) },
    }),
  ) as WizardDraft;
}

export function loadDraft(user: string, storage: Storage | null = safeStorage()): WizardDraft | null {
  try {
    return fromStored(storage?.getItem(draftKey(user)) ?? null);
  } catch {
    return null; // storage unavailable: start afresh
  }
}

export function saveDraft(user: string, draft: WizardDraft, storage: Storage | null = safeStorage()): void {
  try {
    storage?.setItem(draftKey(user), toStored(draft));
  } catch {
    // kept for this page only
  }
}

export function clearDraft(user: string, storage: Storage | null = safeStorage()): void {
  try {
    storage?.removeItem(draftKey(user));
  } catch {
    // nothing to forget
  }
}

function safeStorage(): Storage | null {
  try {
    return window.localStorage;
  } catch {
    return null; // a browser that refuses storage
  }
}
