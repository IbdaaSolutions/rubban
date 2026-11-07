import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import type { CardData, RosterState, TicketDetail, TicketItem } from "../api";
import { displayState, type Shown } from "../components/displayState";
import { Icon } from "../components/Icon";
import { LockMark } from "../components/LockMark";
import { Ltr } from "../components/Ltr";
import { countOptions, formatCount } from "../components/numbers";
import { AccountMenu } from "./Account";
import { AgentRow } from "./AgentRow";
import { PaletteButton } from "./CommandPalette";
import { inTicket, NeedsPinned, permissionKeys, runningIn, useOpenTickets } from "./LeftPane";
import { cardFor, ROOM, shownFor, useLive } from "./live";
import { NewConversationDialog } from "./NewConversation";
import { useNeedsYouCount } from "./needsCount";
import { ProjectState } from "./Home";
import { entryId, isCardItem, kindKey, queueOf, type QueueEntry } from "./Queue";
import { rosterHref, rosterShown, useAddAgent } from "./Roster";
import { historyHref, href, itemHref, openProjectHref, threadHref, ticketHref, type Route } from "./router";
import { groupBySpace, inFilter, NO_SPACE, shownFilter, useSpaceFilter, useSpaces } from "./spaceList";
import { SpaceName } from "./Spaces";
import { agentStateKey, otherMembers, rosterOrder, threadOf, ticketCard } from "./tickets";
import { setDrawerOpen, sidebarCollapsed } from "./viewPrefs";

// 016 FR-025 to FR-031: the one permanent column (a drawer on a phone). Its head and Overview, then
// what needs you across every project, while anything does; spaces and projects; the agents of the project shown,
// the lead first and the open conversation's agents under it; a small foot. Every row says shape,
// word and age at rest, and its state opens source and age (AgentRow, StatePress). Offline nothing
// is counted, and the board says so (Banners and the Overview row): what was last known is not current (V).

/** The press that opens the sidebar where it is not on screen, with what needs you as its badge. */
export function SidebarButton({ drawer }: { drawer: boolean }) {
  const { t, i18n } = useTranslation();
  const count = useNeedsYouCount() ?? 0;
  return (
    <button
      type="button"
      className="button button-quiet icon-button sidebar-open touch-target"
      aria-label={t("sidebar.open")}
      aria-haspopup={drawer ? "dialog" : undefined}
      onClick={() => (drawer ? setDrawerOpen(true) : sidebarCollapsed.set(false))}
    >
      <Icon name="rail" size={20} />
      {count > 0 && (
        <>
          <span className="count count-attention sidebar-badge" aria-hidden="true">
            {formatCount(count, i18n.language)}
          </span>
          <span className="visually-hidden">{t("header.needs_you", countOptions(count, i18n.language))}</span>
        </>
      )}
    </button>
  );
}

export function Sidebar({
  route,
  ticket,
  selected,
  drawer = false,
}: {
  route: Route;
  /** The conversation the address names, once it is here. */
  ticket: TicketDetail | null;
  /** The thread open in the main area, if any. */
  selected: string | null;
  drawer?: boolean;
}) {
  const { t } = useTranslation();
  const { project } = useLive();
  const conversations = useOpenTickets(project);
  const inHistory = route.name === "history" || route.name === "conversation";
  // History has its own row: an agent's history filter is not that agent's session being open.
  const openThread = inHistory ? null : selected;
  return (
    <nav className="sidebar" aria-label={t("sidebar.label")}>
      <div className="sidebar-head">
        <a className="wordmark sidebar-home touch-target" href="/">
          {t("app.name")}
        </a>
        <span className="sidebar-head-end">
          <PaletteButton />
          <button
            type="button"
            className="button button-quiet icon-button touch-target"
            aria-label={t(drawer ? "sidebar.close" : "sidebar.collapse")}
            title={t(drawer ? "sidebar.close" : "sidebar.collapse")}
            onClick={() => (drawer ? setDrawerOpen(false) : sidebarCollapsed.set(true))}
          >
            <Icon name={drawer ? "close" : "rail"} size={18} />
          </button>
        </span>
      </div>
      <div className="sidebar-top">
        <a className="side-foot-link touch-target" href="/" aria-current={route.name === "home" || route.name === "queue" ? "page" : undefined}>
          <Icon name="home" size={18} />
          <span>{t("sidebar.overview")}</span>
          <ConnectionMark />
        </a>
      </div>
      <div className="sidebar-scroll">
        <NeedsGroup />
        <Projects />
        <Conversations
          open={conversations}
          ticket={ticket}
          selected={openThread}
          inHistory={inHistory}
        />
        <Agents ticket={ticket} selected={openThread} open={listedConversations(conversations.items, ticket?.id ?? null)} />
      </div>
      <div className="sidebar-foot">
        <AccountMenu route={route} />
      </div>
    </nav>
  );
}

