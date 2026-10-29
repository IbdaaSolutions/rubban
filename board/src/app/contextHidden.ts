import { useSyncExternalStore } from "react";

// Whether this viewer hid the live session pane beside threads (wide layout). One choice for
// every thread, kept on this device; hidden unless shown: its facts are the session strip's, so
// the conversation keeps the width (a file or a tool still opens it). Focus follows the toggle:
// hiding moves it to the thread header's "Live session" button, showing moves it into the pane.
const KEY = "rubban.context.shown";
const listeners = new Set<() => void>();
let pending: "pane" | "opener" | null = null;

function read(): boolean {
  try {
    return localStorage.getItem(KEY) !== "1";
  } catch {
    return true; // storage unavailable: hidden
  }
}

let hidden = read();

export function setContextHidden(value: boolean): void {
  hidden = value;
  pending = value ? "opener" : "pane";
  try {
    if (value) localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, "1");
  } catch {
    // kept for this page only
  }
  for (const l of listeners) l();
}

/** Whether focus was handed to `target` by the last toggle (once). */
export function takeContextFocus(target: "pane" | "opener"): boolean {
  if (pending !== target) return false;
  pending = null;
  return true;
}

export function useContextHidden(): boolean {
  return useSyncExternalStore(
    (notify) => {
      listeners.add(notify);
      return () => listeners.delete(notify);
    },
    () => hidden,
    () => true,
  );
}
