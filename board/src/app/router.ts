import { useEffect, useState } from "react";

// Clean addresses (011 FR-005a), kept with the History API so Back, Forward, a reload and a pasted
// link all land on the same place: the same conversation, thread and left-pane depth. Project
// pages are the IDs people see; the board's own pages sit under "/-/", which no project can be
// called (a project name never starts with "-"; api, term, i18n, console and assets are refused).
//   /                                  Home: every project, and what needs you across them
//   /<project>                         a project's home (the deck)
//   /<project>/<REF>                   a conversation (ticket), on the thread it started on;
//                                      ?view=terminal: that thread's terminal in the main area
//   /<project>/<REF>-<agent>[-N]       that exact thread (the thread ID shown); an agent with no
//                                      thread there yet: /<project>/<REF>?agent=<agent>
//   /<project>/agents/<agent>          an agent across conversations: its live session ("lead":
//                                      the Lead); /terminal: its terminal (?card=: that launch)
//   /<project>/continue                the conversation this user had open last here (FR-011a)
//   /<project>/history[/<agent>]       every conversation of the project, or of one agent
//   /<project>/settings                the project's settings (owner)
//   /<project>/settings/agents         the project's agents and lead (012 US3; read-only but
//                                      for the owner)
//   ?pane=conversations|agents|open    from when the left pane had tabs (FR-011b); still read, so
//                                      old links land: conversations is the open conversations'
//                                      list in the main area; agents and open show the path's page
//   /-/queue/<project>/<card>          Home with one queue item open (005)
//   ?item=<card or request>            012 US9: on any page, that needs-you item open over it
//                                      (NeedsYouOverlay); Back closes it, the page stays
//   /-/record/<id>                     one conversation's record (its project comes with it)
//   /-/search?q=…  /-/usage?…  /-/users  /-/spaces
//   /-/more                            016: gone with the phone's tabs; an old link lands on Home
//   /-/new-project                     add a project (012 US2; owner): the setup wizard
//   /-/readiness  /-/danger            Settings → Readiness (012 US6) and Danger zone (US8), owner
//   /-/server                          Server settings (015 US3, US4), owner
//   /-/appearance                      Appearance (019 US1): how the board looks, every user
//   /-/setup#<secret>                  the setup link `rub up` prints while there is no owner
//                                      (012 FR-007, research R12): read before every other
//                                      place, signed in or not; the secret never stays in the
//                                      address (setupSecret.ts strips it before the board starts)
// Old "#/…" addresses (and those from before projects) are read once and replaced by their clean
// form (`legacy`); `/-/thread/<thread>` is a thread whose project the shell fills in.

/** What ?pane= names (FR-011b): the open conversations' list, or the path's own page. */
export type Pane = "conversations" | "agents" | "open";

export type Route =
  | { name: "home" }
  | { name: "list"; project: string; pane?: Pane | null }
  | { name: "thread"; project: string | null; thread: string; terminal: boolean; card?: string | null; pane?: Pane | null }
  | { name: "ticket"; project: string; ref: string | null; thread: string | null; pane?: Pane | null; terminal?: boolean }
  | { name: "queue"; project: string; card: string }
  | { name: "history"; project: string | null; thread: string | null }
  | { name: "conversation"; id: string }
  | { name: "settings"; project: string }
  | { name: "manage_agents"; project: string }
  | { name: "search"; query: string }
  | { name: "users" }
  | { name: "spaces" }
  | { name: "new_project" }
  | { name: "readiness" }
  | { name: "danger" }
  | { name: "server" }
  | { name: "appearance" }
  | { name: "setup" }
  | { name: "usage"; query: string };

const ROOM = "room"; // the Lead's thread (live.tsx); "lead" in addresses
const LEAD = "lead"; // never a member's name (config: reserved)
const APP = "-"; // the board's own pages; never a project name
export const SETUP_PATH = `/${APP}/setup`; // service/setup.py PATH: the link `rub up` prints
const PANES: readonly string[] = ["conversations", "agents", "open"];

