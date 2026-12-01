import { flushSync } from "react-dom";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import {
  appendThread,
  connectLive,
  liveOrder,
  planOf,
  type CardData,
  type ConversationItem,
  type LiveConnection,
  type LiveMessage,
  type PlanUsage,
  type ProjectSummary,
  type RoomMessage,
  type StopRecord,
  type TicketDetail,
  type ThreadMeta,
  type WorkspaceInfo,
} from "../api";
import { displayState, type Shown } from "../components/displayState";
import { useTicker } from "../components/ticker";
import { ROOM } from "./tickets";

// One live connection for the whole signed-in board (FR-088): opening a thread, the terminal or
// the users page never drops it. Threads arrive per changed thread and are merged here. The feed
// shows one project at a time (002 US3): the viewer says which with {"type":"view"}; until that
// project's own snapshot arrives nothing of another project is shown as if it were this one's.
export { ROOM }; // the lead's thread; members' threads are named after them (tickets.ts)

export interface Live {
  cards: CardData[] | null;
  workspace: WorkspaceInfo | null;
  threads: Record<string, RoomMessage[]>;
  online: boolean;
  /** Seconds since the last cards snapshot: ages come from the service clock plus this. */
  elapsed: () => number;
  /** Seconds since the last project summary arrived: how old Overview's counts are. */
  summaryAge: () => number;
  /** Drafts per thread survive navigation (FR-091). */
  drafts: Map<string, { text: string; mentions: string[] }>;
  /** Put text in a thread's message box of a named project, unsent (FR-044): the box opens with it. */
  setDraft: (project: string, thread: string, text: string) => void;
  /** Per thread: the conversation it shows and whether retention shortened it. */
  threadMeta: Record<string, ThreadMeta>;
  /** Goes up on every cards or threads update and on every reconnect: views that load their own
   *  data (history) refresh when it moves. */
  revision: number;
  /** Now on the service's clock (its hello.server_time), so ages agree with the cards. */
  serviceNow: () => Date;
  /** Every project, as the service summarises it (null until the first summary). */
  projects: ProjectSummary[] | null;
  /** Changes with any change to spaces, even one no project summary shows (a rename, an empty
   *  space): views read the space list again when it moves. Null when there is no spaces file. */
  spacesRevision: string | null;
  /** The project whose workspace, cards and threads are shown (null: none yet, or none runs). */
  project: string | null;
  /** View another project (null: the service's default, the oldest running one), and in it one
   *  ticket (011): threads are then that ticket's roster's, each its own conversation in it. */
  view: (project: string | null, ticket?: string | null) => void;
  /** 011: the ticket being viewed, as the service last sent it (null: none viewed, or not yet). */
  ticket: TicketDetail | null;
  /** The latest conversation whose list fields changed (rename, archive, pin, clear), as this
   *  viewer sees it; n goes up with each, so views update that row or record in place. */
  changed: { conversation: ConversationItem; n: number } | null;
  /** Goes up on every project summary (005): views that fetch another project's data on demand
   *  (the queue's detail) fetch again when it moves, so nothing outlives what it shows. */
  summaryRevision: number;
  /** 008: the account-wide plan windows as last sent (null: none), and when this device got them
   *  (Date.now()), so their age moves on with no new message (research U6). */
  plan: { value: PlanUsage; receivedAt: number } | null;
  /** What this service offers beyond the shared contract, from its hello ("shells": a pane's own
   *  shell). Empty until the hello arrives, and on a service that names none. */
  features?: readonly string[];
  /** 012 US8: Rubban is being reset (the phase the service last sent); null when it is not, or
   *  before the first summary says. */
  reset?: { phase: string } | null;
}

export const LiveContext = createContext<Live | null>(null);

/** One live update arrives as several messages (summary, workspace, cards, threads), each its own
 *  task, so applying them as they come drew the whole board once per message. They are queued and
 *  applied together before the next frame (or after 100 ms, when frames do not run). */
export function batchByFrame<T>(handle: (m: T) => void): {
  push: (m: T) => void;
  flush: () => void;
  stop: () => void;
  pending: () => boolean;
} {
  const queue: T[] = [];
  let frame: number | undefined;
  let timer: number | undefined;
  const cancel = () => {
    if (frame !== undefined) cancelAnimationFrame(frame);
    if (timer !== undefined) window.clearTimeout(timer);
    frame = timer = undefined;
  };
  const flush = () => {
    cancel();
    for (const m of queue.splice(0)) handle(m);
  };
  const push = (m: T) => {
    queue.push(m);
    if (timer !== undefined) return;
    if (typeof requestAnimationFrame === "function") frame = requestAnimationFrame(flush);
    timer = window.setTimeout(flush, 100);
  };
  return { push, flush, stop: () => { cancel(); queue.length = 0; }, pending: () => queue.length > 0 };
}


