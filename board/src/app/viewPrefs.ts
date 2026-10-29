import { useSyncExternalStore } from "react";

// A viewer's room-making choice, kept on this device for every project: off unless chosen.
// The conversations pane hidden beside the page (split and wide).
function devicePref(key: string) {
  const listeners = new Set<() => void>();
  let pending = false;
  let on = (() => {
    try {
      return localStorage.getItem(key) === "1";
    } catch {
      return false; // storage unavailable: off
    }
  })();
  return {
    set(value: boolean): void {
      on = value;
      pending = true;
      try {
        if (value) localStorage.setItem(key, "1");
        else localStorage.removeItem(key);
      } catch {
        // kept for this page only
      }
      for (const l of listeners) l();
    },
    /** Whether the last toggle asked for focus to move to the control that replaced it (once). */
    takeFocus(): boolean {
      const was = pending;
      pending = false;
      return was;
    },
    use(): boolean {
      return useSyncExternalStore(
        (notify) => {
          listeners.add(notify);
          return () => listeners.delete(notify);
        },
        () => on,
        () => false,
      );
    },
  };
}

export const railHidden = devicePref("rubban.rail.hidden");
