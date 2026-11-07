import { useSyncExternalStore } from "react";

// The board's three layouts (016 FR-025): a phone has the sidebar as a drawer and one screen at a
// time; from 768px the sidebar is a column beside the main pane; from 1280px a session's head also
// has room for its source and age, and open tabs show. The same widths are in the theme's CSS
// (48rem, 80rem), where the layout itself is drawn.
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

// 010 FR-017: the compact thread chrome (the one-row message box) applies on a phone, wherever the primary
// pointer is coarse (touch, at any width: an unfolded foldable, a tablet), and wherever the screen
// is shorter than 50rem. A desktop with a fine pointer and enough height keeps the full status
// bar and box. The same conditions are phone.css's media queries.
export const COMPACT_QUERY = "(pointer: coarse), (max-height: 50rem)";
// The sidebar becomes a drawer and a session's ⋯ a sheet on a phone and on a very short screen (a
// phone in landscape, 844 × 390, is "split" by width).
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

/** Whether the sidebar is a drawer and a session's ⋯ a sheet (a phone, or a very short screen). */
export function useFoldedHead(): boolean {
  const layout = useLayout();
  const short = useQuery(FOLDED_HEAD_QUERY);
  return layout === "phone" || short;
}
