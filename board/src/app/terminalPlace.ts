import { useSyncExternalStore } from "react";

// 010 FR-019, 016 FR-013: where a terminal shows on split and wide layouts, this device's choice.
// Docked is the session's main area (or, for the console, the main area's whole room). Overlay is the
// box floating over the board. 014 FR-001a: Floating is the same window with the cloud look
// (halo.css). A phone has neither choice: the main area, or the console's full sheet.
export const TERMINAL_PLACES = ["docked", "overlay", "floating"] as const;
export type TerminalPlace = (typeof TERMINAL_PLACES)[number];
const PLACE_KEY = "rubban.terminal.place";

export function storedPlace(): TerminalPlace {
  try {
    const saved = window.localStorage.getItem(PLACE_KEY);
    return TERMINAL_PLACES.find((p) => p === saved) ?? "docked"; // unknown: the default
  } catch {
    return "docked"; // storage may be off: the default
  }
}

let memory: TerminalPlace | null = null; // only where the device would not keep the choice
const listeners = new Set<() => void>();

export function setTerminalPlace(next: TerminalPlace): void {
  try {
    window.localStorage.setItem(PLACE_KEY, next);
    memory = null;
  } catch {
    memory = next; // not remembered on this device; it still applies now
  }
  for (const l of listeners) l();
}

export function useTerminalPlace(): TerminalPlace {
  return useSyncExternalStore(
    (notify) => {
      listeners.add(notify);
      return () => listeners.delete(notify);
    },
    () => memory ?? storedPlace(),
    () => "docked",
  );
}
