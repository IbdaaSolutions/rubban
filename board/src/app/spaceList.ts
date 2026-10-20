import { useEffect, useState, useSyncExternalStore } from "react";

import { api, type ProjectSummary, type Space } from "../api";
import { useLive } from "./live";

// Spaces (002 US7, FR-060, FR-061): one shared copy of the space list for the switcher, Home,
// search and the management page, read again whenever the live summary's spaces revision moves
// (any change to spaces, a rename or an empty space included), whenever a project's space changes,
// and after a change made here. A space is organisation only: grouping and filtering.
// Projects in no space are listed last, plainly; a filter of one space hides the others' projects
// only from what the viewer chose to look at, never from the counts they asked for.

export type SpaceList = { spaces: Space[]; unassigned: string[] };

let list: SpaceList | null = null;
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((l) => l());

/** Read the list again; a failed read keeps the last one (grouping then falls back to names). */
export function reloadSpaces(): Promise<void> {
  return api.spaces().then(
    (r) => {
      // A service without spaces (or an unexpected answer) leaves projects ungrouped, never broken.
      if (!Array.isArray(r.spaces) || !Array.isArray(r.unassigned)) return;
      list = r;
      emit();
    },
    () => undefined,
  );
}

/** For tests: forget the shared list and the chosen filter. */
export function resetSpaces(): void {
  list = null;
  filter = "";
  emit();
}

const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => listeners.delete(l);
};

/** The space list, read again when the spaces revision moves or a project changes space. */
export function useSpaces(): SpaceList | null {
  const { projects, spacesRevision } = useLive();
  const shown = useSyncExternalStore(subscribe, () => list);
  const moved = (projects ?? []).map((p) => `${p.project}\u0000${p.space ?? ""}`).join("\u0001");
  useEffect(() => {
    void reloadSpaces();
  }, [moved, spacesRevision]);
  return shown;
}

/** The filter value for projects in no space; a space name never holds ":". */
export const NO_SPACE = ":none";

const KEY = "rubban.space";
const readFilter = () => {
  try {
    return window.localStorage.getItem(KEY) ?? "";
  } catch {
    return "";
  }
};
let filter = readFilter();

/** The chosen space filter ("" for every space), shared by Home and the switcher, kept per device. */
export function useSpaceFilter(): [string, (value: string) => void] {
  const value = useSyncExternalStore(subscribe, () => filter);
  const [set] = useState(() => (next: string) => {
    filter = next;
    try {
      window.localStorage.setItem(KEY, next);
    } catch {
      // a browser that keeps nothing still filters for this visit
    }
    emit();
  });
  return [value, set];
}

/** Which space a project is in: the summary says so; otherwise the space list does. */
export function spaceOf(p: ProjectSummary, spaces: SpaceList | null): string | null {
  if (p.space !== undefined) return p.space;
  return spaces?.spaces.find((s) => s.projects.includes(p.project))?.name ?? null;
}

export interface SpaceGroup {
  name: string | null; // null: projects in no space
  title: string | null; // null when the space list could not be read: its name stands in
  projects: ProjectSummary[];
}

/** Projects grouped in the spaces' own order, projects in no space last. Empty groups are left out. */
export function groupBySpace(projects: ProjectSummary[], spaces: SpaceList | null): SpaceGroup[] {
  const groups = new Map<string | null, SpaceGroup>();
  for (const s of spaces?.spaces ?? []) groups.set(s.name, { name: s.name, title: s.title, projects: [] });
  for (const p of projects) {
    const name = spaceOf(p, spaces);
    if (name === null) continue;
    let g = groups.get(name);
    if (!g) {
      g = { name, title: null, projects: [] };
      groups.set(name, g);
    }
    g.projects.push(p);
  }
  const none = projects.filter((p) => spaceOf(p, spaces) === null);
  const out = [...groups.values()].filter((g) => g.name !== null && g.projects.length > 0);
  return none.length > 0 ? [...out, { name: null, title: null, projects: none }] : out;
}

/** Whether a project passes the chosen filter. */
export function inFilter(p: ProjectSummary, value: string, spaces: SpaceList | null): boolean {
  if (value === "") return true;
  const name = spaceOf(p, spaces);
  return value === NO_SPACE ? name === null : name === value;
}

/** A filter naming a space that no longer exists shows every space, not an empty page. */
export function shownFilter(value: string, spaces: SpaceList | null): string {
  if (value === "" || value === NO_SPACE || spaces === null) return value;
  return spaces.spaces.some((s) => s.name === value) ? value : "";
}
