/// <reference types="node" />
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { expect, test } from "vitest";

import { ApiError, type CardData, type NeedsYouItem, type ProjectSummary, type RosterAgent, type RosterState, type TicketItem, type WriteState } from "../../src/api";
import { busyOf } from "../../src/app/AgentChoice";
import { entryId, queueOf } from "../../src/app/Queue";
import { permissionKeys, reopens } from "../../src/app/LeftPane";
import { sharedSignature } from "../../src/app/sharedDismissed";
import { href, itemOf, legacy, parse, withItem } from "../../src/app/router";
import { overlayView } from "../../src/app/NeedsYouOverlay";
import {
  aboutKey,
  agentGlyph,
  agentStateKey,
  lastTicketKey,
  openingTicket,
  otherMembers,
  parseRef,
  rosterAgent,
  rosterOrder,
  ticketCard,
  titleSourceKey,
} from "../../src/app/tickets";

// 011 T014: the board's pure ticket helpers. A ticket is a "conversation" on the board.

const agent = (over: Partial<RosterAgent> = {}): RosterAgent => ({
  agent: "",
  former_member: false,
  address: "HA-3",
  thread_ref: "",
  thread_id: "HA-3",
  conversation: "c-lead",
  card: null,
  state: "stopped",
  added_by: "start",
  added_how: "started",
  added_at: "2026-10-22T10:00:00.000+00:00",
  removed_at: null,
  ...over,
});

test("parseRef reads what the service reads", () => {
  expect(parseRef("3")).toEqual({ prefix: null, number: 3, thread: null });
  expect(parseRef(" ha-3 ")).toEqual({ prefix: "HA", number: 3, thread: null });
  expect(parseRef("HA-1083-site")).toEqual({ prefix: "HA", number: 1083, thread: "site" });
  expect(parseRef("HA-3-site-2")).toEqual({ prefix: "HA", number: 3, thread: "site-2" });
  expect(parseRef("HA-3-lead-2")).toEqual({ prefix: "HA", number: 3, thread: "lead-2" });
  // A thread suffix needs a prefix; a suffix is lower case; nothing else is a reference.
  for (const bad of ["3-site", "HA-3-Site", "", "HA-", "HA-x", "TOOLONG-3", "HA-3-", "HA-3--x", "1234567890", "HA 3"])
    expect(parseRef(bad), bad).toBeNull();
});

test("rosterOrder: the agent it started on first, then by when they joined; removed left out", () => {
  const t: Pick<TicketItem, "roster" | "started_agent"> = {
    started_agent: "app",
    roster: [
      agent({ agent: "", added_at: "2026-10-22T10:05:00Z", added_by: "user", added_how: "choice" }),
      agent({ agent: "site", added_at: "2026-10-22T10:01:00Z", added_by: "user", added_how: "mention" }),
      agent({ agent: "app", added_at: "2026-10-22T10:09:00Z" }),
      agent({ agent: "docs", added_at: "2026-10-22T10:00:00Z", removed_at: "2026-10-22T10:30:00Z", state: "removed" }),
    ],
  };
  expect(rosterOrder(t).map((a) => a.agent)).toEqual(["app", "site", ""]);
  // Joined at the same moment: as the service listed them.
  const same = { started_agent: "", roster: [agent(), agent({ agent: "b", added_at: "x" }), agent({ agent: "a", added_at: "x" })] };
  expect(rosterOrder(same).map((a) => a.agent)).toEqual(["", "b", "a"]);
});

test("otherMembers lists configured members not taking part, in workspace order", () => {
  const t = { roster: [agent(), agent({ agent: "site" }), agent({ agent: "docs", removed_at: "x", state: "removed" })] };
  expect(otherMembers(["app", "site", "docs", "infra"], t)).toEqual(["app", "docs", "infra"]);
});

test("rosterAgent maps live thread names (room is the lead) to taking-part rows only", () => {
  const t = { roster: [agent(), agent({ agent: "site" }), agent({ agent: "docs", removed_at: "x", state: "removed" })] };
  expect(rosterAgent(t, "room")?.agent).toBe("");
  expect(rosterAgent(t, "site")?.agent).toBe("site");
  expect(rosterAgent(t, "docs")).toBeNull();
  expect(rosterAgent(null, "room")).toBeNull();
});

