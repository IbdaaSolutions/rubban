import { useEffect, useState } from "react";

// Hash routes keep the user's place across Back and reload (FR-093). Phones stack them:
// Home → project → list → conversation (002 US3).
//   #/                              Home: every project, and what needs you across them
//   #/p/<project>                   a project: its thread list (on wider screens the room beside it)
//   #/p/<project>/t/<thread>        a thread ("room" for the lead, otherwise a member name)
//   #/p/<project>/t/<thread>/terminal   that thread's session terminal, over the board
//                                   (?card=<launch id>: that exact launch, 005 research R2)
//   #/q/<project>/<card>            Home with one queue item open (005)
//   #/more                          the phone's More screen (005)
//   #/p/<project>/history           every conversation of the project ("Former members" apart)
//   #/p/<project>/history/<thread>  the conversations of one member, or of the lead ("room")
//   #/c/<id>                        one conversation's record (its project comes with it)
//   #/p/<project>/settings          the project's settings (owner)
//   #/search?q=…&project=…          search across projects (the query stays in the address)
//   #/users                         user management (owner)
//   #/spaces                        spaces: group projects (owner)
//   #/usage?range=…&project=…       usage (008): the filters stay in the address
// Addresses from before projects (#/t/…, #/history/…) still work: project is null and the
// shell replaces them with the same place in the project being viewed.
export type Route =
  | { name: "home" }
  | { name: "list"; project: string }
  | { name: "thread"; project: string | null; thread: string; terminal: boolean; card?: string | null }
  | { name: "queue"; project: string; card: string }
  | { name: "more" }
  | { name: "history"; project: string | null; thread: string | null }
  | { name: "conversation"; id: string }
  | { name: "settings"; project: string }
  | { name: "search"; query: string }
  | { name: "users" }
  | { name: "spaces" }
  | { name: "usage"; query: string };

function inProject(project: string | null, parts: string[], query = ""): Route | null {
  if (parts[0] === "t" && parts[1]) {
    const terminal = parts[2] === "terminal";
    const card = terminal ? new URLSearchParams(query).get("card") : null;
    return { name: "thread", project, thread: parts[1], terminal, ...(card ? { card } : {}) };
  }
  if (parts[0] === "history") return { name: "history", project, thread: parts[1] ?? null };
  return null;
}

export function parse(hash: string): Route {
  let parts: string[];
  const [path = "", query = ""] = hash.split("?", 2);
  try {
    parts = path.replace(/^#\/?/, "").split("/").filter(Boolean).map(decodeURIComponent);
  } catch {
    return { name: "home" }; // a malformed address is just an unknown place, never a crash
  }
  if (parts[0] === "p" && parts[1] && parts[2] === "settings") return { name: "settings", project: parts[1] };
  if (parts[0] === "p" && parts[1]) return inProject(parts[1], parts.slice(2), query) ?? { name: "list", project: parts[1] };
  if (parts[0] === "q" && parts[1] && parts[2]) return { name: "queue", project: parts[1], card: parts[2] };
  if (parts[0] === "more") return { name: "more" };
  if (parts[0] === "search") return { name: "search", query };
  if (parts[0] === "c" && parts[1]) return { name: "conversation", id: parts[1] };
  if (parts[0] === "users") return { name: "users" };
  if (parts[0] === "spaces") return { name: "spaces" };
  if (parts[0] === "usage") return { name: "usage", query };
  return inProject(null, parts) ?? { name: "home" };
}

const p = (project: string | null) => (project === null ? "#" : `#/p/${encodeURIComponent(project)}`);

export function href(route: Route): string {
  if (route.name === "list") return `${p(route.project)}`;
  if (route.name === "thread")
    return `${p(route.project)}/t/${encodeURIComponent(route.thread)}${route.terminal ? "/terminal" : ""}${
      route.terminal && route.card ? `?card=${encodeURIComponent(route.card)}` : ""
    }`;
  if (route.name === "queue") return `#/q/${encodeURIComponent(route.project)}/${encodeURIComponent(route.card)}`;
  if (route.name === "more") return "#/more";
  if (route.name === "history")
    return route.thread === null ? `${p(route.project)}/history` : `${p(route.project)}/history/${encodeURIComponent(route.thread)}`;
  if (route.name === "conversation") return `#/c/${encodeURIComponent(route.id)}`;
  if (route.name === "settings") return `${p(route.project)}/settings`;
  if (route.name === "search") return route.query ? `#/search?${route.query}` : "#/search";
  if (route.name === "users") return "#/users";
  if (route.name === "spaces") return "#/spaces";
  if (route.name === "usage") return route.query ? `#/usage?${route.query}` : "#/usage";
  return "#/";
}

/** Shorthands for links inside a project. */
export const projectHref = (project: string | null) => (project === null ? "#/" : href({ name: "list", project }));
export const threadHref = (project: string | null, thread: string) =>
  href({ name: "thread", project, thread, terminal: false });
export const historyHref = (project: string | null, thread: string | null) => href({ name: "history", project, thread });

export function go(route: Route, replace = false): void {
  const target = href(route);
  if (replace) window.history.replaceState(null, "", target);
  else window.location.hash = target;
  if (replace) window.dispatchEvent(new HashChangeEvent("hashchange"));
}

/** Open a thread's terminal as its own history entry, so Back (or Close) returns to the thread.
 *  With `card`, that exact launch (a queue item, the context pane), never the first one by name. */
export function openTerminal(project: string | null, thread: string, card?: string | null): void {
  const to = href({ name: "thread", project, thread, terminal: true, card });
  // 009: over the rub console it takes the console's entry (one drawer at a time), so its Close
  // goes to the page, never back into the console (consoleStore.ts, rule 2).
  if ((window.history.state as { rubbanConsole?: boolean } | null)?.rubbanConsole)
    window.history.replaceState({ rubbanTerminal: true }, "", to);
  else window.history.pushState({ rubbanTerminal: true }, "", to);
  window.dispatchEvent(new HashChangeEvent("hashchange"));
}

/** Close it: step back when we opened it here; otherwise replace the address (a deep link). */
export function closeTerminal(project: string | null, thread: string): void {
  const state = window.history.state as { rubbanTerminal?: boolean } | null;
  if (state?.rubbanTerminal) window.history.back();
  else go({ name: "thread", project, thread, terminal: false }, true);
}

export function useRoute(): Route {
  const [route, setRoute] = useState(() => parse(window.location.hash));
  useEffect(() => {
    const onChange = () => setRoute(parse(window.location.hash));
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return route;
}
