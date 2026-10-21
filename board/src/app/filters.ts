// The agent filters of the deck and the rail (005 FR-007, FR-008). Each says the same word as the
// state or section it narrows to (XI-b: one concept, one key).
export type Filter = "all" | "working" | "needs_you";

export const FILTERS: readonly Filter[] = ["all", "working", "needs_you"];

export const FILTER_KEY: Record<Filter, string> = {
  all: "deck.filter.all",
  working: "display.working",
  needs_you: "nav.needs_you",
};