test("ticketCard is the launch running for this ticket only, never the member's other session", () => {
  const cards = [{ id: "k-other", name: "site" }, { id: "k-here", name: "site" }] as CardData[];
  expect(ticketCard(cards, agent({ agent: "site", card: "k-here" }))?.id).toBe("k-here");
  expect(ticketCard(cards, agent({ agent: "site", card: null, state: "busy_elsewhere" }))).toBeNull();
  expect(ticketCard(cards, agent({ agent: "site", card: "k-gone" }))).toBeNull();
  expect(ticketCard(null, agent({ card: "k-here" }))).toBeNull();
});

test("every roster state has its own word, in every locale; a new one reads as unknown", () => {
  const states: RosterState[] = ["running", "starting", "stopped", "not_started", "busy_elsewhere", "removed"];
  const keys = states.map((state) => agentStateKey({ state }));
  expect(new Set(keys).size).toBe(states.length);
  expect(agentStateKey({ state: "paused" as RosterState })).toBe("roster.state.unknown");
  expect(agentGlyph({ state: "paused" as RosterState })).toBe("unknown");
  const sources = ["first_message", "session", "user", "migrated", "later"].map(titleSourceKey);
  for (const code of ["en", "ar"]) {
    const catalogue = JSON.parse(readFileSync(join(process.cwd(), "..", "i18n", code, "board.json"), "utf-8")) as Record<string, unknown>;
    const at = (key: string) => key.split(".").reduce<unknown>((o, k) => (o as Record<string, unknown> | undefined)?.[k], catalogue);
    for (const key of [...keys, "roster.state.unknown", ...sources]) expect(typeof at(key), `${code}: ${key}`).toBe("string");
  }
});

test("openingTicket: the remembered one in this project, else the newest open one, else none", () => {
  const items = [
    { id: "t1", project: "harbour", state: "open" as const, last_activity_at: "2026-10-20T00:00:00Z" },
    { id: "t2", project: "harbour", state: "open" as const, last_activity_at: "2026-10-22T00:00:00Z" },
    { id: "t3", project: "harbour", state: "closed" as const, last_activity_at: "2026-10-23T00:00:00Z" },
  ];
  expect(openingTicket({ id: "t1", project: "harbour" }, "harbour", items)).toBe("t1");
  expect(openingTicket({ id: "x", project: "atlas" }, "harbour", items)).toBe("t2"); // another project's: not here
  expect(openingTicket(null, "harbour", items)).toBe("t2");
  expect(openingTicket(null, "harbour", [])).toBeNull();
  expect(lastTicketKey("u1", "harbour")).toBe("rubban.ticket.last.u1.harbour");
});

test("clean addresses (FR-005a) round-trip, odd and Arabic project names included", () => {
  const round = (address: string) => {
    const [path = "", query = ""] = address.split("?");
    return href(parse(path, query));
  };
  for (const a of [
    "/harbour",
    "/harbour/HA-3",
    "/harbour/HA-3-site",
    "/harbour/HA-3-site-2",
    "/harbour/HA-3?agent=docs",
    "/harbour/HA-3-site?pane=open",
    "/harbour/HA-3?pane=conversations",
    "/harbour/agents/lead",
    "/harbour/agents/site?pane=agents",
    "/harbour/agents/site/terminal?card=k1",
    "/harbour/continue",
    "/harbour/history",
    "/harbour/history/lead",
    "/harbour/settings",
    "/harbour?pane=conversations",
    "/-/record/0b5c",
    "/-/queue/harbour/k1",
    "/-/search?q=prices",
    "/-/usage?range=7d",
    "/-/users",
    "/-/spaces",
    "/-/new-project",
    "/-/more",
    "/",
  ])
    expect(round(a), a).toBe(a);
  // 012: the setup wizard's page is the board's own, never a project called "new-project".
  expect(parse("/-/new-project")).toEqual({ name: "new_project" });
  // Odd names are percent-encoded once, and read back as they were.
  for (const name of ["مرفأ", "a b", "x/y", "50%", "ha?#"]) {
    const route = { name: "ticket" as const, project: name, ref: "HA-1", thread: null };
    const made = href(route);
    expect(made.startsWith(`/${encodeURIComponent(name)}/`)).toBe(true);
    expect(parse(made)).toEqual(route);
  }
  expect(parse("/harbour/HA-3-site")).toEqual({ name: "ticket", project: "harbour", ref: "HA-3-site", thread: null });
  expect(parse("/harbour/agents/lead")).toEqual({ name: "thread", project: "harbour", thread: "room", terminal: false });
  expect(parse("/harbour/HA-3", "?pane=nonsense")).toEqual({ name: "ticket", project: "harbour", ref: "HA-3", thread: null });
});

