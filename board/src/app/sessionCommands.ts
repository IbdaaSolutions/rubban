import { useSyncExternalStore } from "react";

// 016 FR-031: what an open session's head holds, for the command palette: the head that is on the
// page says what it offers, with what it does now, and takes it back when it goes.
export interface SessionCommand {
  id: string;
  label: string;
  run: () => void;
}

let current: readonly SessionCommand[] = [];
const listeners = new Set<() => void>();

export function setSessionCommands(commands: readonly SessionCommand[]): void {
  current = commands;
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
