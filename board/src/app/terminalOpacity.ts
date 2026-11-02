import { useSyncExternalStore } from "react";

// 014: how opaque the floating terminal window is (Overlay and Floating), per device as the
// terminal's place is (this browser's storage, never sent anywhere). Applied as
// --terminal-window-opacity on <html> (app.css), so every window reads it; chosen in Appearance.
// Docked and the phone's sheet are always solid; more contrast or forced colours make it 1.
export const OPACITY_MIN = 80; // the lowest that keeps --terminal-dim AA over a white board (palettes.test.tsx)
export const OPACITY_MAX = 100;
export const OPACITY_STEP = 2;
const OPACITY_DEFAULT = 98; // barely see-through: lower and board text ghosts behind the terminal text
const KEY = "rubban.terminal.opacity.v2"; // v2: values chosen while the default was lower start again at it

/** A stored value this board accepts (a whole percentage in range), else the default. */
export function knownOpacity(value: unknown): number {
  const n = typeof value === "string" && value.trim() !== "" ? Number(value) : value;
  return typeof n === "number" && Number.isInteger(n) && n >= OPACITY_MIN && n <= OPACITY_MAX ? n : OPACITY_DEFAULT;
}

function storedOpacity(): number {
  try {
    return knownOpacity(window.localStorage.getItem(KEY));
  } catch {
    return OPACITY_DEFAULT; // storage may be off (a private window): the default
  }
}

let current: number | null = null;
const listeners = new Set<() => void>();

/** Sets --terminal-window-opacity on <html>; at start-up from storage, then on each change. */
export function applyTerminalOpacity(value: number = storedOpacity()): number {
  current = knownOpacity(value);
  document.documentElement.style.setProperty("--terminal-window-opacity", String(current / 100));
  return current;
}

export function setTerminalOpacity(value: number): void {
  const n = applyTerminalOpacity(value);
  try {
    window.localStorage.setItem(KEY, String(n));
  } catch {
    // not remembered on this device; it still applies now
  }
  listeners.forEach((l) => l());
}

export function useTerminalOpacity(): number {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => {
        listeners.delete(l);
      };
    },
    () => current ?? storedOpacity(),
    () => OPACITY_DEFAULT,
  );
}