/** The connection, quietly: a filled mark while it holds, with the word on hover and in the menu;
 *  lost, the word itself (and the banner, loud). */
function ConnectionMark() {
  const { t } = useTranslation();
  const { online } = useLive();
  return online ? (
    <span className="connection-mark" title={t("footer.connected")}>
      <Icon name="check_passing" size={14} />
      <span className="visually-hidden">{t("footer.connected")}</span>
    </span>
  ) : (
    <span className="connection-lost" role="status">
      <Icon name="check_failing" size={14} />
      <span>{t("header.reconnecting")}</span>
    </span>
  );
}

/** A queue entry's state, on the service's clock from when it was observed. */
function entryShown(e: QueueEntry): Shown {
  if (e.kind === "agent_request") return { state: "waiting_on_me", source: "rubban", ageSeconds: null, at: e.item.requested_at, reason: null };
  const { item } = e;
  const shown = displayState({ lane: item.lane, reason: item.reason, error: item.error ?? false, source: item.source ?? null, rate_limit_resets_at: item.rate_limit_resets_at ?? null }, null);
  return { ...shown, ageSeconds: null, at: item.observed_at ?? null };
}

/** FR-029: first in the sidebar, across projects, and absent when empty. A row opens over the page;
 *  the full card is there and over its session, never here. */
function NeedsGroup() {
  const { t } = useTranslation();
  const { projects, project, online } = useLive();
  if (!online || projects === null) return null;
  const entries = queueOf(projects);
  const waiting = permissionKeys(entries.flatMap((e) => (isCardItem(e.item) ? [e.item] : [])));
  const name = (e: QueueEntry) =>
    e.kind === "agent_request" ? t("queue.title.agent_request", { agent: e.item.agent }) : e.item.kind === "lead_session" ? t("room.lead") : e.item.name;
  return (
    <NeedsPinned count={entries.length} waiting={waiting}>
      {entries.map((e) => (
        <AgentRow
          key={`${e.project}\u0000${entryId(e)}`}
          name={e.kind !== "agent_request" && e.item.kind !== "lead_session" ? <Ltr value={name(e)} /> : name(e)}
          fullName={name(e)}
          href={itemHref(entryId(e))}
          shown={entryShown(e)}
          word={e.kind === "agent_request" || e.kind === "reply" || e.kind === "unknown" ? t(kindKey(e.kind)) : undefined}
          marks={e.kind !== "agent_request" ? <LockMark lock={e.item.session_lock ?? null} /> : undefined}
          note={e.project !== project ? <Ltr value={e.project} /> : undefined}
        />
      ))}
    </NeedsPinned>
  );
}

/** A project's letter takes one of six colours, by its name: only to tell projects apart. */
const hueOf = (name: string) => [...name].reduce((sum, c) => sum + c.charCodeAt(0), 0) % 6;