const agentSeg = (thread: string) => (thread === ROOM ? LEAD : thread);
const threadOfSeg = (agent: string) => (agent === LEAD ? ROOM : agent);
const enc = encodeURIComponent;

function split(path: string): string[] | null {
  try {
    return path.split("/").filter(Boolean).map(decodeURIComponent);
  } catch {
    return null; // a malformed address is just an unknown place, never a crash
  }
}

const paneOf = (q: URLSearchParams): Pane | null => {
  const p = q.get("pane");
  return p && PANES.includes(p) ? (p as Pane) : null;
};

/** The setup link's page (012): exactly /-/setup, a trailing slash allowed. */
export function isSetupPath(pathname: string): boolean {
  return pathname === SETUP_PATH || pathname === `${SETUP_PATH}/`;
}

/** A clean address (path and query) to its place. */
export function parse(pathname: string, search = ""): Route {
  if (isSetupPath(pathname)) return { name: "setup" }; // before every other place (R12)
  const parts = split(pathname);
  if (parts === null || parts.length === 0) return { name: "home" };
  const query = search.replace(/^\?/, "");
  const q = new URLSearchParams(query);
  const pane = paneOf(q);
  const [first = "", second, third, fourth] = parts;
  if (first === APP) {
    if (second === "queue" && third && fourth) return { name: "queue", project: third, card: fourth };
    if (second === "record" && third) return { name: "conversation", id: third };
    if (second === "search") return { name: "search", query };
    if (second === "usage") return { name: "usage", query };
    if (second === "users") return { name: "users" };
    if (second === "spaces") return { name: "spaces" };
    if (second === "new-project") return { name: "new_project" };
    if (second === "readiness") return { name: "readiness" };
    if (second === "danger") return { name: "danger" };
    if (second === "server") return { name: "server" };
    if (second === "appearance") return { name: "appearance" };
    if (second === "more") return { name: "home" }; // 016: what More held is in the sidebar
    if (second === "thread" && third) return thread(null, third, fourth === "terminal", q, pane);
    if (second === "history") return { name: "history", project: null, thread: third ? threadOfSeg(third) : null };
    return { name: "home" };
  }
  const project = first;
  if (second === undefined) return { name: "list", project, ...(pane ? { pane } : {}) };
  if (second === "settings") return third === "agents" ? { name: "manage_agents", project } : { name: "settings", project };
  if (second === "history") return { name: "history", project, thread: third ? threadOfSeg(third) : null };
  if (second === "continue") return { name: "ticket", project, ref: null, thread: null };
  if (second === "agents") {
    if (!third) return { name: "list", project, pane: "agents" };
    return thread(project, third, fourth === "terminal", q, pane);
  }
  const agent = q.get("agent");
  const terminal = q.get("view") === "terminal";
  return { name: "ticket", project, ref: second, thread: agent ? threadOfSeg(agent) : null, ...(pane ? { pane } : {}), ...(terminal ? { terminal } : {}) };
}

function thread(project: string | null, agent: string, terminal: boolean, q: URLSearchParams, pane: Pane | null): Route {
  const card = terminal ? q.get("card") : null;
  return { name: "thread", project, thread: threadOfSeg(agent), terminal, ...(card ? { card } : {}), ...(pane ? { pane } : {}) };
}

