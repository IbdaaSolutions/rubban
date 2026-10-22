import type { ProjectSummary } from "../api";
import { useLive } from "./live";

// 010 FR-014: one count of what needs you, for the header's pill (and the page title) and the
// phone's Needs you tab, so the two never disagree. It is the set Home's queue lists: every
// project's needs-you items, by the service's own rule. Until the project summaries arrive it is
// unknown (null) and nothing is shown: a count of only the project on screen would first say one
// number and then another, and "All clear" would be a guess (Constitution V). Offline, nothing is
// counted either: the last known state is not current (V, XII).
export function needsYouCount(projects: readonly ProjectSummary[] | null, online: boolean): number | null {
  if (!online || projects === null) return null;
  return projects.reduce((n, p) => n + p.needs_you, 0);
}

export function useNeedsYouCount(): number | null {
  const { projects, online } = useLive();
  return needsYouCount(projects, online);
}