test("old hash addresses read as their clean place, once", () => {
  const clean = (hash: string) => href(legacy(hash));
  expect(clean("#/p/harbour")).toBe("/harbour");
  expect(clean("#/p/harbour/t/room")).toBe("/harbour/agents/lead");
  expect(clean("#/p/harbour/t/site/terminal?card=k1")).toBe("/harbour/agents/site/terminal?card=k1");
  expect(clean("#/p/harbour/c/HA-3")).toBe("/harbour/HA-3");
  expect(clean("#/p/harbour/c/HA-3/site")).toBe("/harbour/HA-3?agent=site");
  expect(clean("#/p/harbour/c")).toBe("/harbour/continue");
  expect(clean("#/p/harbour/history/room")).toBe("/harbour/history/lead");
  expect(clean("#/c/0b5c")).toBe("/-/record/0b5c");
  expect(clean("#/q/harbour/k1")).toBe("/-/queue/harbour/k1");
  expect(clean("#/search?q=x")).toBe("/-/search?q=x");
  expect(clean("#/")).toBe("/");
});

// 011 T024: a busy agent's refusal, and the Lead's requests in the queue.

test("busyOf reads a busy agent or a full folder with its holders; anything else is not a choice", () => {
  const holders = [{ conversation: "c2", ref: "HA-2", title: "Prices", project: "harbour" }];
  expect(busyOf(new ApiError(409, "busy_elsewhere", { member: "app", holders }))).toEqual({ code: "busy_elsewhere", agent: "app", holders });
  expect(busyOf(new ApiError(409, "folder_held", { holders }), "site")).toEqual({ code: "folder_held", agent: "site", holders });
  expect(busyOf(new ApiError(409, "folder_held", { conversation: "c2" }))).toBeNull(); // before conversations: its own way out
  expect(busyOf(new ApiError(409, "running", {}))).toBeNull();
  expect(busyOf(new Error("x"))).toBeNull();
});

test("the queue: permissions first, then the Lead's requests, then the rest; a request is named by its id", () => {
  const card = (name: string, lane: "waiting_on_me" | "ready_to_review", at: string) => ({
    name, kind: "member_session" as const, lane, card: `k-${name}`, reason: null, error: false, observed_at: at,
  });
  const p = {
    project: "harbour",
    needs_you_items: [
      card("studio", "ready_to_review", "2026-10-22T10:00:00Z"),
      { kind: "agent_request" as const, request: "rq1", ticket: "t3", ref: "HA-3", title: "", agent: "docs", requested_at: "2026-10-22T09:00:00Z", holders: [] },
      card("site", "waiting_on_me", "2026-10-22T11:00:00Z"),
    ],
  } as unknown as ProjectSummary;
  const q = queueOf([p]);
  expect(q.map((e) => e.kind)).toEqual(["permission", "agent_request", "reply"]);
  expect(q.map(entryId)).toEqual(["k-site", "rq1", "k-studio"]);
});

test("012 US9: an item over the page keeps the page's address; answered here moves on, elsewhere says so", () => {
  // ?item= is added to and dropped from the page's own address, nothing else of it changing.
  expect(withItem("/harbour/HA-3?agent=docs", "rq1")).toBe("/harbour/HA-3?agent=docs&item=rq1");
  expect(withItem("/harbour/HA-3?agent=docs&item=rq1", null)).toBe("/harbour/HA-3?agent=docs");
  expect(itemOf("?pane=open&item=k-site")).toBe("k-site");
  expect(parse("/harbour/HA-3", "?item=rq1")).toEqual(parse("/harbour/HA-3", ""));
  const card = (name: string, lane: "waiting_on_me" | "ready_to_review") => ({
    name, kind: "member_session" as const, lane, card: `k-${name}`, reason: null, error: false, observed_at: "2026-10-22T10:00:00Z",
  });
  const request = { kind: "agent_request" as const, request: "rq1", ticket: "t3", ref: "HA-3", title: "", agent: "docs", requested_at: "2026-10-22T09:00:00Z", holders: [] };
  const all = queueOf([{ project: "harbour", needs_you_items: [request, card("site", "waiting_on_me"), card("studio", "ready_to_review")] } as unknown as ProjectSummary]);
  const shown = overlayView(all, "rq1", null, false);
  expect(shown).toMatchObject({ kind: "item", index: 1, total: 3 });
  const rest = all.filter((e) => entryId(e) !== "rq1");
  const seen = shown.kind === "item" ? shown.entry : null;
  // Answered here: the next item, 1 of 2; the last one answered: none, the overlay closes.
  expect(overlayView(rest, "rq1", seen, true)).toMatchObject({ kind: "advance", next: { item: { card: "k-site" } } });
  expect(overlayView([], "rq1", seen, true)).toEqual({ kind: "advance", next: null });
  // Answered elsewhere or expired: no longer needs you, no action, the next one offered (FR-043).
  expect(overlayView(rest, "rq1", seen, false)).toMatchObject({ kind: "gone", entry: seen, total: 2 });
  // A reply read here stays readable once it left the queue by being read.
  const reply = all.find((e) => e.kind === "reply") ?? null;
  expect(overlayView(rest.filter((e) => e !== reply), "k-studio", reply, false)).toEqual({ kind: "held", entry: reply });
  expect(overlayView(null, "rq1", null, false)).toEqual({ kind: "loading" });
});