/** An address from before clean paths ("#/p/<project>/t/<thread>", "#/c/<id>", …). */
export function legacy(hash: string): Route {
  let parts: string[];
  const [path = "", query = ""] = hash.split("?", 2);
  try {
    parts = path.replace(/^#\/?/, "").split("/").filter(Boolean).map(decodeURIComponent);
  } catch {
    return { name: "home" };
  }
  const inProject = (project: string | null, rest: string[]): Route | null => {
    if (rest[0] === "t" && rest[1]) {
      const terminal = rest[2] === "terminal";
      const card = terminal ? new URLSearchParams(query).get("card") : null;
      return { name: "thread", project, thread: rest[1], terminal, ...(card ? { card } : {}) };
    }
    if (rest[0] === "history") return { name: "history", project, thread: rest[1] ?? null };
    return null;
  };
  const [first, second, third, fourth, fifth] = parts;
  if (first === "p" && second && third === "settings") return { name: "settings", project: second };
  if (first === "p" && second && third === "c")
    return { name: "ticket", project: second, ref: fourth ?? null, thread: fourth ? (fifth ?? null) : null };
  if (first === "p" && second) return inProject(second, parts.slice(2)) ?? { name: "list", project: second };
  if (first === "q" && second && third) return { name: "queue", project: second, card: third };
  if (first === "search") return { name: "search", query };
  if (first === "c" && second) return { name: "conversation", id: second };
  if (first === "users") return { name: "users" };
  if (first === "spaces") return { name: "spaces" };
  if (first === "usage") return { name: "usage", query };
  return inProject(null, parts) ?? { name: "home" };
}

const withQuery = (path: string, q: Record<string, string | null | undefined>) => {
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(q)) if (v) params.set(k, v);
  const s = params.toString();
  return s ? `${path}?${s}` : path;
};

/** The one place an address is made. */
export function href(route: Route): string {
  switch (route.name) {
    case "home":
      return "/";
    case "list":
      return withQuery(`/${enc(route.project)}`, { pane: route.pane });
    case "thread": {
      const base = route.project === null ? `/${APP}/thread` : `/${enc(route.project)}/agents`;
      return withQuery(`${base}/${enc(agentSeg(route.thread))}${route.terminal ? "/terminal" : ""}`, {
        card: route.terminal ? route.card : null,
        pane: route.pane,
      });
    }
    case "ticket":
      if (route.ref === null) return `/${enc(route.project)}/continue`;
      return withQuery(`/${enc(route.project)}/${enc(route.ref)}`, {
        agent: route.thread === null ? null : agentSeg(route.thread),
        pane: route.pane,
        view: route.terminal ? "terminal" : null,
      });
    case "queue":
      return `/${APP}/queue/${enc(route.project)}/${enc(route.card)}`;
    case "history": {
      const base = route.project === null ? `/${APP}/history` : `/${enc(route.project)}/history`;
      return route.thread === null ? base : `${base}/${enc(agentSeg(route.thread))}`;
    }
    case "conversation":
      return `/${APP}/record/${enc(route.id)}`;
    case "settings":
      return `/${enc(route.project)}/settings`;
    case "manage_agents":
      return `/${enc(route.project)}/settings/agents`;
    case "search":
      return route.query ? `/${APP}/search?${route.query}` : `/${APP}/search`;
    case "users":
      return `/${APP}/users`;
    case "spaces":
      return `/${APP}/spaces`;
    case "new_project":
      return `/${APP}/new-project`;
    case "readiness":
      return `/${APP}/readiness`;
    case "danger":
      return `/${APP}/danger`;
    case "server":
      return `/${APP}/server`;
    case "appearance":
      return `/${APP}/appearance`;
    case "setup":
      return SETUP_PATH;
    case "usage":
      return route.query ? `/${APP}/usage?${route.query}` : `/${APP}/usage`;
  }
}

/** Shorthands for links. */
export const homeHref = "/";
export const newProjectHref = href({ name: "new_project" });
export const projectHref = (project: string | null) => (project === null ? "/" : href({ name: "list", project }));
export const threadHref = (project: string | null, thread: string) => href({ name: "thread", project, thread, terminal: false });
export const ticketHref = (project: string, ref: string | null, thread: string | null = null, pane: Pane | null = null) =>
  href({ name: "ticket", project, ref, thread, ...(pane ? { pane } : {}) });
