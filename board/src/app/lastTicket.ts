import { lastTicketKey } from "./tickets";

// The conversation (ticket) this signed-in user had open last in each project, on this device
// (011 FR-011a). Kept in localStorage; a browser that refuses storage simply forgets it.

export function readLastTicket(user: string, project: string): string | null {
  try {
    return localStorage.getItem(lastTicketKey(user, project));
  } catch {
    return null; // storage unavailable: nothing remembered
  }
}

export function writeLastTicket(user: string, project: string, ticket: string): void {
  try {
    localStorage.setItem(lastTicketKey(user, project), ticket);
  } catch {
    // kept for this page only
  }
}

export function forgetLastTicket(user: string, project: string): void {
  try {
    localStorage.removeItem(lastTicketKey(user, project));
  } catch {
    // nothing to forget
  }
}

// The project this signed-in user opened last, on this device: the pages outside any project
// (Usage, Settings, Projects…) show its pane, not whichever project the service started first.
const lastProjectKey = (user: string): string => `rubban.project.last.${user}`;

export function readLastProject(user: string): string | null {
  try {
    return localStorage.getItem(lastProjectKey(user));
  } catch {
    return null; // storage unavailable: the service's default project
  }
}

export function writeLastProject(user: string, project: string): void {
  try {
    localStorage.setItem(lastProjectKey(user), project);
  } catch {
    // kept for this page only
  }
}
