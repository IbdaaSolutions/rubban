import { useSyncExternalStore } from "react";

// 019: what this device remembers about the board's layout and look (spec FR-011, Key Entities):
// the conversation's width, the sidebar's width and the Both split. Kept in this browser's storage
// (in try/catch: storage may be off, then a choice holds for this visit only); another tab's change
// is picked up, as panes are (splitPanes.ts). Nothing here reaches the service.

interface Store<T> {
  get(): T;
  set(value: T): void;
  use(): T;
}

const stores = new Map<string, Store<unknown>>();

function stored<T>(key: string, fallback: T, parse: (raw: unknown) => T | null): Store<T> {
  const held = stores.get(key);
  if (held) return held as Store<T>;
  const listeners = new Set<() => void>();
  const load = (): T => {
    try {
      const raw = window.localStorage.getItem(key);
      return raw === null ? fallback : (parse(JSON.parse(raw)) ?? fallback);
    } catch {
      return fallback; // storage off, or a value not ours
    }
  };
  let value = load();
  if (typeof window !== "undefined")
    window.addEventListener("storage", (e) => {
      if (e.key !== null && e.key !== key) return;
      value = load();
      listeners.forEach((l) => l());
    });
  const store: Store<T> = {
    get: () => value,
    set(next) {
      value = next;
      try {
        window.localStorage.setItem(key, JSON.stringify(next));
      } catch {
        // kept for this visit only
      }
      listeners.forEach((l) => l());
    },
    use() {
      return useSyncExternalStore(
        (notify) => {
          listeners.add(notify);
          return () => listeners.delete(notify);
        },
        () => value,
        () => fallback,
      );
    },
  };
  stores.set(key, store as Store<unknown>);
  return store;
}

// --- Conversation width (US2) ----------------------------------------------------------------------

export type ConversationWidth = "centred" | "full";
export const conversationWidth = stored<ConversationWidth>("rubban.look.conversation", "centred", (v) =>
  v === "centred" || v === "full" ? v : null,
);

/** Drawn by the theme: html[data-conversation="full"] lets the column take the whole pane. */
export function applyConversationWidth(width: ConversationWidth): void {
  if (width === "full") document.documentElement.dataset.conversation = "full";
  else delete document.documentElement.dataset.conversation;
}

// --- Message style (US6): an agent's reply in its own card (Bubbles) or as text on the page ---------

export type MessageStyle = "bubbles" | "plain";
export const messageStyle = stored<MessageStyle>("rubban.look.messages", "bubbles", (v) =>
  v === "bubbles" || v === "plain" ? v : null,
);

/** Drawn by the theme: html[data-messages="plain"] takes the replies' cards away (quiet.css). */
export function applyMessageStyle(style: MessageStyle): void {
  if (style === "plain") document.documentElement.dataset.messages = "plain";
  else delete document.documentElement.dataset.messages;
}

// --- Column width, text size, density, motion (US6) -------------------------------------------------

/** Set or clear one attribute on <html>: the default is no attribute at all. */
function mark(name: string, value: string, fallback: string): void {
  if (value === fallback) document.documentElement.removeAttribute(`data-${name}`);
  else document.documentElement.setAttribute(`data-${name}`, value);
}
const oneOf =
  <T extends string>(...values: readonly T[]) =>
  (v: unknown): T | null =>
    values.includes(v as T) ? (v as T) : null;

export type ColumnWidth = "default" | "narrow" | "wide";
export const columnWidth = stored<ColumnWidth>("rubban.look.column", "default", oneOf("default", "narrow", "wide"));
/** html[data-column]: the centred column's width (tokens.css); no effect at Full width. */
export const applyColumnWidth = (v: ColumnWidth): void => mark("column", v, "default");

export type TextSize = "default" | "small" | "large" | "larger";
export const textSize = stored<TextSize>("rubban.look.text", "default", oneOf("default", "small", "large", "larger"));
/** html[data-text]: the root font size, so every rem follows; the terminal's text has its own size. */
export function applyTextSize(v: TextSize): void {
  mark("text", v, "default");
  remListeners.forEach((l) => l()); // what is measured in rem changes with it
}

export type Density = "comfortable" | "compact";
export const density = stored<Density>("rubban.look.density", "comfortable", oneOf("comfortable", "compact"));
/** html[data-density="compact"]: smaller spacing tokens; touch targets keep their size. */
export const applyDensity = (v: Density): void => mark("density", v, "comfortable");

export type Motion = "system" | "reduce";
export const motion = stored<Motion>("rubban.look.motion", "system", oneOf("system", "reduce"));
/** html[data-motion="reduce"]: the board moves as under the system's reduced motion. */
export const applyMotion = (v: Motion): void => mark("motion", v, "system");