/** 011 FR-011a: into a project's threads, at the conversation this user had open last there. */
export const openProjectHref = (project: string) => ticketHref(project, null);
export const historyHref = (project: string | null, thread: string | null) => href({ name: "history", project, thread });
export const recordHref = (id: string) => href({ name: "conversation", id });

/** The place the address names now (an old "#/…" address read as what it meant). */
export function currentRoute(): Route {
  const { hash, pathname, search } = window.location;
  if (isSetupPath(pathname)) return { name: "setup" }; // its fragment is a secret, never an old address
  if (hash.startsWith("#/")) return legacy(hash);
  return parse(pathname, search);
}

/** The address now, as compared between places (path and query). */
export const currentAddress = () => `${window.location.pathname}${window.location.search}`;

const NAVIGATE = "rubban:navigate";

/** Go to an address of the board: a new history entry, or (replace) this one. */
export function navigate(target: string, replace = false, state: unknown = null): void {
  if (replace) window.history.replaceState(state, "", target);
  else window.history.pushState(state, "", target);
  window.dispatchEvent(new Event(NAVIGATE));
}

/** A replacement keeps the entry's own marks (the console's, a terminal's, an item's): the entry
 *  is the same one, only its address is said more exactly. */
export function go(route: Route, replace = false): void {
  navigate(href(route), replace, replace ? window.history.state : null);
}

/** Open a thread's terminal as its own history entry, so Back (or Close) returns to the thread.
 *  With `card`, that exact launch (a queue item, the context pane), never the first one by name. */
export function openTerminal(project: string | null, thread: string, card?: string | null): void {
  const to = href({ name: "thread", project, thread, terminal: true, card });
  // 009: over the rub console it takes the console's entry (one drawer at a time), so its Close
  // goes to the page, never back into the console (consoleStore.ts, rule 2).
  const overConsole = (window.history.state as { rubbanConsole?: boolean } | null)?.rubbanConsole;
  navigate(to, overConsole === true, { rubbanTerminal: true });
}

/** Close it: step back when we opened it here; otherwise replace the address (a deep link). */
export function closeTerminal(project: string | null, thread: string): void {
  const state = window.history.state as { rubbanTerminal?: boolean } | null;
  if (state?.rubbanTerminal) window.history.back();
  else go({ name: "thread", project, thread, terminal: false }, true);
}

/** 016: the session head's switch, inside a conversation. The same history rules as a thread's
 *  terminal (above), so Back returns to the conversation view and nothing reloads. */
export function openTicketTerminal(route: Extract<Route, { name: "ticket" }>): void {
  const overConsole = (window.history.state as { rubbanConsole?: boolean } | null)?.rubbanConsole;
  navigate(href({ ...route, terminal: true }), overConsole === true, { rubbanTerminal: true });
}

export function closeTicketTerminal(route: Extract<Route, { name: "ticket" }>): void {
  const state = window.history.state as { rubbanTerminal?: boolean } | null;
  if (state?.rubbanTerminal) window.history.back();
  else go({ ...route, terminal: false }, true);
}

/** Every place change: Back and Forward (popstate) and the board's own (navigate). */
export function onPlaceChange(listener: () => void): () => void {
  window.addEventListener("popstate", listener);
  window.addEventListener(NAVIGATE, listener);
  return () => {
    window.removeEventListener("popstate", listener);
    window.removeEventListener(NAVIGATE, listener);
  };
}

/** A press on a link of the board stays in the page: the address changes, nothing reloads. The
 *  service's own paths (files, attachments, the terminal) and anything asked to open elsewhere
 *  (another tab, a download, a modifier key) are left to the browser. */
