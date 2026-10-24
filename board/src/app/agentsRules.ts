import type { AgentChanges, AgentSettings, FolderObservation, LiveThread, OverlapItem, SettingsChange } from "../api";
import type { AgentDraft } from "./wizardRules";

// The Agents page's rules (012 US3, US5, FR-013 to FR-018a), pure so they are tested on their own
// (tests/unit/wizard.test.ts). Nothing here is user-visible text: the page words every value
// through the catalogue.

/** An agent's saved settings as the editor shapes them (the wizard's AgentEditor, plan note 8). */
export function draftOf(a: AgentSettings): AgentDraft {
  return {
    path: a.path,
    name: a.name,
    role: a.role,
    model: a.model ?? "",
    start_commands: a.start_commands.map((w) => ({ ...w })),
    inherit: [...a.inherit],
    detected: [...(a.detected ?? a.observation?.signals ?? [])],
    seen_before: seenBefore(a.observation) === "unknown" ? null : seenBefore(a.observation) === "yes",
  };
}

const sameList = <T,>(a: readonly T[], b: readonly T[]) => a.length === b.length && a.every((x, i) => x === b[i]);

/** Only what the owner changed: an unchanged field is never sent (a rename is refused while the
 *  agent runs, so an edit of its role must not carry its name). */
export function changesOf(before: AgentSettings, after: AgentDraft): AgentChanges {
  const out: AgentChanges = {};
  if (after.name !== before.name) out.name = after.name;
  if (after.role !== before.role) out.role = after.role;
  const model = after.model.trim() === "" ? null : after.model.trim();
  if (model !== (before.model ?? null)) out.model = model;
  const windows = after.start_commands.map((w) => `${w.name}\u0000${w.command}`);
  if (!sameList(windows, before.start_commands.map((w) => `${w.name}\u0000${w.command}`)))
    out.start_commands = after.start_commands.map((w) => ({ name: w.name, command: w.command }));
  if (!sameList([...after.inherit].sort(), [...before.inherit].sort())) out.inherit = [...after.inherit];
  return out;
}

/** The settings Edit adds beyond the editor's own (brief, separate copies, Remote Control). */
export function optionsOf(a: AgentSettings): { brief: boolean; worktrees: boolean; remote_control: boolean | null } {
  return { brief: a.brief, worktrees: a.worktrees, remote_control: a.remote_control ?? null };
}

/** Only the options the owner changed, as editAgent takes them. */
export function optionChanges(before: AgentSettings, after: { brief: boolean; worktrees: boolean; remote_control: boolean | null }): AgentChanges {
  const out: AgentChanges = {};
  if (after.brief !== before.brief) out.brief = after.brief;
  if (after.worktrees !== before.worktrees) out.worktrees = after.worktrees;
  if (after.remote_control !== (before.remote_control ?? null)) out.remote_control = after.remote_control;
  return out;
}

/** What a 409 agent_live names (FR-014): the running threads (each can be stopped from the
 *  refusal), side windows, pending requests to bring it in, and a start in progress. The service's
 *  lists may hold objects or plain names; anything unreadable is counted, never dropped. */
export function liveRefusal(params: Record<string, unknown>): { threads: LiveThread[]; side_windows: string[]; requests: number; starting: boolean } {
  const list = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);
  const threads = list(params.threads).flatMap((t): LiveThread[] => {
    if (typeof t === "string") return [{ conversation: t, ref: null }];
    if (t && typeof t === "object" && typeof (t as { conversation?: unknown }).conversation === "string") {
      const o = t as { conversation: string; ref?: unknown };
      return [{ conversation: o.conversation, ref: typeof o.ref === "string" ? o.ref : null }];
    }
    return [];
  });
  const side_windows = list(params.side_windows).map((w) =>
    typeof w === "string" ? w : w && typeof w === "object" && typeof (w as { name?: unknown }).name === "string" ? (w as { name: string }).name : "",
  ).filter(Boolean);
  const requests = typeof params.requests === "number" ? params.requests : list(params.requests).length;
  const starting = Array.isArray(params.starting) ? params.starting.length > 0 : params.starting === true || (typeof params.starting === "number" && params.starting > 0);
  return { threads, side_windows, requests, starting };
}

/** The sessions a 409 project_live names, as names (FR-022). */
export function liveSessions(params: Record<string, unknown>): string[] {
  const s = params.sessions;
  if (typeof s === "number") return Array.from({ length: s }, () => "");
  if (!Array.isArray(s)) return [];
  return s.map((x) => (typeof x === "string" ? x : x && typeof x === "object" && typeof (x as { name?: unknown }).name === "string" ? (x as { name: string }).name : ""));
}

/** The overlaps a 409 overlap_unconfirmed names (contracts/api.md, as built). */
export function overlapsOf(params: Record<string, unknown>): OverlapItem[] {
  return Array.isArray(params.overlaps) ? params.overlaps.filter((o): o is OverlapItem => !!o && typeof o === "object" && typeof (o as OverlapItem).path === "string") : [];
}

/** Whether Claude Code has run in the folder before, in the three words the board has. */
export function seenBefore(o: FolderObservation | null | undefined): "yes" | "no" | "unknown" {
  const v = o?.seen_before;
  if (v === true || v === "yes") return "yes";
  if (v === false || v === "no") return "no";
  return "unknown";
}

/** What an observation asks of the owner (FR-018): relocate a folder that is gone, decide new
 *  inherited files, refresh what was detected. Viewing never accepts anything. */
export function needs(o: FolderObservation | null | undefined): { relocate: boolean; decide: boolean; refresh: boolean } {
  return {
    relocate: o?.state === "missing" || o?.state === "unreadable",
    decide: (o?.undecided.length ?? 0) > 0,
    refresh: o?.signals_changed === true,
  };
}

/** A settings change's catalogue key (settings_project.change_key.<key with "_">). */
export const changeKey = (key: string): string => `settings_project.change_key.${key.replace(/\./g, "_")}`;

/** Where a change was made, as the catalogue words it (settings_project.change_source.<…>). */
export const changeSource = (c: SettingsChange): "board" | "cli" | "unknown" => (c.source === "board" || c.source === "cli" ? c.source : "unknown");

/** A change's value when it names something (an agent, a folder, a prefix): that name, else null. */
export function changeSubject(v: unknown): string | null {
  if (typeof v === "string") return v;
  if (v && typeof v === "object" && !Array.isArray(v)) {
    const o = v as Record<string, unknown>;
    for (const k of ["name", "member", "agent", "to", "path", "folder", "prefix"]) if (typeof o[k] === "string" && o[k] !== "") return o[k];
  }
  return null;
}
