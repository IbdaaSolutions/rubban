import { OUTCOME_VALUES, type CardData, type RosterAgent, type RosterState, type TicketItem, type TicketOutcome } from "../api";
import type { DisplayState } from "../components/displayState";

// 011: tickets, called "conversations" on the board and always shown with their reference
// (HA-3); each agent's part is a thread. Pure helpers only: what a typed reference names, the
// order of the roster, and the words and glyph a roster state is shown with.

/** The lead's thread in the live feed and in addresses; members' threads are their names. */
export const ROOM = "room";

/** The live thread name of a roster agent ("" is the lead). */
export const threadOf = (agent: string): string => (agent === "" ? ROOM : agent);
/** The roster agent of a live thread name. */
export const agentOf = (thread: string): string => (thread === ROOM ? "" : thread);

export interface RefQuery {
  prefix: string | null; // upper case; null: a bare number, within the current project
  number: number;
  thread: string | null; // the thread suffix ("site", "site-2", "lead-2"); null: the ticket
}

// As the service reads one (src/rubban/store/tickets.py _REF): a thread suffix is lower case
// and needs a prefix, so "1083-api" is not a reference.
const REF = /^(?:([A-Za-z]{1,6})-)?([0-9]{1,9})(?:-([a-z0-9][a-z0-9-]{0,40}))?$/;

/** `1083`, `ha-3`, `HA-3-site`, `HA-3-site-2`; null for anything else. */
export function parseRef(text: string): RefQuery | null {
  const m = REF.exec(text.trim());
  if (!m || (m[3] !== undefined && m[1] === undefined)) return null;
  return { prefix: m[1] ? m[1].toUpperCase() : null, number: Number(m[2]), thread: m[3] ?? null };
}

/** Whether an agent still takes part (a removed one keeps its records, not its row). */
export const active = (a: RosterAgent): boolean => a.removed_at === null && a.state !== "removed";

/** The roster as the left pane lists it: the agent the ticket started on first, then in the
 *  order they joined (FR-011). Removed agents are left out. */
export function rosterOrder(ticket: Pick<TicketItem, "roster" | "started_agent">): RosterAgent[] {
  return ticket.roster
    .filter(active)
    .map((a, i) => ({ a, i }))
    .sort((x, y) => {
      const first = Number(y.a.agent === ticket.started_agent) - Number(x.a.agent === ticket.started_agent);
      if (first !== 0) return first;
      if (x.a.added_at !== y.a.added_at) return x.a.added_at < y.a.added_at ? -1 : 1;
      return x.i - y.i; // as the service listed them
    })
    .map(({ a }) => a);
}

/** Configured members not taking part, in workspace order: "Show all agents" lists them after. */
export function otherMembers(members: readonly string[], ticket: Pick<TicketItem, "roster">): string[] {
  const taking = new Set(ticket.roster.filter(active).map((a) => a.agent));
  return members.filter((m) => !taking.has(m));
}

/** The roster row of a live thread name, while it takes part. */
export function rosterAgent(ticket: Pick<TicketItem, "roster"> | null, thread: string): RosterAgent | null {
  const agent = agentOf(thread);
  return ticket?.roster.find((a) => a.agent === agent && active(a)) ?? null;
}

/** The session behind a roster agent: only the launch running for this ticket, never the same
 *  member's session in another one (FR-016). */
export function ticketCard(cards: CardData[] | null, agent: RosterAgent | null): CardData | null {
  if (!cards || !agent?.card) return null;
  return cards.find((c) => c.id === agent.card) ?? null;
}

const STATE_KEYS: Record<RosterState, string> = {
  running: "roster.state.running",
  starting: "roster.state.starting",
  stopped: "roster.state.stopped",
  not_started: "roster.state.not_started",
  busy_elsewhere: "roster.state.busy_elsewhere",
  removed: "roster.state.removed",
};

// The lead's own words: in Arabic its state agrees with الجلسة القائدة (feminine), a member's
// with the agent (masculine). Written out, so the catalogue check sees each key in use.
const LEAD_STATE_KEYS: Record<RosterState, string> = {
  running: "roster.state.running_lead",
  starting: "roster.state.starting_lead",
  stopped: "roster.state.stopped_lead",
  not_started: "roster.state.not_started_lead",
  busy_elsewhere: "roster.state.busy_elsewhere_lead",
  removed: "roster.state.removed_lead",
};