function onLinkClick(e: MouseEvent): void {
  if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  const a = e.target instanceof Element ? e.target.closest("a[href]") : null;
  if (!(a instanceof HTMLAnchorElement) || (a.target && a.target !== "_self") || a.hasAttribute("download")) return;
  const url = new URL(a.href, window.location.href);
  if (url.origin !== window.location.origin || /^\/(api|term|i18n|console|assets)(\/|$)/.test(url.pathname)) return;
  if (url.pathname === window.location.pathname && url.search === window.location.search && url.hash) return; // in-page
  e.preventDefault();
  const item = url.pathname === window.location.pathname ? itemOf(url.search) : null;
  if (item !== null && withItem(`${url.pathname}${url.search}`, null) === withItem(currentAddress(), null)) {
    openItem(item); // the same page with an item over it (US9): Back closes it
    return;
  }
  navigate(`${url.pathname}${url.search}`);
}

// 012 US9 (FR-040, FR-041): a needs-you item open over the page the user is on. The page's own
// address is kept as it is, with ?item= added, so Back closes the overlay and nothing reloads.
const ITEM = "item";
type ItemState = { rubbanItem?: boolean } | null;

/** The needs-you item an address names (`?item=`), if any. */
export function itemOf(search: string): string | null {
  return new URLSearchParams(search.replace(/^\?/, "")).get(ITEM) || null;
}

/** An address with `?item=` set to `id` (null: removed); its path and other parameters kept. */
export function withItem(address: string, id: string | null): string {
  const at = address.indexOf("?");
  const path = at < 0 ? address : address.slice(0, at);
  const q = new URLSearchParams(at < 0 ? "" : address.slice(at + 1));
  if (id === null) q.delete(ITEM);
  else q.set(ITEM, id);
  const s = q.toString();
  return s ? `${path}?${s}` : path;
}

/** The current page with that item open over it (the address's own link form). */
export const itemHref = (id: string) => withItem(currentAddress(), id);

/** Open an item over the page: its own history entry (so Back closes it); an item already open
 *  is replaced by this one (the next item), never stacked. */
export function openItem(id: string): void {
  const open = itemOf(window.location.search) !== null;
  const state = open ? (window.history.state as unknown) : { ...((window.history.state as object | null) ?? {}), rubbanItem: true };
  navigate(withItem(currentAddress(), id), open, state);
}

// A step back from the overlay lands a moment later, and two in that moment go back two entries,
// past the page (an answer's advance and a Close, or a second summary): the owner stays on the
// page they answered from (SC-011), so while one is under way a close only drops ?item= from the
// entry it is still on.
let leaving = false;
if (typeof window !== "undefined") window.addEventListener("popstate", () => (leaving = false));

/** Close the overlay: step back when it was opened here; otherwise (a pasted link, or a step
 *  back already under way) drop ?item=. Nothing open: nothing to do, never a step back. */
export function closeItem(): void {
  if (itemOf(window.location.search) === null) return;
  const state = window.history.state as ItemState;
  if (state?.rubbanItem && !leaving) {
    leaving = true;
    window.history.back();
  } else navigate(withItem(currentAddress(), null), true, state?.rubbanItem ? { ...state, rubbanItem: false } : state);
}

/** The item open over the page now, following Back, Forward and the board's own navigation. */
export function useItem(): string | null {
  const [item, setItem] = useState(() => itemOf(window.location.search));
  useEffect(() => onPlaceChange(() => setItem(itemOf(window.location.search))), []);
  return item;
}

let installed = false;

export function useRoute(): Route {
  const [route, setRoute] = useState(() => currentRoute());
  useEffect(() => {
    if (!installed) {
      installed = true;
      // Capture: before any handler inside (a dialog's) stops the click on its way up. A link's own
      // handler still runs (closing its menu); none of the board's cancels a page link.
      document.addEventListener("click", onLinkClick, true);
    }
    // An old "#/…" address: replaced once by its clean form (FR-005a).
    if (window.location.hash.startsWith("#/")) navigate(href(currentRoute()), true, window.history.state);
    return onPlaceChange(() => setRoute(currentRoute()));
  }, []);
  return route;
}