/** Every device choice, drawn before the first paint (main.tsx) and after another tab's change. */
export function applyDeviceLook(): void {
  applyConversationWidth(conversationWidth.get());
  applyMessageStyle(messageStyle.get());
  applyColumnWidth(columnWidth.get());
  applyTextSize(textSize.get());
  applyDensity(density.get());
  applyMotion(motion.get());
}

// --- the sidebar's width (US3), in rem ----------------------------------------------------------------

export const SIDEBAR_MIN = 12;
export const SIDEBAR_MAX = 28;
export const SIDEBAR_DEFAULT = 15; // tokens.css --sidebar-w
export const clampSidebar = (rem: number): number =>
  Number.isFinite(rem) ? Math.min(SIDEBAR_MAX, Math.max(SIDEBAR_MIN, Math.round(rem * 4) / 4)) : SIDEBAR_DEFAULT;

const sidebarStores = new Map<string, Store<number>>();
export function sidebarWidth(user: string): Store<number> {
  let s = sidebarStores.get(user);
  if (!s) {
    s = stored<number>(`rubban.sidebar.${user}`, SIDEBAR_DEFAULT, (v) => (typeof v === "number" ? clampSidebar(v) : null));
    sidebarStores.set(user, s);
  }
  return s;
}

// --- Both: the conversation and the terminal area together (US4) -----------------------------------

export interface BothSplit {
  on: boolean; // the switch's third place, remembered
  dir: "row" | "column"; // side by side (conversation at the start) or stacked (conversation on top)
  ratio: number; // the conversation's share, 0..1
}
export const BOTH_DEFAULT: BothSplit = { on: false, dir: "row", ratio: 0.5 };
export const BOTH_MIN = 0.25; // neither side under a quarter
export const clampBoth = (r: number): number => (Number.isFinite(r) ? Math.min(1 - BOTH_MIN, Math.max(BOTH_MIN, r)) : 0.5);

/** One user's Both keys: the name encoded and closed by ":", so "a" never matches "a.b". */
const bothPrefix = (user: string) => `rubban.both.${encodeURIComponent(user)}:`;

export function bothSplit(user: string, project: string): Store<BothSplit> {
  return stored<BothSplit>(`${bothPrefix(user)}${project}`, BOTH_DEFAULT, (v) => {
    if (typeof v !== "object" || v === null) return null;
    const o = v as Record<string, unknown>;
    return {
      on: o.on === true,
      dir: o.dir === "column" ? "column" : "row",
      ratio: typeof o.ratio === "number" ? clampBoth(o.ratio) : 0.5,
    };
  });
}

/** Reset layout (US6): the sidebar and every Both split of this user back to their defaults (even, side
 * by side); whether Both is on is the user's switch, so it is kept. Projects not opened this visit are
 * rewritten in storage; with storage off, the splits held in memory are reset. */
export function resetLayout(user: string): void {
  sidebarWidth(user).set(SIDEBAR_DEFAULT);
  const prefix = bothPrefix(user);
  const projects = new Set<string>();
  for (const key of stores.keys()) if (key.startsWith(prefix)) projects.add(key.slice(prefix.length));
  try {
    for (let i = 0; i < window.localStorage.length; i++) {
      const key = window.localStorage.key(i);
      if (key?.startsWith(prefix)) projects.add(key.slice(prefix.length));
    }
  } catch {
    // storage off: only what is in memory is reset
  }
  // Through each project's store, so one opened later this visit shows the reset, not its old value.
  for (const project of projects) {
    const s = bothSplit(user, project);
    s.set({ on: s.get().on, dir: "row", ratio: 0.5 });
  }
}

/** The window's inline size in rem, kept current: what limits the sidebar and Both. */
const remListeners = new Set<() => void>();
export function useWindowRem(): number {
  return useSyncExternalStore(
    (notify) => {
      window.addEventListener("resize", notify);
      remListeners.add(notify);
      return () => {
        window.removeEventListener("resize", notify);
        remListeners.delete(notify);
      };
    },
    () => window.innerWidth / (parseFloat(getComputedStyle(document.documentElement).fontSize) || 16),
    () => 80,
  );
}

/** The main area keeps at least this much beside the sidebar (rem). */
export const MAIN_MIN = 30;

/** Each side of Both keeps at least this much (rem): its width side by side, its height stacked.
 * Both is offered only where the session's area holds both (Thread.tsx, research R8). */
export const BOTH_SIDE_ROW = 24;
export const BOTH_SIDE_COLUMN = 12;
