import { useSyncExternalStore } from "react";

// 016: the sidebar's room-making choice, kept on this device (FR-025): collapsed or not. The key is
// the one the conversations pane used, so someone who had hidden it finds the sidebar collapsed.
// On a phone (and a very short screen) it is a drawer, open only while it is being used.
function devicePref(key: string) {
  const listeners = new Set<() => void>();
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
      try {
        if (value) localStorage.setItem(key, "1");
        else localStorage.removeItem(key);
      } catch {
        // kept for this page only
      }
      for (const l of listeners) l();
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

export const sidebarCollapsed = devicePref("rubban.rail.hidden");

const drawerListeners = new Set<() => void>();
let drawer = false;

export function setDrawerOpen(open: boolean): void {
  if (drawer === open) return;
  drawer = open;
  for (const l of drawerListeners) l();
}

export function useDrawerOpen(): boolean {
  return useSyncExternalStore(
    (notify) => {
      drawerListeners.add(notify);
      return () => drawerListeners.delete(notify);
    },
    () => drawer,
    () => false,
  );
}
