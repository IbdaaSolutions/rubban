import { useCallback, useEffect, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { api, type NeedsYouItem, type TicketItem } from "../api";
import { Icon } from "../components/Icon";
import { Identity } from "../components/Identity";
import { StateIcon } from "../components/LaneIcon";
import { Ltr } from "../components/Ltr";
import { stateClass } from "../components/displayState";
import { countOptions, formatCount } from "../components/numbers";
import { useStateText } from "../components/stateText";
import { useLive } from "./live";
import { useLiveRefresh } from "./refresh";
import { RosterBadge, rosterShown } from "./Roster";
import { ticketHref } from "./router";
import { active, agentOf, rosterOrder, threadOf, ticketCard } from "./tickets";

// 016: what the left pane's tabs held, now elsewhere: the open conversations as a page of the main
// area (the sidebar's history control), an agent's threads across them in its session details, and
// FR-018a's collapsible Needs you group at the head of the sidebar.

/** The project's open conversations, refreshed as the live feed moves (throttled). ``enabled`` false: not asked
 *  for (nor refreshed) now, what was loaded kept. */
export function useOpenTickets(project: string | null, enabled = true): { items: TicketItem[] | null; failed: boolean } {
  const [state, setState] = useState<{ project: string | null; items: TicketItem[] | null; failed: boolean }>({
    project: null,
    items: null,
    failed: false,
  });
  const load = useCallback(() => {
    if (!project || !enabled) return;
    api.tickets.list(project, "open").then(
      (r) => setState({ project, items: r.items, failed: false }),
      () => setState((s) => ({ project, items: s.project === project ? s.items : null, failed: true })),
    );
  }, [project, enabled]);
  useEffect(load, [load]);
  useLiveRefresh(load);
  return state.project === project ? { items: state.items, failed: state.failed } : { items: null, failed: false };
}

/** Which open conversation a needs-you item's thread belongs to (its ref begins with it). */
export const inTicket = (ref: string | null | undefined, ticket: Pick<TicketItem, "ref">) =>
  !!ref && (ref === ticket.ref || ref.startsWith(`${ticket.ref}-`));

/** Conversations: each open one with its reference, title, agents and what needs you there. */
export function ConversationsList({
  project,
  items,
  failed,
  current,
  phone,
}: {
  project: string;
  items: TicketItem[] | null;
  failed: boolean;
  current: string | null; // the conversation the address names
  phone: boolean;
}) {
  const { t, i18n } = useTranslation();
  const { cards, projects } = useLive();
  const needs = (projects?.find((p) => p.project === project)?.needs_you_items ?? []).map((i) => i.ref ?? null);
  if (items === null) return <p className="empty">{failed ? t("pane.not_loaded") : t("board.loading")}</p>;
  return (
    <section aria-labelledby="pane-conversations" className="pane-list">
      <h2 className="threads-heading rail-heading" id="pane-conversations">
        <Icon name="lead" size={16} />
        <span>{t("pane.open_conversations")}</span>
        <span className="count">{formatCount(items.length, i18n.language)}</span>
      </h2>
      {failed && <p className="thread-notice">{t("pane.not_refreshed")}</p>}
      {items.length === 0 ? (
        <p className="empty">{t("pane.none_open")}</p>
      ) : (
        <ul className="thread-rows">
          {items.map((c) => {
            const waiting = needs.filter((r) => inTicket(r, c)).length;
            const agents = rosterOrder(c);
            return (
              <li key={c.id}>
                <a
                  className={`thread-row conv-pick${current === c.id ? " is-selected" : ""}${waiting ? " is-attention" : ""}`}
                  href={ticketHref(project, c.ref, null, phone ? "open" : null)}
                  aria-current={current === c.id ? "page" : undefined}
                >
                  <span className="thread-row-main">
                    <span className="thread-row-top">
                      <span className="ticket-ref">
                        <Ltr value={c.ref} />
                      </span>
                      <strong className="thread-row-name conv-pick-title" dir="auto">
                        {c.title || t("history.untitled")}
                      </strong>
                      {waiting > 0 && (
                        <span className="pane-needs">
                          <Icon name="flag" size={14} />
                          <span>{t("pane.needs_count", countOptions(waiting, i18n.language))}</span>
                        </span>
                      )}
                    </span>
                    <span className="pane-chips">
                      {agents.map((a) => {
                        const shown = rosterShown(a, ticketCard(cards, a));
                        return (
                          <span key={a.agent} className="pane-chip">
                            <span className={`state ${stateClass(shown.state)}`} aria-hidden="true">
                              <StateIcon state={shown.state} />
                            </span>
                            {a.agent === "" ? t("room.lead") : <Ltr value={a.agent} />}
                            <span className="visually-hidden">
                              <RosterBadge agent={a} card={ticketCard(cards, a)} />
                            </span>
                          </span>
                        );
                      })}
                    </span>
                  </span>
                </a>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

/** Where an agent runs among the open conversations: the thread IDs of its running threads. */
export function runningIn(items: TicketItem[] | null, thread: string): string[] {
  const agent = agentOf(thread);
  return (items ?? []).flatMap((c) =>
    c.roster
      .filter((a) => a.agent === agent && active(a) && (a.state === "running" || a.state === "starting") && a.thread_id)
      .map((a) => a.thread_id as string),
  );
}

/** One agent: its threads across the open conversations. */
export function AgentThreads({
  project,
  thread,
  items,
  index,
}: {
  project: string;
  thread: string;
  items: TicketItem[] | null;
  index: number | "lead";
}) {
  const { t } = useTranslation();
  const { cards } = useLive();
  const text = useStateText();
  const agent = agentOf(thread);
  const name = agent === "" ? t("room.lead") : agent;
  const rows = (items ?? []).flatMap((c) => c.roster.filter((a) => a.agent === agent && active(a)).map((a) => ({ c, a })));
  return (
    <section aria-labelledby="pane-agent" className="pane-list">
      <h2 className="threads-heading rail-heading pane-agent-name" id="pane-agent">
        <Identity index={index} />
        <span>{agent === "" ? name : <Ltr value={name} />}</span>
      </h2>
      <p className="roster-note">{t("pane.agent_note", { name })}</p>
      <ul className="thread-rows">
        {items === null ? (
          <li className="empty">{t("board.loading")}</li>
        ) : rows.length === 0 ? (
          <li className="empty">{t("pane.agent_none", { name })}</li>
        ) : (
          rows.map(({ c, a }) => {
            const card = ticketCard(cards, a);
            const shown = rosterShown(a, card);
            return (
              <li key={c.id}>
                <a className="thread-row" href={ticketHref(project, a.thread_id ?? c.ref, a.thread_id ? null : threadOf(a.agent))}>
                  <span className={`thread-row-glyph state ${stateClass(shown.state)}`} aria-hidden="true">
                    <StateIcon state={shown.state} />
                  </span>
                  <span className="thread-row-main">
                    <span className="thread-row-top">
                      <span className="ticket-ref">
                        <Ltr value={a.thread_id ?? c.ref} />
                      </span>
                      <strong className="thread-row-name" dir="auto">
                        {c.title || t("history.untitled")}
                      </strong>
                      {shown.at !== null || card ? <span className="thread-row-age">{text.age(shown)}</span> : null}
                    </span>
                    <span className="thread-row-activity">
                      <RosterBadge agent={a} card={card} />
                    </span>
                  </span>
                </a>
              </li>
            );
          })
        )}
      </ul>
    </section>
  );
}

const COLLAPSE_KEY = "rubban.needs.collapsed";

/** The permission requests waiting now in a project, each by its own observation (a new request
 *  is a new key, the same one is the same key after a reload); null until the summary is in. */
export function permissionKeys(items: readonly NeedsYouItem[] | null): string[] | null {
  if (items === null) return null;
  return items.filter((i) => i.lane === "waiting_on_me").map((i) => `${i.card}:${i.observed_at ?? ""}`);
}

function readCollapsed(): string[] | null {
  try {
    const raw = localStorage.getItem(COLLAPSE_KEY);
    const v: unknown = raw ? JSON.parse(raw) : null;
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : null;
  } catch {
    return null; // storage unavailable: shown open
  }
}

function writeCollapsed(keys: string[] | null): void {
  try {
    if (keys === null) localStorage.removeItem(COLLAPSE_KEY);
    else localStorage.setItem(COLLAPSE_KEY, JSON.stringify(keys));
  } catch {
    // kept for this page only
  }
}

/** Whether Needs you is folded (FR-018a): kept on this device with the permission requests that
 *  were waiting then; one that was not opens it again. Folding waits until the requests are
 *  known (`waiting` null: the setter does nothing), so the first summary cannot reopen it. */
export function useNeedsCollapsed(waiting: string[] | null): [boolean, (on: boolean) => void] {
  const [seen, setSeen] = useState<string[] | null>(() => readCollapsed());
  // A request that was not waiting when it was folded: open again. Adjusted while rendering
  // (React's pattern for state that follows a prop: re-rendered before anything is shown);
  // the device's copy follows the state after the commit, below, never during a render.
  if (seen !== null && waiting !== null && reopens(seen, waiting)) setSeen(null);
  useEffect(() => writeCollapsed(seen), [seen]);
  const set = (on: boolean) => {
    if (waiting === null) return;
    setSeen(on ? waiting : null);
  };
  return [seen !== null && !(waiting !== null && reopens(seen, waiting)), set];
}

/** Whether folded Needs you opens again: a permission request is waiting that was not then. */
export const reopens = (seen: readonly string[], waiting: readonly string[]): boolean => waiting.some((k) => !seen.includes(k));

/** Needs you, first in the sidebar: the rows, or folded to one line with its count. */
export function NeedsPinned({ count, waiting, children }: { count: number; waiting: string[] | null; children: ReactNode }) {
  const { t, i18n } = useTranslation();
  const [collapsed, setCollapsed] = useNeedsCollapsed(waiting);
  if (count === 0) return null;
  return (
    <section aria-labelledby="needs-you" className="side-section needs-pinned">
      <h2 className="side-heading needs-head" id="needs-you">
        <button
          type="button"
          className="needs-toggle touch-target"
          aria-expanded={!collapsed}
          aria-controls="needs-rows"
          disabled={waiting === null}
          onClick={() => setCollapsed(!collapsed)}
        >
          <span>{t("nav.needs_you")}</span>
          <span className="count count-attention">{formatCount(count, i18n.language)}</span>
          <span className="visually-hidden">{t(collapsed ? "pane.needs_show" : "pane.needs_hide")}</span>
          {/* Folded points the reading way (mirrored in right-to-left), open points down. */}
          <span className="needs-chevron" aria-hidden="true">
            <Icon name={collapsed ? "forward" : "expand"} size={16} />
          </span>
        </button>
      </h2>
      {!collapsed && (
        <ul className="side-rows" id="needs-rows">
          {children}
        </ul>
      )}
    </section>
  );
}

