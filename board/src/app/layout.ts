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

// 010 FR-017: the compact thread chrome (the folded status line, the one-row message box, the
// header and tabs stepping aside for the keyboard) applies on a phone, wherever the primary
// pointer is coarse (touch, at any width: an unfolded foldable, a tablet), and wherever the screen
// is shorter than 50rem. A desktop with a fine pointer and enough height keeps the full status
// bar and box. The same conditions are phone.css's media queries.
export const COMPACT_QUERY = "(pointer: coarse), (max-height: 50rem)";
// The thread head folds further (its subtitle and ⋯ into a sheet, the toolbar into ⋯) on a phone
// and on a very short screen (a phone in landscape, 844 × 390, is "split" by width). The footer
// steps aside there too (app.css, the same query).
export const FOLDED_HEAD_QUERY = "(max-height: 30rem)";

function matches(query: string): boolean {
  return typeof window !== "undefined" && !!window.matchMedia && window.matchMedia(query).matches;
}

function useQuery(query: string): boolean {
  return useSyncExternalStore(
    (notify) => {
      if (typeof window === "undefined" || !window.matchMedia) return () => undefined;
      const q = window.matchMedia(query);
      q.addEventListener("change", notify);
      return () => q.removeEventListener("change", notify);
    },
    () => matches(query),
    () => false,
  );
}

/** Whether a thread's status line and message box are compact (FR-017). */
export function useCompactThread(): boolean {
  const layout = useLayout();
  const compact = useQuery(COMPACT_QUERY);
  return layout === "phone" || compact;
}

/** Whether a thread's head folds its subtitle and actions into ⋯ (FR-007). */
export function useFoldedHead(): boolean {
  const layout = useLayout();
  const short = useQuery(FOLDED_HEAD_QUERY);
  return layout === "phone" || short;
}
