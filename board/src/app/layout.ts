import { useSyncExternalStore } from "react";

// The board's three layouts (005 FR-001 to FR-003): a phone shows one screen at a time with
// bottom tabs; from 768px the rail sits beside the main pane (the context pane is a drawer); from
// 1280px the thread gets its context pane, the icon navigation, tabs and the footer. The same
// widths are in app.css (48rem, 80rem), where the layout itself is drawn.
export type Layout = "phone" | "split" | "wide";

const SPLIT = "(min-width: 48rem)";
const WIDE = "(min-width: 80rem)";

function current(): Layout {
  if (typeof window === "undefined" || !window.matchMedia) return "wide";
  if (window.matchMedia(WIDE).matches) return "wide";
  return window.matchMedia(SPLIT).matches ? "split" : "phone";
}

function subscribe(notify: () => void): () => void {
  if (typeof window === "undefined" || !window.matchMedia) return () => undefined;
  const queries = [window.matchMedia(SPLIT), window.matchMedia(WIDE)];
  for (const q of queries) q.addEventListener("change", notify);
  return () => {
    for (const q of queries) q.removeEventListener("change", notify);
  };
}

export function useLayout(): Layout {
  return useSyncExternalStore(subscribe, current, () => "wide");
}
