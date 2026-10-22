import type { CardData, RoomMessage } from "../api";
import type { Shown } from "../components/displayState";
import { modeShown } from "../components/PermissionModeBadge";
import { needsYou } from "./live";

// The deck's order and its idle roster (010 FR-018, US6). Agents that need you come first, then
// working agents, then the rest; workspace order holds inside each group. Idle agents with
// nothing to show yet (Claude Code reported no turn, and the thread holds no message) fold into
// one roster row once there are ROSTER_MIN of them; fewer stay ordinary tiles. Nothing here is
// guessed: "nothing to show" needs the service's own no_turn_yet reason (Constitution V). An agent
// whose hooks report a mode the board must show (auto, acceptEdits, dontAsk, bypassPermissions...)
// has something to show: it never folds, so its badge stays on its tile (FR-021, Constitution IV).

export const ROSTER_MIN = 3;

export interface DeckEntry {
  name: string;
  card: CardData | null;
  shown: Shown;
  messages: RoomMessage[] | undefined;
}

/** 0: needs you, 1: working, 2: the rest. */
export function deckRank(card: CardData | null, shown: Shown): number {
  if (needsYou(card) || shown.state === "waiting_on_me" || shown.state === "rate_limited" || shown.state === "failed") return 0;
  if (shown.state === "working") return 1;
  return 2;
}

/** The newest reply in a thread (never the user's own message, never a missed one). */
export function lastReply(messages: RoomMessage[] | undefined): RoomMessage | null {
  if (!messages) return null;
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i];
    if (m && m.author !== "user" && !m.missed) return m;
  }
  return null;
}

/** A reply's first non-empty line, as written: cut, never reshaped (Constitution XI). */
export function firstLine(text: string): string {
  return text.split("\n").find((l) => l.trim() !== "") ?? "";
}

/** Idle, with no turn yet by Claude Code's own report, nothing under way, no message and no
 *  permission mode worth a badge. */
export function nothingToShow(e: DeckEntry): boolean {
  return (
    e.shown.state === "idle" &&
    e.card?.reason === "no_turn_yet" &&
    !e.card.progress &&
    !modeShown(e.card.permission_mode) &&
    (e.messages?.length ?? 0) === 0
  );
}

/** The tiles in deck order, and the roster (empty below ROSTER_MIN). */
export function deckLayout<T extends DeckEntry>(entries: T[]): { tiles: T[]; roster: T[] } {
  const ranked = entries
    .map((e, i) => ({ e, i, r: deckRank(e.card, e.shown) }))
    .sort((a, b) => a.r - b.r || a.i - b.i)
    .map(({ e }) => e);
  const quiet = ranked.filter(nothingToShow);
  if (quiet.length < ROSTER_MIN) return { tiles: ranked, roster: [] };
  return { tiles: ranked.filter((e) => !quiet.includes(e)), roster: quiet };
}
