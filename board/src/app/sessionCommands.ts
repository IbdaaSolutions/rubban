import { useSyncExternalStore } from "react";

// 016 FR-031: what an open session's head holds, for the command palette: the head that is on the
// page says what it offers, with what it does now, and takes it back when it goes.
export interface SessionCommand {
  id: string;
  label: string;
  run: () => void;
}

let current: readonly SessionCommand[] = [];
const runs = new Map<string, () => void>(); // a press runs what the head last said
const listeners = new Set<() => void>();

/** Called on every render of the head: listeners hear only when the list itself changes. */
export function setSessionCommands(commands: readonly SessionCommand[]): void {
  runs.clear();
  for (const c of commands) runs.set(c.id, c.run);
  if (commands.length === current.length && commands.every((c, i) => c.id === current[i]?.id && c.label === current[i]?.label)) return;
  current = commands.map((c) => ({ ...c, run: () => runs.get(c.id)?.() }));
  for (const l of listeners) l();
}

export function useSessionCommands(): readonly SessionCommand[] {
  return useSyncExternalStore(
    (notify) => {
      listeners.add(notify);
      return () => listeners.delete(notify);
    },
    () => current,
    () => current,
  );
}
