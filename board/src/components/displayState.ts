import type { Lane, StopRecord } from "../api";

// The one state an agent is shown in (005 data-model "Display state"), from what was observed:
// its card (lane, reason, failed turn) and Rubban's own stop record. The first row that matches
// wins. Nothing here is inferred from silence (Constitution V): Stopped needs Rubban's record of
// its own stop, Stale is the service's own "stale" or "no_signal", and Rate-limited is a turn
// Claude Code reported failed with rate_limit.
export type DisplayState =
  | "working"
  | "waiting_on_me"
  | "ready_to_review"
  | "idle"
  | "stopped"
  | "offline"
  | "stale"
  | "unknown"
  | "starting"
  | "rate_limited"
  | "failed";

/** What a state is read from: a card, or a summary row carrying the same facts. */
export interface StateInput {
  lane: Lane | null;
  reason: string | null;
  error?: boolean;
  source?: string | null;
  age_seconds?: number | null;
  rate_limit_resets_at?: string | null; // 008: when a full plan window resets (Rate-limited only)
}

export interface Shown {
  state: DisplayState;
  /** Where it was observed ("hook:<Event>", "tmux", "cli", "board", …); null: nothing observed. */
  source: string | null;
  /** Seconds old on the service clock when the card was sent (card states). */
  ageSeconds: number | null;
  /** When it happened (stop records), for an age measured on the service clock. */
  at: string | null;
  reason: string | null;
  /** 008: when a Rate-limited session's full plan window resets (ISO); null or absent: not known. */
  resetsAt?: string | null;
}

const STALE = new Set(["stale", "no_signal"]);

export function displayState(card: StateInput | null, stop: StopRecord | null): Shown {
  if (card === null || card.lane === null) {
    return stop
      ? { state: "stopped", source: stop.source, ageSeconds: null, at: stop.at, reason: null }
      : { state: "offline", source: null, ageSeconds: null, at: null, reason: null };
  }
  const seen = { source: card.source ?? null, ageSeconds: card.age_seconds ?? null, at: null, reason: card.reason };
  const state: DisplayState =
    card.lane === "offline"
      ? "offline"
      : card.lane === "waiting_on_me"
        ? "waiting_on_me"
        : card.error && card.reason === "rate_limit"
          ? "rate_limited"
          : card.error
            ? "failed"
            : card.lane === "unknown"
              ? STALE.has(card.reason ?? "")
                ? "stale"
                : card.reason === "starting"
                  ? "starting"
                  : "unknown"
              : card.lane;
  return { state, ...seen, resetsAt: state === "rate_limited" ? (card.rate_limit_resets_at ?? null) : null };
}

/** The lane colour a display state is drawn in (`status-*` classes), always beside its glyph
 *  and word, never alone. */
export function stateClass(state: DisplayState): string {
  if (state === "rate_limited") return "status-waiting_on_me";
  if (state === "stopped") return "status-offline";
  if (state === "stale" || state === "starting") return "status-unknown";
  return `status-${state}`;
}