export function LiveProvider({ children }: { children: ReactNode }) {
  const [cards, setCards] = useState<CardData[] | null>(null);
  const [workspace, setWorkspace] = useState<WorkspaceInfo | null>(null);
  const [threads, setThreads] = useState<Record<string, RoomMessage[]>>({});
  const [online, setOnline] = useState(true);
  const [threadMeta, setThreadMeta] = useState<Record<string, ThreadMeta>>({});
  const [revision, setRevision] = useState(0);
  const [projects, setProjects] = useState<ProjectSummary[] | null>(null);
  const [spacesRevision, setSpacesRevision] = useState<string | null>(null);
  const [changed, setChanged] = useState<Live["changed"]>(null);
  const [summaryRevision, setSummaryRevision] = useState(0);
  const [reset, setReset] = useState<{ phase: string } | null>(null);
  const [plan, setPlan] = useState<Live["plan"]>(null);
  const [ticket, setTicket] = useState<TicketDetail | null>(null);
  const [features, setFeatures] = useState<readonly string[]>([]);
  const clockOffset = useRef(0); // service clock minus this device's, from hello
  // Stable, so views can depend on it without reloading on every update.
  const serviceNow = useCallback(() => new Date(Date.now() + clockOffset.current), []);
  const receivedAt = useRef(0);
  const summaryAt = useRef(0);
  // Drafts survive navigation (FR-091), per project: two projects may have a member of one name.
  const [draftsByProject] = useState(() => new Map<string, Map<string, { text: string; mentions: string[] }>>());
  useTicker(15_000); // ages move on: the shared clock redraws the board's ages
  const connection = useRef<LiveConnection | null>(null);
  const wanted = useRef<string | null>(null); // the project asked for; null: the default
  const shown = useRef<string | null>(null); // the project the shown data belongs to
  const wantedTicket = useRef<string | null>(null); // 011: the ticket asked for; null: none
  // Threads keyed by roster agent belong to one ticket: none are taken until its own snapshot
  // (whose ticket message comes before its threads) says the service views that ticket too.
  const ticketSynced = useRef(true);

  useEffect(() => {
    receivedAt.current = Date.now();
    // Another project's data (a broadcast already on its way when the viewer switched) is never
    // taken for the wanted one's.
    const mine = (project: string | null | undefined) =>
      wanted.current === null || project === undefined || project === wanted.current;
    const batch = batchByFrame((m: LiveMessage) => {
        if (m.type === "hello") {
          const server = Date.parse(m.server_time);
          if (!Number.isNaN(server)) clockOffset.current = server - Date.now();
          setFeatures(Array.isArray(m.features) ? m.features.filter((f): f is string => typeof f === "string") : []);
        }
        if (m.type === "summary") {
          setProjects(m.projects);
          summaryAt.current = Date.now();
          setSpacesRevision(m.spaces_revision ?? null);
          setReset(m.reset ?? null);
          setSummaryRevision((n) => n + 1);
        }
        if (m.type === "unchanged") {
          // Checked now; cards and summary are as drawn. After a change they do not show (a
          // ticket renamed), views that load their own data read again; an idle tick redraws nothing.
          summaryAt.current = Date.now();
          if (m.refresh !== false) setRevision((n) => n + 1);
        }
        if (m.type === "plan_usage") {
          const value = planOf(m);
          setPlan(value ? { value, receivedAt: Date.now() } : null);
        }
        // Any project's: a conversation open from search or Home may belong to another one.
        if (m.type === "conversation") setChanged((old) => ({ conversation: m.conversation, n: (old?.n ?? 0) + 1 }));
        if (m.type === "workspace" && mine(m.project)) {
          shown.current = m.workspace;
          setWorkspace(m);
        }
        if (m.type === "cards" && mine(m.project)) {
          receivedAt.current = Date.now();
          setCards(m.cards);
          setRevision((n) => n + 1);
        }
        if (m.type === "ticket" && mine(m.project) && m.ticket.id === wantedTicket.current) {
          ticketSynced.current = true;
          setTicket(m.ticket);
        }
        if (m.type === "threads" && mine(m.project) && ticketSynced.current) {
          const append = m.append;
          setThreads((old) => {
            const next = { ...old, ...m.threads };
            for (const [name, add] of Object.entries(append ?? {})) next[name] = appendThread(old[name] ?? [], add);
            return next;
          });
          if (m.meta) setThreadMeta((old) => ({ ...old, ...m.meta }));
          setRevision((n) => n + 1);
        }
      });
    // Drawn at once, not just queued for React: views compare an answer with the messages they
    // last drew (a thread's notice gives way to newer messages only).
    liveOrder.flush = () => {
      if (batch.pending()) flushSync(batch.flush);
    };
    connection.current = connectLive(
      batch.push,
      (up) => {
        batch.flush(); // what arrived before the drop is applied first
        setOnline(up);
        if (up) setRevision((n) => n + 1); // back online: what was loaded may be out of date
      },
      (send) => {
        // per connection
        if (wanted.current !== null) send({ type: "view", project: wanted.current, ticket: wantedTicket.current });
      },
    );
    return () => {
      connection.current?.stop();
      batch.stop();
      liveOrder.flush = () => undefined;
    };
  }, []);

  const view = useCallback((project: string | null, ticketId: string | null = null) => {
    if (project === wanted.current && ticketId === wantedTicket.current) return;
    const otherTicket = ticketId !== wantedTicket.current;
    wanted.current = project;
    wantedTicket.current = ticketId;
    if (otherTicket) {
      // Another ticket's threads (or every member's) are not this one's: gone until it arrives.
      ticketSynced.current = ticketId === null;
      setTicket(null);
      setThreads({});
      setThreadMeta({});
    }
    if (project === null || project !== shown.current) {
      // What is shown belongs to another project: gone until this one's snapshot arrives.
      shown.current = null;
      setWorkspace(null);
      setCards(null);
      setThreads({});
      setThreadMeta({});
    }
    connection.current?.send({ type: "view", project, ticket: ticketId });
  }, []);

  const setDraft = useCallback(
    (p: string, thread: string, text: string) => {
      let map = draftsByProject.get(p);
      if (!map) {
        map = new Map();
        draftsByProject.set(p, map);
      }
      map.set(thread, { text, mentions: [] });
    },
    [draftsByProject],
  );

  const project = workspace?.workspace ?? null;
  let drafts = draftsByProject.get(project ?? "");
  if (!drafts) {
    drafts = new Map();
    draftsByProject.set(project ?? "", drafts);
  }

  const value = useMemo<Live>(
    () => ({
      cards,
      workspace,
      threads,
      online,
      elapsed: () => Math.max(0, (Date.now() - receivedAt.current) / 1000),
      summaryAge: () => Math.max(0, (Date.now() - summaryAt.current) / 1000),
      drafts,
      setDraft,
      threadMeta,
      revision,
      serviceNow,
      projects,
      spacesRevision,
      project,
      view,
      changed,
      summaryRevision,
      plan,
      ticket,
      reset,
      features,
    }),
    [cards, workspace, threads, online, drafts, setDraft, threadMeta, revision, serviceNow, projects, spacesRevision, project, view, changed, summaryRevision, plan, ticket, reset, features],
  );
  return <LiveContext.Provider value={value}>{children}</LiveContext.Provider>;
}