/** The catalogue key of a roster agent's state in this ticket; one the board does not know yet
 *  reads as unknown, never as another state. */
export function agentStateKey(agent: Pick<RosterAgent, "state"> & Partial<Pick<RosterAgent, "agent">>): string {
  const lead = agent.agent === "";
  return (lead ? LEAD_STATE_KEYS : STATE_KEYS)[agent.state] ?? (lead ? "roster.state.unknown_lead" : "roster.state.unknown");
}

// Sentences that name an agent and agree with it, worded for the Lead apart (in Arabic
// القائدة is feminine). Written out, so the catalogue check sees each key in use. The others
// that name an agent never name the Lead: the service adds only members (an empty agent is a
// bad request), a lead's request asks for a configured member, and the Lead is never busy in
// another conversation (busy_elsewhere, run alongside), so only a full folder (folder_held:
// the busy choice's title and holders) and where it runs now (the Lead runs in several
// conversations at once) can be about it; a roster row's Remove is never offered for it.
const LEAD_SENTENCE_KEYS = {
  "choice.title": "choice.title_lead",
  "choice.holders": "choice.holders_lead",
  "roster.busy_in": "roster.busy_in_lead",
} as const;

/** The catalogue key of a sentence about `agent` ("" is the Lead), in the words that agree with it. */
export function aboutKey(key: keyof typeof LEAD_SENTENCE_KEYS, agent: string): string {
  return agent === "" ? LEAD_SENTENCE_KEYS[key] : key;
}

/** The glyph and colour class a roster state is drawn with, always beside its word (XII). */
export function agentGlyph(agent: Pick<RosterAgent, "state">): DisplayState {
  if (agent.state === "starting") return "starting";
  if (agent.state === "stopped") return "stopped";
  // Running with no card here: nothing observed to draw it by, so neither idle nor working.
  if (agent.state === "running") return "unknown";
  if (agent.state in STATE_KEYS) return "offline";
  return "unknown";
}

/** Where a ticket's title came from (FR-035). */
export function titleSourceKey(source: string): string {
  return source === "user" || source === "session" || source === "first_message" || source === "migrated"
    ? `roster.title_source.${source}`
    : "roster.title_source.unknown";
}

/** The device's memory of the ticket this user had open in a project (FR-011a). */
export const lastTicketKey = (user: string, project: string): string => `rubban.ticket.last.${user}.${project}`;

/** Which ticket opening a project shows: the one remembered, when it still exists in this
 *  project; else the most recently active open one; else none (a new conversation on the Lead). */
export function openingTicket(
  remembered: Pick<TicketItem, "id" | "project"> | null,
  project: string,
  recent: readonly Pick<TicketItem, "id" | "project" | "last_activity_at" | "state">[],
): string | null {
  if (remembered && remembered.project === project) return remembered.id;
  const open = recent.filter((t) => t.project === project && t.state === "open");
  const newest = [...open].sort((a, b) => (a.last_activity_at < b.last_activity_at ? 1 : a.last_activity_at > b.last_activity_at ? -1 : 0))[0];
  return newest?.id ?? null;
}

/** 013: an outcome's words (FR-004): `inactive` with the period it used, a value the board does
 *  not know as not known (never a guess). Returns the key and its values for t(). */
export function outcomeKey(outcome: { value: string; days?: number | null }): [string, Record<string, unknown>] {
  const value = outcome.value;
  if (value === "inactive" && typeof outcome.days === "number") return ["outcome.inactive_days", { count: outcome.days }];
  return (OUTCOME_VALUES as readonly string[]).includes(value) ? [`outcome.value.${value}`, {}] : ["outcome.value.unknown", {}];
}

/** 013: where a recorded outcome came from (Constitution V). */
export function outcomeSourceKey(outcome: Pick<TicketOutcome, "source" | "suggested">): string {
  if (outcome.suggested) return "outcome.source.suggested";
  return ["board", "cli", "rubban", "migrated"].includes(outcome.source) ? `outcome.source.${outcome.source}` : "outcome.source.unknown";
}
