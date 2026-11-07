import type { Lane } from "../api";
import type { DisplayState } from "./displayState";

// Buoyage-style glyphs: each lane has its own SHAPE, so state never depends on colour alone.
// Decorative only (aria-hidden): the lane's name is always shown as text next to it.
const PATHS: Record<Lane, string> = {
  // Working: a compass needle, under way.
  working: "M12 2 L15 12 L12 22 L9 12 Z",
  // Waiting on me: a raised flag on a mast.
  waiting_on_me: "M6 22 V3 M6 4 H18 L14.5 8 L18 12 H6",
  // Ready to review: a cone, like a starboard buoy topmark.
  ready_to_review: "M12 3 L20 19 H4 Z",
  // Idle: still water.
  idle: "M3 10 Q7.5 7 12 10 T21 10 M3 15 Q7.5 12 12 15 T21 15",
  // Offline: a can with a cross, like a port buoy that went dark.
  offline: "M12 3 A9 9 0 1 1 11.99 3 Z M5.6 5.6 L18.4 18.4", // a ring struck through; never a box, which reads as a tick box
  // Unknown: a question within a dashed circle.
  unknown: "M9.5 9.5 A2.5 2.5 0 1 1 12 12 V14 M12 17 V17.5",
};

export function LaneIcon({ lane }: { lane: Lane }) {
  const dashed = lane === "unknown";
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      {dashed && (
        <circle cx="12" cy="12" r="10" fill="none" stroke="currentColor" strokeWidth="2" strokeDasharray="3 3" />
      )}
      <path
        d={PATHS[lane]}
        fill={lane === "working" || lane === "ready_to_review" ? "currentColor" : "none"}
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

// A failed turn: a red-ringed octagon with a bar, like a danger mark. One shape, never the lane's.
function FailedIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path
        d="M8 3 H16 L21 8 V16 L16 21 H8 L3 16 V8 Z M12 7.5 V13 M12 16.5 V17"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

// 005 display states that are not lanes (data-model "Display state"). Each its own shape.
const EXTRA: Record<"stopped" | "stale" | "rate_limited" | "starting", { d: string; dashed?: boolean }> = {
  // Stopped: a circle with a bar, Rubban's own stop.
  stopped: { d: "M12 3 A9 9 0 1 1 11.99 3 Z M7.5 12 H16.5" },
  // Stale: a clock whose ring is dashed, the last signal too old to trust.
  stale: { d: "M12 7 V12 L15 14", dashed: true },
  // Rate-limited: an hourglass, waiting for the limit to lift.
  rate_limited: { d: "M7 3 H17 M7 21 H17 M8 3 C8 8 16 8 16 12 C16 16 8 16 8 21 M16 3 C16 8 8 8 8 12 C8 16 16 16 16 21" },
  // Starting: an empty dashed ring, not lit yet.
  starting: { d: "", dashed: true },
};

/** The glyph of a 005 display state (decorative; its word is always beside it or its name). */
export function StateIcon({ state }: { state: DisplayState }) {
  if (state === "failed") return <FailedIcon />;
  if (state in EXTRA) {
    const g = EXTRA[state as keyof typeof EXTRA];
    return (
      <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
        {g.dashed && <circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" strokeWidth="2" strokeDasharray="3 3" />}
        {g.d && (
          <path d={g.d} fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
        )}
      </svg>
    );
  }
  return <LaneIcon lane={state as Lane} />;
}
