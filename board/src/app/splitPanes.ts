import { useSyncExternalStore } from "react";

// 016: the agents shown beside the open one in the main area. Per project and per device (this
// browser's storage, in try/catch); a pane is only a place, and each terminal is its session's own.

export const MAX_SPLIT_PANES = 3; // beside the open one: four terminals in all

const KEY = (project: string) => `rubban.split.${project}`;
const memory = new Map<string, readonly string[]>();
const listeners = new Set<() => void>();
const NONE: readonly string[] = [];

function read(project: string): readonly string[] {
  const held = memory.get(project);
  if (held) return held;
  let list: readonly string[] = NONE;
  try {
    const saved: unknown = JSON.parse(window.localStorage.getItem(KEY(project)) ?? "[]");
    if (Array.isArray(saved)) list = saved.filter((x): x is string => typeof x === "string").slice(0, MAX_SPLIT_PANES);
  } catch {
    // storage may be off, or the value not ours: no panes
  }
  memory.set(project, list);
  return list;
}

function write(project: string, list: readonly string[]): void {
  memory.set(project, list);
  try {
    window.localStorage.setItem(KEY(project), JSON.stringify(list));
  } catch {
    // not remembered on this device; it still applies now
  }
  listeners.forEach((notify) => notify());
}

export function useSplitPanes(project: string | null): readonly string[] {
  return useSyncExternalStore(
    (notify) => {
      listeners.add(notify);
      return () => listeners.delete(notify);
    },
    () => (project ? read(project) : NONE),
  );
}

export function addSplitPane(project: string, thread: string): void {
  const list = read(project);
  if (!list.includes(thread) && list.length < MAX_SPLIT_PANES) write(project, [...list, thread]);
}

export function removeSplitPane(project: string, thread: string): void {
  write(project, read(project).filter((x) => x !== thread));
}