export function useLive(): Live {
  const live = useContext(LiveContext);
  if (!live) throw new Error("useLive outside LiveProvider");
  return live;
}

/** The card behind a thread: the lead's for the room, otherwise the member's. */
export function cardFor(cards: CardData[] | null, thread: string): CardData | null {
  if (!cards) return null;
  return thread === ROOM
    ? (cards.find((c) => c.kind === "lead_session") ?? null)
    : (cards.find((c) => c.kind === "member_session" && c.name === thread) ?? null);
}

/** Sessions that need the user: waiting on them, whose last turn failed, or whose finished
 *  work they have not seen yet (FR-089, FR-104). */
export function needsYou(card: CardData | null): boolean {
  return (
    !!card &&
    (card.lane === "waiting_on_me" ||
      card.error ||
      card.lane === "ready_to_review" ||
      (card.lane === "unknown" && card.reason !== "starting")) // no signal: something is wrong
  );
}

/** Rubban's own record of stopping a thread's session, if the latest end was one (005 FR-010). */
function stopFor(workspace: WorkspaceInfo | null, thread: string): StopRecord | null {
  if (!workspace) return null;
  if (thread === ROOM) return workspace.lead?.stopped ?? null;
  return workspace.members?.find((m) => m.name === thread)?.stopped ?? null;
}

/** The one state a thread's session is shown in, from its card and the stop record (005). */
export function shownFor(cards: CardData[] | null, workspace: WorkspaceInfo | null, thread: string): Shown {
  return displayState(cardFor(cards, thread), stopFor(workspace, thread));
}
