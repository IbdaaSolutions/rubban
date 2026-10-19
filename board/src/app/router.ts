import { useEffect, useState } from "react";

// Hash routes keep the user's place across Back and reload (FR-093):
//   #/                  the thread list (on phones; on wider screens the room opens beside it)
//   #/t/<thread>        a thread ("room" for the lead, otherwise a member name)
//   #/t/<thread>/terminal   that thread's session terminal, over the board
//   #/users             user management (owner)
export type Route =
  | { name: "list" }
  | { name: "thread"; thread: string; terminal: boolean }
  | { name: "users" };

export function parse(hash: string): Route {
  let parts: string[];
  try {
    parts = hash.replace(/^#\/?/, "").split("/").filter(Boolean).map(decodeURIComponent);
  } catch {
    return { name: "list" }; // a malformed address is just an unknown place, never a crash
  }
  if (parts[0] === "t" && parts[1]) return { name: "thread", thread: parts[1], terminal: parts[2] === "terminal" };
  if (parts[0] === "users") return { name: "users" };
  return { name: "list" };
}

export function href(route: Route): string {
  if (route.name === "thread")
    return `#/t/${encodeURIComponent(route.thread)}${route.terminal ? "/terminal" : ""}`;
  if (route.name === "users") return "#/users";
  return "#/";
}

export function go(route: Route, replace = false): void {
  const target = href(route);
  if (replace) window.history.replaceState(null, "", target);
  else window.location.hash = target;
  if (replace) window.dispatchEvent(new HashChangeEvent("hashchange"));
}

/** Open a thread's terminal as its own history entry, so Back (or Close) returns to the thread. */
export function openTerminal(thread: string): void {
  window.history.pushState({ rubbanTerminal: true }, "", href({ name: "thread", thread, terminal: true }));
  window.dispatchEvent(new HashChangeEvent("hashchange"));
}

/** Close it: step back when we opened it here; otherwise replace the address (a deep link). */
export function closeTerminal(thread: string): void {
  const state = window.history.state as { rubbanTerminal?: boolean } | null;
  if (state?.rubbanTerminal) window.history.back();
  else go({ name: "thread", thread, terminal: false }, true);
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