/** Spaces and projects: what the project switcher held. Offline it counts nothing. */
function Projects() {
  const { t, i18n } = useTranslation();
  const { projects, project, online } = useLive();
  const spaces = useSpaces();
  const [chosen, choose] = useSpaceFilter();
  if (!projects || projects.length === 0) return null;
  const filter = shownFilter(chosen, spaces);
  const groups = groupBySpace(
    projects.filter((p) => inFilter(p, filter, spaces)),
    spaces,
  );
  const grouped = groups.some((g) => g.name !== null);
  return (
    <section className="side-section" aria-labelledby="side-spaces">
      <h2 className="side-heading" id="side-spaces">
        <span>{t("sidebar.spaces")}</span>
      </h2>
      {filter !== "" && (
        <button type="button" className="button button-quiet side-filter touch-target" onClick={() => choose("")}>
          {filter === NO_SPACE ? t("spaces.showing_none") : t("spaces.showing", { space: spaces?.spaces.find((s) => s.name === filter)?.title || filter })}
        </button>
      )}
      {groups.map((g) => (
        <div key={g.name ?? ":none"} className="side-space">
          {grouped && (
            <span className="side-space-title" id={`side-space-${g.name ?? ":none"}`}>
              <SpaceName name={g.name} spaces={spaces} />
            </span>
          )}
          <ul className="side-rows" aria-labelledby={grouped ? `side-space-${g.name ?? ":none"}` : undefined}>
            {g.projects.map((p) => (
              <li key={p.project} className={`side-row side-project${p.project === project ? " is-selected" : ""}`}>
                <a className="side-link touch-target" href={openProjectHref(p.project)} aria-current={p.project === project ? "page" : undefined} title={p.project}>
                  <span className="side-letter" data-hue={hueOf(p.project)} aria-hidden="true">
                    {p.project.slice(0, 1).toUpperCase()}
                  </span>
                  <span className="visually-hidden">
                    <ProjectState state={p.state} compact />
                  </span>
                  <span className="side-name">
                    <Ltr value={p.project} />
                  </span>
                  {online && p.needs_you > 0 && (
                    <span className="side-count" title={t("header.needs_you", countOptions(p.needs_you, i18n.language))}>
                      <span className="count count-attention" aria-hidden="true">
                        {formatCount(p.needs_you, i18n.language)}
                      </span>
                      <span className="visually-hidden">{t("header.needs_you", countOptions(p.needs_you, i18n.language))}</span>
                    </span>
                  )}
                </a>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </section>
  );
}

/** How many open conversations the sidebar lists; the rest are on the conversations page. */
const CONVERSATIONS_SHOWN = 6;

/** Those the sidebar lists: the first few, and always the one open now. */
function listedConversations(items: TicketItem[] | null, current: string | null): TicketItem[] {
  const first = (items ?? []).slice(0, CONVERSATIONS_SHOWN);
  const chosen = items?.find((c) => c.id === current);
  return chosen && !first.includes(chosen) ? [...first.slice(0, -1), chosen] : first;
}

/** The open conversations: one lead managing its agents is what the board is for, so they stay in
 *  sight (the maintainer, 2026-11-04). The one open now is always listed. Offline nothing is counted. */
function Conversations({
  open: { items, failed },
  ticket,
  selected,
  inHistory,
}: {
  open: { items: TicketItem[] | null; failed: boolean };
  ticket: TicketDetail | null;
  selected: string | null;
  /** The main area shows history, or a past conversation from it: the left pane says so. */
  inHistory: boolean;
}) {
  const { t, i18n } = useTranslation();
  const { project, projects, workspace, online, cards } = useLive();
  const [starting, setStarting] = useState(false);
  const current = ticket?.id ?? null;
  if (!project || !workspace?.workspace) return null;
  const needs = (projects?.find((p) => p.project === project)?.needs_you_items ?? []).map((i) => i.ref ?? null);
  const open = items ?? [];
  const shown = listedConversations(items, current);
  const members = (workspace.members ?? []).map((m) => m.name);
  const keyed = new Set<string>();
  // A session open with no conversation in the address: one row says so, where it runs first.
  const holding = current ?? (selected === null ? undefined : shown.find((c) => runningIn([c], selected).length > 0)?.id);
  return (
    <section className="side-section" aria-labelledby="side-conversations">
      <h2 className="side-heading" id="side-conversations">
        <span>{t("nav.threads")}</span>
        {items !== null && (
          <span className="side-heading-count" aria-hidden="true">
            {formatCount(open.length, i18n.language)}
          </span>
        )}
        <span className="side-heading-end">
          <button
            type="button"
            className="button button-quiet icon-button side-heading-action touch-target"
            aria-label={t("new.open")}
            title={t("new.open")}
            onClick={() => setStarting(true)}
          >
            <Icon name="new" size={16} />
          </button>
        </span>
      </h2>
      {items === null ? (
        failed && <p className="side-empty">{t("pane.not_loaded")}</p>
      ) : open.length === 0 ? (
        <p className="side-empty">{t("pane.none_open")}</p>
      ) : (
        <ul className="side-rows">
          {shown.map((c) => {
            // Someone running here is listed here and not under Agents, so the key comes with them.
            const keyOf = (thread: string, state: RosterState) => {
              if ((state !== "running" && state !== "starting") || keyed.has(thread)) return undefined;
              keyed.add(thread);
              return agentShortcut(members, thread);
            };
            const waiting = online ? needs.filter((r) => inTicket(r, c)).length : 0;
            const here = c.id === current;
            // The open one's own record is the freshest; the list follows close behind.
            const held = here && ticket ? ticket : c;
            return (
              <li key={c.id} className={`side-conversation-group${here ? " is-current" : ""}`}>
                <div className={`side-row side-conversation${here && selected === null ? " is-selected" : ""}`}>
                <a className="side-link touch-target" href={ticketHref(project, c.ref, null, null)} aria-current={here ? "page" : undefined} title={c.title || t("history.untitled")}>
                  <span className="ticket-ref">
                    <Ltr value={c.ref} />
                  </span>
                  <span className="side-conversation-title" dir="auto">
                    {c.title || t("history.untitled")}
                  </span>
                  {waiting > 0 && (
                    <span className="side-count" title={t("pane.needs_count", countOptions(waiting, i18n.language))}>
                      <span className="count count-attention" aria-hidden="true">
                        {formatCount(waiting, i18n.language)}
                      </span>
                      <span className="visually-hidden">{t("pane.needs_count", countOptions(waiting, i18n.language))}</span>
                    </span>
                  )}
                </a>
                </div>
                <ul className="side-rows" aria-label={t("roster.heading")}>
                  {rosterOrder(held).map((a) => {
                    const thread = threadOf(a.agent);
                    const card = ticketCard(cards, a);
                    const name = a.agent === "" ? t("room.lead") : a.agent;
                    return (
                      <AgentRow
                        key={thread}
                        name={a.agent === "" ? name : <Ltr value={name} />}
                        fullName={name}
                        href={rosterHref(held, thread)}
                        shown={rosterShown(a, card)}
                        word={card ? undefined : t(agentStateKey(a))}
                        selected={selected === thread && c.id === holding}
                        sub
                        shortcut={keyOf(thread, a.state)}
                        marks={<LockMark lock={card?.session_lock ?? null} />}
                      />
                    );
                  })}
                </ul>
              </li>
            );
          })}
        </ul>
      )}
      {open.length > shown.length && (
        <p className="roster-toggle">
          <a className="button button-quiet touch-target" href={href({ name: "list", project, pane: "conversations" })}>
            {t("pane.open_conversations")}
          </a>
        </p>
      )}
      <div className={`side-row side-all${inHistory ? " is-selected" : ""}`}>
        <a className="side-link side-history touch-target" href={historyHref(project, null)} aria-current={inHistory ? "page" : undefined}>
          <Icon name="history" size={16} />
          <span className="side-name">{t("history.title_all")}</span>
        </a>
      </div>
      {starting && <NewConversationDialog project={project} thread={ROOM} onClose={() => setStarting(false)} />}
    </section>
  );
}

/** Every agent not running in a conversation listed above (those are under it), each with the
 *  conversations it runs in. Alt/Option+0 opens the Lead, +1 to 9 the agents in order (FR-016). Rows
 *  never move when a state changes; a filter is the deck's. */
/** The key that reaches an agent's row: Alt+0 the lead, Alt+1 to Alt+9 the agents in config order. */
const agentShortcut = (members: readonly string[], thread: string) => {
  const index = members.indexOf(thread);
  return thread === ROOM ? "Alt+0" : index >= 0 && index < 9 ? `Alt+${index + 1}` : undefined;
};

export function Agents({ ticket, selected, open = null }: { ticket: TicketDetail | null; selected: string | null; open?: TicketItem[] | null }) {
  const { t, i18n } = useTranslation();
  const { cards, workspace, project } = useLive();
  const [showAdd, setShowAdd] = useState(false);
  const adding = useAddAgent(ticket);
  if (!project || !workspace?.workspace) return null;
  const members = (workspace.members ?? []).map((m) => m.name);
  const shortcut = (thread: string) => agentShortcut(members, thread);
  const plain = (thread: string, extra?: ReactNode) => {
    const card: CardData | null = cardFor(cards, thread);
    const name = thread === ROOM ? t("room.lead") : thread;
    return (
      <AgentRow
        key={thread}
        name={thread === ROOM ? name : <Ltr value={name} />}
        fullName={name}
        href={threadHref(project, thread)}
        shown={shownFor(cards, workspace, thread)}
        selected={selected === thread}
        shortcut={shortcut(thread)}
        marks={<LockMark lock={card?.session_lock ?? null} />}
        extra={extra}
      />
    );
  };
  const roster = ticket ? rosterOrder(ticket) : [];
  const lead = roster.find((a) => a.agent === "");
  // Who runs in an open conversation is listed under it, with that session's state: a second row
  // here would show another session's state beside it.
  const elsewhere = (thread: string) => runningIn(open, thread).length > 0;
  // Asking to add one to this conversation shows them all: a busy agent can still be added (FR-020).
  const others = (ticket ? otherMembers(members, ticket) : members).filter((m) => (ticket && showAdd) || !elsewhere(m));
  const leadRow = (workspace.lead?.enabled !== false || lead !== undefined) && !lead && !elsewhere(ROOM);
  return (
    <section className="side-section" aria-labelledby="side-agents">
      <h2 className="side-heading" id="side-agents">
        <span>{t("nav.agents")}</span>
        <span className="side-heading-count" aria-hidden="true">
          {formatCount(others.length + (leadRow ? 1 : 0), i18n.language)}
        </span>
      </h2>
      <ul className="side-rows">
        {leadRow && plain(ROOM)}
        {others.map((m) =>
          plain(
            m,
            ticket && showAdd ? (
              <button
                type="button"
                className="button side-add touch-target"
                aria-label={t("roster.add_label", { name: m })}
                disabled={adding.busy !== null}
                aria-busy={adding.busy === m}
                onClick={() => void adding.add(m)}
              >
                <Icon name="new" size={16} />
                <span>{t("roster.add")}</span>
              </button>
            ) : undefined,
          ),
        )}
      </ul>
      {ticket && others.length > 0 && (
        <p className="roster-toggle">
          <button type="button" className="button button-quiet touch-target" aria-pressed={showAdd} onClick={() => setShowAdd((v) => !v)}>
            {t("roster.show_all")}
          </button>
        </p>
      )}
      {adding.result && (
        <p className={adding.result.ok ? "roster-result" : "roster-result is-refused"} role={adding.result.ok ? "status" : "alert"}>
          {adding.result.text}
        </p>
      )}
      {adding.dialog}
    </section>
  );
}
