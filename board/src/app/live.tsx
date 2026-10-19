import { createContext, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { connectLive, type CardData, type RoomMessage, type WorkspaceInfo } from "../api";

// One live connection for the whole signed-in board (FR-088): opening a thread, the terminal or
// the users page never drops it. Threads arrive per changed thread and are merged here.
export const ROOM = "room"; // the lead's thread; members' threads are named after them

export interface Live {
  cards: CardData[] | null;
  workspace: WorkspaceInfo | null;
  threads: Record<string, RoomMessage[]>;
  online: boolean;
  /** Seconds since the last cards snapshot: ages come from the service clock plus this. */
  elapsed: () => number;
  /** Drafts per thread survive navigation (FR-091). */
  drafts: Map<string, { text: string; mentions: string[] }>;
}

const LiveContext = createContext<Live | null>(null);

export function LiveProvider({ children }: { children: ReactNode }) {
  const [cards, setCards] = useState<CardData[] | null>(null);
  const [workspace, setWorkspace] = useState<WorkspaceInfo | null>(null);
  const [threads, setThreads] = useState<Record<string, RoomMessage[]>>({});
  const [online, setOnline] = useState(true);
  const receivedAt = useRef(0);
  const [drafts] = useState(() => new Map<string, { text: string; mentions: string[] }>());
  const [, tick] = useState(0);

  useEffect(() => {
    receivedAt.current = Date.now();
    const stop = connectLive((m) => {
      if (m.type === "workspace") setWorkspace(m);
      if (m.type === "cards") {
        receivedAt.current = Date.now();
        setCards(m.cards);
      }
      if (m.type === "threads") setThreads((old) => ({ ...old, ...m.threads }));
    }, setOnline);
    const timer = window.setInterval(() => tick((n) => n + 1), 15000); // ages move on
    return () => {
      stop();
      window.clearInterval(timer);
    };
  }, []);

  const value = useMemo<Live>(
    () => ({
      cards,
      workspace,
      threads,
      online,
      elapsed: () => Math.max(0, (Date.now() - receivedAt.current) / 1000),
      drafts,
    }),
    [cards, workspace, threads, online, drafts],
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