test("the lead's state words are its own keys (in Arabic they agree with the lead session)", () => {
  expect(agentStateKey({ state: "running", agent: "" })).toBe("roster.state.running_lead");
  expect(agentStateKey({ state: "running", agent: "api" })).toBe("roster.state.running");
  expect(agentStateKey({ state: "paused" as RosterState, agent: "" })).toBe("roster.state.unknown_lead");
});

test("sentences about the Lead use its own keys, present in every locale (XI-b)", () => {
  const sentences = ["choice.title", "choice.holders", "roster.busy_in"] as const;
  const leaf = (o: unknown, key: string): unknown => key.split(".").reduce<unknown>((n, k) => (n as Record<string, unknown> | undefined)?.[k], o);
  for (const locale of ["en", "ar"]) {
    const catalogue = JSON.parse(readFileSync(join(process.cwd(), "..", "i18n", locale, "board.json"), "utf-8")) as unknown;
    for (const key of sentences) {
      expect(aboutKey(key, "api")).toBe(key);
      expect(aboutKey(key, "")).toBe(`${key}_lead`);
      expect(typeof leaf(catalogue, aboutKey(key, ""))).toBe("string");
    }
  }
  // Arabic: the Lead (القائدة) is feminine, a member agent masculine.
  const ar = JSON.parse(readFileSync(join(process.cwd(), "..", "i18n", "ar", "board.json"), "utf-8")) as unknown;
  expect(leaf(ar, "choice.title_lead")).not.toBe(leaf(ar, "choice.title"));
});

test("folded Needs you opens again only for a permission request that was not waiting then (FR-018a)", () => {
  const item = (card: string, lane: NeedsYouItem["lane"], at: string) =>
    ({ name: card, kind: "member_session", lane, card, reason: null, observed_at: at }) as NeedsYouItem;
  const then = permissionKeys([item("k1", "waiting_on_me", "t1"), item("k2", "ready_to_review", "t1")]);
  expect(then).toEqual(["k1:t1"]); // only what asks for permission
  expect(permissionKeys(null)).toBeNull(); // not known yet: nothing decided
  expect(reopens(then ?? [], ["k1:t1"])).toBe(false); // the same request, after a reload
  expect(reopens(then ?? [], [])).toBe(false); // answered meanwhile
  expect(reopens(then ?? [], ["k1:t2"])).toBe(true); // the same session asks again
  expect(reopens(then ?? [], ["k1:t1", "k3:t3"])).toBe(true); // another session asks
});

test("a dismissed shared-folder warning comes back when its situation changes (FR-023)", () => {
  const o = (conversation: string, write_state: WriteState) => ({ conversation, agent: "app", ref: null, title: null, write_state, since: null });
  const then = sharedSignature({ others: [o("c2", "may_change"), o("c1", "read_only")] });
  expect(sharedSignature({ others: [o("c1", "read_only"), o("c2", "may_change")] })).toBe(then); // order is not a change
  expect(sharedSignature({ others: [o("c1", "read_only"), o("c2", "changing_now")] })).not.toBe(then);
  expect(sharedSignature({ others: [o("c1", "read_only"), o("c2", "may_change"), o("c3", "unknown")] })).not.toBe(then);
});
