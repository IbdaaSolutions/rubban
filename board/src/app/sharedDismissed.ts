import { useSyncExternalStore } from "react";

import type { SharedFolder } from "../api";

// 011 FR-023: a shared-folder warning the user dismissed, per thread, on this device. What was
// dismissed is the situation then: the other threads in the folder and whether each may change
// files. A changed situation (another thread, one now changing files) is a new warning, shown.
const KEY = (thread: string) => `rubban.shared.dismissed.${thread}`;
const listeners = new Set<() => void>();

/** The warning's situation, as one string: the other threads and their write states. */
export function sharedSignature(folder: Pick<SharedFolder, "others">): string {
  return folder.others
    .map((o) => `${o.conversation}:${o.write_state}`)
    .sort()
    .join("|");
}

function read(thread: string): string | null {
  try {
    return localStorage.getItem(KEY(thread));
  } catch {
    return null; // storage unavailable: shown
  }
}

export function dismissShared(thread: string, folder: Pick<SharedFolder, "others">): void {
  try {
    localStorage.setItem(KEY(thread), sharedSignature(folder));
  } catch {
    // shown again on the next page
  }
  dismissedHere.set(thread, sharedSignature(folder));
  for (const l of listeners) l();
}

const dismissedHere = new Map<string, string>(); // this page's, when storage refuses

/** Whether this thread's warning, as it stands now, was dismissed. */
export function useSharedDismissed(thread: string | null, folder: Pick<SharedFolder, "others"> | null): boolean {
  const stored = useSyncExternalStore(
    (notify) => {
      listeners.add(notify);
      return () => listeners.delete(notify);
    },
    () => (thread ? (read(thread) ?? dismissedHere.get(thread) ?? null) : null),
    () => null,
  );
  return thread !== null && folder !== null && stored === sharedSignature(folder);
}
