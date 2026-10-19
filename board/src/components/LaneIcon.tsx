import type { Lane } from "../api";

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
  offline: "M5 5 H19 V19 H5 Z M8 8 L16 16 M16 8 L8 16",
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
export function FailedIcon() {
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
