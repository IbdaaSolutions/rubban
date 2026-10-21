/// <reference types="node" />
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { act, cleanup, render, screen, within } from "@testing-library/react";
import i18next from "i18next";
import { initReactI18next } from "react-i18next";
import { afterEach, beforeAll, expect, test, vi } from "vitest";

import { fireEvent, waitFor } from "@testing-library/react";

import type { CardData, ConversationItem, RoomMessage } from "../../src/api";
import { ConversationActions, destination, followWhenRunning } from "../../src/app/ConversationActions";
import { ConversationState } from "../../src/components/ConversationState";
import { Conversation, mergeNewest, prunedSince } from "../../src/app/Conversation";
import { LiveContext, type Live } from "../../src/app/live";
import { NewConversationDialog } from "../../src/app/NewConversation";
import { useLiveRefresh } from "../../src/app/refresh";
import { Thread } from "../../src/app/Thread";
import { ThreadList } from "../../src/app/ThreadList";
import { INTERPOLATION } from "../../src/i18n";

// G003: history views follow the live feed (throttled), and the live thread says when retention
// shortened its record (FR-006). The demo has no running conversation that retention shortened,
// so the live-thread notice is proved here, with the real catalogue.
const en = JSON.parse(readFileSync(join(process.cwd(), "..", "i18n", "en", "board.json"), "utf-8")) as object;

beforeAll(async () => {
  await i18next.use(initReactI18next).init({
    lng: "en",
    resources: { en: { board: en } },
    defaultNS: "board",
    interpolation: INTERPOLATION,
  });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const live = (over: Partial<Live> = {}): Live => ({
  cards: [],
  workspace: { workspace: "harbour", members: [{ name: "app", role: "", path: "" }] },
  threads: {},
  online: true,
  elapsed: () => 0,
  drafts: new Map(),
  setDraft: () => undefined,
  threadMeta: {},
  revision: 0,
  serviceNow: () => new Date(),
  projects: null,
  spacesRevision: null,
  project: "harbour",
  view: () => undefined,
  changed: null,
  summaryRevision: 0,
  ...over,
});

/** The live thread of one card (the lead's room: ``thread="room"``). */
const threadAt = (c: CardData, thread = "app") => (
  <LiveContext.Provider value={live({ cards: [c] })}>
    <Thread thread={thread} />
  </LiveContext.Provider>
);

/** The new-conversation dialog, from a thread of the demo project. */
const renderNewConversation = (thread = "app") =>
  render(
    <LiveContext.Provider value={live()}>
      <NewConversationDialog project="harbour" thread={thread} onClose={vi.fn()} />
    </LiveContext.Provider>,
  );

/** The POST requests a fetch stub has seen. */
const posts = (fetchMock: { mock: { calls: unknown[] } }) =>
  (fetchMock.mock.calls as [string, RequestInit | undefined][]).filter(([, init]) => init?.method === "POST");

const PRUNED = "Older messages were removed by the retention setting.";
const INTERRUPT_SENT = "Esc sent to ⁨app⁩'s session to stop what it is doing.";

test("the live thread says when retention shortened its record, and only then", () => {
  const { rerender } = render(
    <LiveContext.Provider value={live({ threadMeta: { app: { conversation: "c1", pruned: true } } })}>
      <Thread thread="app" />
    </LiveContext.Provider>,
  );
  expect(screen.getByText(PRUNED)).toBeTruthy();
  rerender(
    <LiveContext.Provider value={live({ threadMeta: { app: { conversation: "c1", pruned: false } } })}>
      <Thread thread="app" />
    </LiveContext.Provider>,
  );
  expect(screen.queryByText(PRUNED)).toBeNull();
});

const msg = (id: string): RoomMessage => ({
  id, author: "user", user: null, user_removed: false, mine: true, mentions: [], text: id,
  truncated: false, missed: false, origin: null, created_at: "2026-10-20T10:00:00Z",
});
const ids = (r: { messages: RoomMessage[] }) => r.messages.map((m) => m.id);

test("a refreshed newest page keeps earlier pages only while it overlaps them", () => {
  const shown = { messages: ["a", "b", "c", "d"].map(msg), before: "cur-a" };
  // New replies arrived: earlier pages stay, the newest page replaces the tail.
  const grown = mergeNewest(shown, { messages: ["c", "d", "e"].map(msg), before: "cur-c" }, false);
  expect(ids(grown)).toEqual(["a", "b", "c", "d", "e"]);
  expect(grown.before).toBe("cur-a");
  // No overlap (a gap), a clear, or retention cutting it: start again from the newest page.
  expect(ids(mergeNewest(shown, { messages: ["x", "y"].map(msg), before: "cur-x" }, false))).toEqual(["x", "y"]);
  expect(mergeNewest(shown, { messages: [], before: null }, false)).toEqual({ messages: [], before: null });
  expect(ids(mergeNewest(shown, { messages: ["c", "d"].map(msg), before: null }, true))).toEqual(["c", "d"]);
});

function Probe({ onRefresh }: { onRefresh: () => void }) {
  useLiveRefresh(onRefresh);
  return null;
}

test("refreshes follow live changes, at most one per two seconds, the last change always covered", () => {
  vi.useFakeTimers();
  const refresh = vi.fn();
  const at = (revision: number) => (
    <LiveContext.Provider value={live({ revision })}>
      <Probe onRefresh={refresh} />
    </LiveContext.Provider>
  );
  const { rerender } = render(at(0));
  act(() => vi.advanceTimersByTime(5000));
  expect(refresh).not.toHaveBeenCalled(); // mounting is the view's own first load
  rerender(at(1));
  rerender(at(2));
  rerender(at(3));
  act(() => vi.advanceTimersByTime(10));
  expect(refresh).toHaveBeenCalledTimes(1); // a burst of changes: one refresh
  rerender(at(4));
  act(() => vi.advanceTimersByTime(1000));
  expect(refresh).toHaveBeenCalledTimes(1); // too soon after the last one
  act(() => vi.advanceTimersByTime(1000));
  expect(refresh).toHaveBeenCalledTimes(2); // but the change is never dropped
});

// US2 (T050): Resume and Branch, which the demo cannot show (its sessions leave nothing Claude
// Code could resume). The service's answer decides where the board goes; nothing is assumed.
const item = (over: Partial<ConversationItem> = {}): ConversationItem => ({
  id: "c1", project: "harbour", member: "app", former_member: false, title: "t", title_source: "user",
  state: "stopped", start_mode: "normal", origin: "new", origin_id: null, worktree: null,
  created_at: "2026-10-19T10:00:00Z", last_activity_at: "2026-10-19T10:00:00Z", pinned: false,
  pruned: false, running: false, starting: false, resume_failed: null, state_source: "board", state_at: "2026-10-19T10:00:00Z",
  resumable: { value: "available", reason: null }, ...over,
});

function answer(status: number, body: unknown) {
  const fetchMock = vi.fn(async () => new Response(JSON.stringify(body), { status }));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

test("resume: offered as a probability, then the live thread once the service says running", async () => {
  const fetchMock = answer(202, { conversation: item({ running: true, state: "running", resumable: null }) });
  const changed = vi.fn();
  window.location.hash = "#/c/c1";
  render(<ConversationActions conversation={item()} onChanged={changed} />);
  expect(screen.getByText("Can probably be resumed: Claude Code still keeps this conversation.")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Resume" }));
  await waitFor(() => expect(window.location.hash).toBe("#/p/harbour/t/app"));
  expect(fetchMock).toHaveBeenCalledWith("/api/v1/conversations/c1/resume", expect.objectContaining({ method: "POST" }));
  expect(changed).toHaveBeenCalledWith(expect.objectContaining({ id: "c1", running: true }));
});

test("branch: the board goes to the new conversation's record while it is starting", async () => {
  answer(202, { conversation: item({ id: "c2", origin: "branch", origin_id: "c1", starting: true }) });
  window.location.hash = "#/c/c1";
  render(<ConversationActions conversation={item()} onChanged={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "Branch into a new conversation" }));
  await waitFor(() => expect(window.location.hash).toBe("#/c/c2"));
});

test("unknown: no plain Resume; trying anyway asks first and says so to the service (FR-013)", async () => {
  const fetchMock = answer(202, { conversation: item({ starting: true, resumable: null }) });
  window.location.hash = "#/c/c1";
  render(<ConversationActions conversation={item({ resumable: { value: "unknown", reason: null } })} onChanged={vi.fn()} />);
  expect(screen.getByText("Rubban can't tell whether this conversation can be resumed.")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Resume" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Branch into a new conversation" })).toBeNull();
  expect(screen.getByRole("button", { name: "Start a related conversation" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Try to resume anyway" }));
  expect(screen.getByText(/Rubban can't tell whether Claude Code still has this conversation\. Try to resume it anyway\?/)).toBeTruthy();
  // Nothing is asked of the service before the confirmation (reading the settings is not asking).
  expect(posts(fetchMock)).toHaveLength(0);
  fireEvent.click(screen.getByRole("button", { name: "Try to resume" }));
  await waitFor(() =>
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/conversations/c1/resume",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ confirm_unknown: true }) }),
    ),
  );
  expect(window.location.hash).toBe("#/c/c1"); // starting: its record, not the live thread
});

test("a starting conversation reads Starting (word and shape), never Running", () => {
  render(<ConversationState conversation={item({ starting: true, state: "running" })} />);
  expect(screen.getByText("Starting")).toBeTruthy();
  expect(screen.queryByText("Running")).toBeNull();
  expect(document.querySelector(".status svg circle[stroke-dasharray]")).toBeTruthy();
});

test("not resumable: the reason, a related conversation instead, and a refusal as text", async () => {
  answer(409, { error: { code: "not_resumable", params: { reason: "failed" } } });
  render(<ConversationActions conversation={item({ resumable: { value: "no", reason: "never_bound" } })} onChanged={vi.fn()} />);
  expect(screen.getByText("Can't be resumed: Rubban never learned which Claude Code session it was.")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Resume" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Start a related conversation" }));
  expect(await screen.findByRole("alert")).toHaveProperty("textContent", "Can't be resumed: the last attempt to resume it failed.");
});

test("a running conversation is never offered Resume, and Stop asks first", () => {
  render(<ConversationActions conversation={item({ running: true, state: "running", resumable: null })} onChanged={vi.fn()} />);
  expect(screen.queryByRole("button", { name: "Resume" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Stop the conversation" }));
  expect(screen.getByText("Stop this conversation? Its Claude Code session ends; its record stays here.")).toBeTruthy();
});

// 002 US3 (T058): addresses name their project; addresses from before projects still parse.
test("routes: Home, projects, their places, legacy forms, and round trips", async () => {
  const { href, parse } = await import("../../src/app/router");
  expect(parse("#/")).toEqual({ name: "home" });
  expect(parse("")).toEqual({ name: "home" });
  expect(parse("#/p/atlas")).toEqual({ name: "list", project: "atlas" });
  expect(parse("#/p/atlas/t/mobile/terminal")).toEqual({ name: "thread", project: "atlas", thread: "mobile", terminal: true });
  expect(parse("#/p/atlas/history")).toEqual({ name: "history", project: "atlas", thread: null });
  expect(parse("#/t/app")).toEqual({ name: "thread", project: null, thread: "app", terminal: false });
  expect(parse("#/history/room")).toEqual({ name: "history", project: null, thread: "room" });
  expect(parse("#/c/abc")).toEqual({ name: "conversation", id: "abc" });
  expect(parse("#/p/x/t/%E0%A4%A")).toEqual({ name: "home" }); // unreadable: never a crash
  for (const h of ["#/p/a%20b/t/web-", "#/p/atlas/history/room", "#/c/abc", "#/users", "#/"])
    expect(href(parse(h))).toBe(h);
});

// G005: a project start answers per session; what did not start is said, with its reason and,
// for a held folder, the conversation holding it.
test("after a project start, the sessions that did not start are listed with why", async () => {
  const { Home } = await import("../../src/app/Home");
  const fetchMock = answer(202, {
    members: { mobile: "folder_held", backend: "started" },
    lead: "failed",
    detail: { mobile: { conversation: "c9", project: "harbour" } },
    summary: {},
  });
  const atlas = {
    project: "atlas", state: "stopped" as const, configured: true, needs_you: 0, needs_you_items: [],
    running_sessions: 0, expected_sessions: 3, last_activity_at: null,
  };
  render(
    <LiveContext.Provider value={live({ projects: [atlas] })}>
      <Home />
    </LiveContext.Provider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "Start project" }));
  fireEvent.click(screen.getByRole("button", { name: "Start project" })); // the confirmation's
  const report = await screen.findByRole("alert");
  expect(fetchMock).toHaveBeenCalledWith("/api/v1/projects/atlas/start", expect.objectContaining({ method: "POST" }));
  expect(report.textContent).toContain("These did not start:");
  expect(report.textContent).toContain("mobile");
  expect(report.textContent).toContain("Another conversation is running in this folder");
  expect(report.textContent).toContain("The session couldn't be started on the host."); // the lead
  expect(report.textContent).not.toContain("backend"); // it started
  expect(screen.getByRole("link", { name: "Open that conversation" }).getAttribute("href")).toBe("#/c/c9");
});

// US4: excerpt highlights count code points, as the service does; a UTF-16 count would mark the
// wrong letters after an emoji or any letter outside the basic plane.
test("search excerpts mark matches by code point, text otherwise as written", async () => {
  const { Excerpt } = await import("../../src/app/Search");
  const text = "😀 ok — deprecated call 𝒜";
  const start = Array.from(text).indexOf("d");
  render(<Excerpt text={text} highlights={[[start, start + 10]]} />);
  expect(document.querySelector("mark")?.textContent).toBe("deprecated");
  expect(document.querySelector(".search-excerpt")?.textContent).toBe(text);
});

// FR-019: a preset is shown in full before it is used, and the start names it (its mode is its own).
test("a chosen preset is shown in full, and the start sends it by name", async () => {
  const fetchMock = vi.fn(async (url: string) =>
    url.endsWith("/presets")
      ? new Response(JSON.stringify({ presets: [{ name: "review", mode: "plan", model: "opus", brief: true, side_windows: false }] }))
      : new Response(JSON.stringify({ conversation: item({ starting: true }), warning: null }), { status: 202 }),
  );
  vi.stubGlobal("fetch", fetchMock);
  renderNewConversation();
  fireEvent.change(await screen.findByLabelText("Preset"), { target: { value: "review" } });
  const details = screen.getByLabelText(/What preset .*review.* does/);
  expect(details.textContent).toContain("Plan first");
  expect(details.textContent).toContain("opus");
  expect(details.textContent).toContain("Yes"); // the brief
  // jsdom has no modal dialogs: the closed <dialog>'s content counts as hidden, so ask for it.
  expect(screen.queryAllByRole("radio", { hidden: true })).toHaveLength(0); // the mode is the preset's
  fireEvent.click(screen.getByRole("button", { name: "Start", hidden: true }));
  await waitFor(() =>
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/projects/harbour/conversations",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ member: "app", preset: "review" }) }),
    ),
  );
});

// US5 (T076): "Start implementation" lists who holds each folder, confirms once, reports each
// member on its own, and fills the started members' message boxes with the plan, never sending
// it (FR-044). Nothing here composes, answers or switches a mode (FR-043).
test("start implementation: one confirmation, per-member outcomes, the plan as an unsent draft", async () => {
  const { PlanPanel } = await import("../../src/app/PlanPanel");
  const calls: { url: string; body: unknown }[] = [];
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : null;
    calls.push({ url, body });
    if (url === "/api/v1/projects/harbour")
      return new Response(JSON.stringify({ workspace: "harbour", members: [{ name: "app" }, { name: "site" }] }));
    if (body?.confirm)
      return new Response(
        JSON.stringify({
          results: [
            { member: "app", outcome: "started", conversation: "c7" },
            { member: "site", outcome: "stop_failed", code: "tmux_failed" },
          ],
          draft: "PLAN TEXT",
        }),
        { status: 202 },
      );
    return new Response(
      JSON.stringify({ members: [{ member: "app", holding: { conversation: "c5", start_mode: "plan" } }, { member: "site", holding: null }] }),
    );
  });
  vi.stubGlobal("fetch", fetchMock);
  const setDraft = vi.fn();
  const lead = item({ member: null, start_mode: "plan", state: "running", running: true, resumable: null });
  const reply: RoomMessage = {
    id: "m2", author: "lead", user: null, user_removed: false, mine: false, mentions: [], text: "the plan",
    truncated: false, missed: false, origin: null, created_at: "2026-10-19T10:00:00Z",
  };
  render(
    <LiveContext.Provider value={live({ setDraft })}>
      <PlanPanel
        conversation={lead}
        plan={null}
        reviews={[{ target_kind: "reply", target_ref: "m2", user: "owner", at: "2026-10-19T10:05:00Z" }]}
        messages={[reply]}
        onReviewed={vi.fn()}
      />
    </LiveContext.Provider>,
  );
  expect(screen.getByText(/No plan document yet/)).toBeTruthy(); // normal, not an error
  fireEvent.click(screen.getByRole("button", { name: "Start implementation" }));
  fireEvent.click(await screen.findByRole("checkbox", { name: "app", hidden: true }));
  fireEvent.click(screen.getByRole("checkbox", { name: "site", hidden: true }));
  fireEvent.click(screen.getByRole("button", { name: "Continue", hidden: true }));
  await screen.findByText(/Its plan conversation is running in its folder/);
  expect(calls.at(-1)?.body).toEqual({ members: ["app", "site"] }); // step 1 stops nothing
  fireEvent.click(screen.getByRole("button", { name: "Stop them and start", hidden: true }));
  await screen.findByText(/Started\. Its message box holds the plan, not sent\./);
  // Exactly the holders step 1 showed (null: none), so nothing unseen is stopped.
  expect(calls.at(-1)?.body).toEqual({ members: ["app", "site"], confirm: true, holders: { app: "c5", site: null } });
  expect(screen.getByText(/Not started: the conversation running in its folder couldn't be stopped\./)).toBeTruthy();
  expect(setDraft).toHaveBeenCalledTimes(1); // only the started member's box
  expect(setDraft).toHaveBeenCalledWith("harbour", "app", "PLAN TEXT");
  expect(calls.some((c) => /compose|permission|room/.test(c.url))).toBe(false); // never sent
});

test("start implementation waits for a review; only the newest plan reply can be marked", async () => {
  const { PlanPanel, usePlanReplyMark } = await import("../../src/app/PlanPanel");
  const fetchMock = answer(201, { review: {} });
  const member = item({ member: "app", start_mode: "plan" });
  const msg = (id: string): RoomMessage => ({
    id, author: "agent", user: null, user_removed: false, mine: false, mentions: [], text: id, truncated: false,
    missed: false, origin: null, created_at: "2026-10-19T10:00:00Z",
  });
  const messages = [msg("m1"), msg("m2")];
  function Marks() {
    const annotate = usePlanReplyMark(member, messages, [], vi.fn());
    return <>{messages.map((m) => <div key={m.id} data-testid={m.id}>{annotate?.(m)}</div>)}</>;
  }
  render(
    <LiveContext.Provider value={live()}>
      <PlanPanel conversation={member} plan={null} reviews={[]} messages={messages} onReviewed={vi.fn()} />
      <Marks />
    </LiveContext.Provider>,
  );
  expect((screen.getByRole("button", { name: "Start implementation" }) as HTMLButtonElement).disabled).toBe(true);
  expect(screen.getByText(/A member's plan is in its replies below/)).toBeTruthy();
  expect(screen.getByTestId("m1").textContent).toBe("Plan"); // labelled, but not the one to review
  fireEvent.click(screen.getByRole("button", { name: "Mark reviewed" }));
  await waitFor(() =>
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/conversations/c1/reviews",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ target_kind: "reply", target_ref: "m2" }) }),
    ),
  );
});

// FR-041 (T075): a lead plan conversation may name members; only then is the picker offered and
// `with` sent. Each member's outcome is said on its own, with its link or its refusal.
test("a lead plan names members: sent as `with`, each member's outcome said apart", async () => {
  const calls: { url: string; body: unknown }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, body: init?.body ? JSON.parse(String(init.body)) : null });
      if (url.endsWith("/presets")) return new Response(JSON.stringify({ presets: [] }));
      if (url === "/api/v1/projects/harbour")
        return new Response(JSON.stringify({ workspace: "harbour", members: [{ name: "app" }, { name: "site" }] }));
      return new Response(
        JSON.stringify({
          conversation: item({ id: "L1", member: null, start_mode: "plan", starting: true }),
          warning: null,
          members: [
            { member: "app", outcome: "started", conversation: "A1" },
            { member: "site", outcome: "start_failed", code: "folder_held", params: { conversation: "S0", project: "harbour" } },
          ],
        }),
        { status: 202 },
      );
    }),
  );
  renderNewConversation("room");
  await waitFor(() => expect(calls.some((c) => c.url === "/api/v1/projects/harbour")).toBe(true));
  expect(screen.queryAllByRole("checkbox", { hidden: true })).toHaveLength(0); // normal mode: no picker
  fireEvent.click(screen.getByRole("radio", { name: /Plan first/, hidden: true }));
  fireEvent.click(await screen.findByRole("checkbox", { name: "app", hidden: true }));
  fireEvent.click(screen.getByRole("checkbox", { name: "site", hidden: true }));
  fireEvent.click(screen.getByRole("button", { name: "Start", hidden: true }));
  await screen.findByText("Its plan conversation started.");
  expect(calls.at(-1)?.body).toEqual({ lead: true, mode: "plan", with: ["app", "site"] });
  expect(screen.getByRole("link", { name: "Open its conversation", hidden: true }).getAttribute("href")).toBe("#/c/A1");
  expect(screen.getByText("Its plan conversation didn't start.")).toBeTruthy();
  expect(screen.getByText(/The conversation “\u2068S0\u2069” is running in this folder/)).toBeTruthy(); // named by its short id
  expect(screen.getByRole("link", { name: "Open that conversation", hidden: true }).getAttribute("href")).toBe("#/c/S0");
});

test("a member's conversation never offers the member picker", async () => {
  answer(200, { presets: [] });
  renderNewConversation();
  fireEvent.click(screen.getByRole("radio", { name: /Plan first/, hidden: true }));
  expect(screen.queryAllByRole("checkbox", { hidden: true })).toHaveLength(0);
});

test("a holder that changed since step 1: nothing stopped, step 1 again with what holds it now", async () => {
  const { PlanPanel } = await import("../../src/app/PlanPanel");
  let checks = 0;
  const bodies: unknown[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : null;
      bodies.push(body);
      if (url === "/api/v1/projects/harbour") return new Response(JSON.stringify({ workspace: "harbour", members: [{ name: "app" }] }));
      if (body?.confirm)
        return new Response(JSON.stringify({ error: { code: "holder_changed", params: { member: "app" } } }), { status: 409 });
      checks += 1;
      const holding = checks === 1 ? { conversation: "c5", start_mode: "plan" } : { conversation: "c6", start_mode: "plan" };
      return new Response(JSON.stringify({ members: [{ member: "app", holding }] }));
    }),
  );
  const member = item({ member: "app", start_mode: "plan" });
  render(
    <LiveContext.Provider value={live()}>
      <PlanPanel
        conversation={member}
        plan={null}
        reviews={[{ target_kind: "reply", target_ref: "m1", user: "owner", at: "2026-10-19T10:05:00Z" }]}
        messages={[{ id: "m1", author: "agent", user: null, user_removed: false, mine: false, mentions: [], text: "p", truncated: false, missed: false, origin: null, created_at: "2026-10-19T10:00:00Z" }]}
        onReviewed={vi.fn()}
      />
    </LiveContext.Provider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "Start implementation" }));
  await screen.findByRole("checkbox", { name: "app", hidden: true }); // preselected: its own member
  fireEvent.click(screen.getByRole("button", { name: "Continue", hidden: true }));
  fireEvent.click(await screen.findByRole("button", { name: "Stop them and start", hidden: true }));
  await screen.findByText(/What runs in this member's folder changed since you checked/);
  await waitFor(() => expect(checks).toBe(2)); // step 1 again, fresh
  await waitFor(() => expect(screen.getByRole("link", { name: "Open that conversation", hidden: true }).getAttribute("href")).toBe("#/c/c6"));
  fireEvent.click(screen.getByRole("button", { name: "Stop them and start", hidden: true }));
  await waitFor(() => expect(bodies.at(-1)).toEqual({ members: ["app"], confirm: true, holders: { app: "c6" } }));
});

// US6 (T084): a save over someone else's newer brief is never silent (409 stale_revision): both
// texts stay, and "Save mine over it" names the revision the user has now seen.
test("brief: a stale save keeps your text, shows theirs, and saves over it only when asked", async () => {
  const { BriefEditor } = await import("../../src/app/BriefEditor");
  const brief = (revision: number, instructions: string) => ({
    revision, instructions, docs: [{ name: "glossary.md", size: 2048 }], updated_at: "2026-10-19T10:00:00Z", updated_by: "brother",
  });
  const bodies: unknown[] = [];
  let reads = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (_url: string, init?: RequestInit) => {
      if (init?.method === "PUT") {
        const body = JSON.parse(String(init.body)) as { base_revision: number };
        bodies.push(body);
        return body.base_revision === 3
          ? new Response(JSON.stringify({ error: { code: "stale_revision", params: {} } }), { status: 409 })
          : new Response(JSON.stringify(brief(5, "mine")));
      }
      reads += 1;
      return new Response(JSON.stringify(reads === 1 ? brief(3, "old") : brief(4, "theirs")));
    }),
  );
  render(
    <LiveContext.Provider value={live()}>
      <BriefEditor project="harbour" />
    </LiveContext.Provider>,
  );
  const box = await screen.findByLabelText("Instructions");
  expect(screen.getByText(/glossary\.md/)).toBeTruthy();
  fireEvent.change(box, { target: { value: "mine" } });
  fireEvent.click(screen.getByRole("button", { name: "Save the brief" }));
  await screen.findByRole("region", { name: "The brief as saved now" });
  expect(screen.getByRole("region", { name: "The brief as saved now" }).textContent).toBe("theirs");
  expect((box as HTMLTextAreaElement).value).toBe("mine"); // nothing of yours is lost
  expect(bodies).toEqual([{ instructions: "mine", base_revision: 3 }]);
  fireEvent.click(screen.getByRole("button", { name: "Save mine over it" }));
  await waitFor(() => expect(bodies.at(-1)).toEqual({ instructions: "mine", base_revision: 4 }));
  await screen.findByText(/Revision .*5/);
});

test("a conversation says which brief it started with, and when the brief moved on (FR-052)", async () => {
  const { BriefNotice } = await import("../../src/app/BriefEditor");
  const { rerender } = render(<BriefNotice conversation={item({ brief_revision_started: 3, brief_outdated: false })} />);
  expect(document.body.textContent).toContain("Started with brief revision");
  expect(document.body.textContent).not.toContain("older brief");
  rerender(<BriefNotice conversation={item({ brief_revision_started: 3, brief_outdated: true, brief_revision_current: 5 })} />);
  expect(document.body.textContent).toMatch(/Started with an older brief: revision .*3.*now at revision .*5/);
  expect(document.body.textContent).toContain("until the session compacts its context");
  rerender(<BriefNotice conversation={item({ brief_revision_started: null })} />);
  expect(document.body.textContent).toBe("");
});

// US7 (T087; FR-060, FR-061): projects grouped in the spaces' order, projects in no space last and
// never hidden; a filter narrows Home and what "Needs you" counts; deleting a space says its
// projects are kept.
const summary = (project: string, space: string | null, needs = 0) => ({
  project, space, state: "running" as const, configured: true, needs_you: needs, needs_you_items: [],
  running_sessions: 1, expected_sessions: 1, last_activity_at: null,
});
const spaceList = {
  spaces: [
    { name: "clients", title: "Client work", projects: ["atlas"], missing: ["gone"] },
    { name: "personal", title: "شخصي", projects: ["harbour"], missing: [] },
  ],
  unassigned: ["loose"],
};

test("spaces: grouped in order, no space last, filters and a vanished space", async () => {
  const { groupBySpace, inFilter, shownFilter, NO_SPACE } = await import("../../src/app/spaceList");
  const ps = [summary("loose", null), summary("harbour", "personal"), summary("atlas", "clients")];
  expect(groupBySpace(ps, spaceList).map((g) => [g.name, g.projects.map((p) => p.project)])).toEqual([
    ["clients", ["atlas"]],
    ["personal", ["harbour"]],
    [null, ["loose"]],
  ]);
  expect(ps.filter((p) => inFilter(p, NO_SPACE, spaceList)).map((p) => p.project)).toEqual(["loose"]);
  expect(ps.filter((p) => inFilter(p, "clients", spaceList)).map((p) => p.project)).toEqual(["atlas"]);
  expect(shownFilter("deleted-space", spaceList)).toBe(""); // never an empty page for a gone space
  // A summary without `space` falls back to the space list.
  expect(groupBySpace([{ ...summary("atlas", null), space: undefined }], spaceList)[0]?.name).toBe("clients");
});

test("Home groups by space with per-space counts, and the filter narrows Needs you", async () => {
  const { Home } = await import("../../src/app/Home");
  const { resetSpaces } = await import("../../src/app/spaceList");
  resetSpaces();
  window.localStorage.removeItem("rubban.space");
  answer(200, spaceList);
  const projects = [summary("loose", null, 2), summary("harbour", "personal"), summary("atlas", "clients", 1)];
  render(
    <LiveContext.Provider value={live({ projects })}>
      <Home owner />
    </LiveContext.Provider>,
  );
  const headings = () => Array.from(document.querySelectorAll(".space-heading")).map((h) => h.textContent?.replace(/[\u2068\u2069]/g, ""));
  // Titles once the space list is read; the spaces' order, no space last, each with its own count.
  await waitFor(() => expect(headings()).toEqual(["Client work1 needs you", "شخصي", "No space2 need you"]));
  expect(screen.getByRole("link", { name: "Manage spaces" }).getAttribute("href")).toBe("#/spaces");
  fireEvent.change(screen.getByLabelText("Space"), { target: { value: "clients" } });
  expect(screen.queryByRole("link", { name: /loose/ })).toBeNull();
  expect(screen.getByRole("link", { name: /atlas/ })).toBeTruthy();
  window.localStorage.removeItem("rubban.space");
  resetSpaces();
});

test("deleting a space asks first and says its projects are kept", async () => {
  const { Spaces } = await import("../../src/app/Spaces");
  const { resetSpaces } = await import("../../src/app/spaceList");
  resetSpaces();
  const calls: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push(`${init?.method ?? "GET"} ${url}`);
      return init?.method === "DELETE" ? new Response(null, { status: 204 }) : new Response(JSON.stringify(spaceList));
    }),
  );
  render(
    <LiveContext.Provider value={live({ projects: [summary("atlas", "clients"), summary("harbour", "personal")] })}>
      <Spaces />
    </LiveContext.Provider>,
  );
  const clients = await screen.findByRole("region", { name: "Client work" });
  expect(clients.textContent).toContain("gone"); // named but not a project: kept, said
  fireEvent.click(within(clients).getByRole("button", { name: "Delete the space" }));
  expect(within(clients).getByText(/Its projects are kept: they move to No space/)).toBeTruthy();
  expect(calls.some((c) => c.startsWith("DELETE"))).toBe(false); // asked first
  fireEvent.click(within(clients).getByRole("button", { name: "Delete the space" }));
  await waitFor(() => expect(calls).toContain("DELETE /api/v1/spaces/clients"));
  resetSpaces();
});

// G009 (Codex): a rename (or an empty space) changes no project summary; the summary's spaces
// revision moving alone must read the space list again, so other boards never keep old titles.
test("a spaces revision change alone reads the space list again (a rename elsewhere)", async () => {
  const { SpaceFilter } = await import("../../src/app/Spaces");
  const { resetSpaces, useSpaces } = await import("../../src/app/spaceList");
  resetSpaces();
  let title = "Client work";
  const fetchMock = vi.fn(async () =>
    new Response(JSON.stringify({ spaces: [{ name: "clients", title, projects: ["atlas"], missing: [] }], unassigned: [] })),
  );
  vi.stubGlobal("fetch", fetchMock);
  function Probe() {
    const spaces = useSpaces();
    return <SpaceFilter id="f" value="" onChange={() => undefined} spaces={spaces} />;
  }
  const projects = [summary("atlas", "clients")]; // identical before and after
  const at = (revision: string) => (
    <LiveContext.Provider value={live({ projects, spacesRevision: revision })}>
      <Probe />
    </LiveContext.Provider>
  );
  const { rerender } = render(at("aaaaaaaaaaaaaaaa"));
  await screen.findByRole("option", { name: "Client work" });
  title = "Clients";
  rerender(at("bbbbbbbbbbbbbbbb"));
  await screen.findByRole("option", { name: "Clients" });
  expect(fetchMock).toHaveBeenCalledTimes(2);
  resetSpaces();
});

// US8 (T090; FR-070 to FR-072): "in its own copy" only for a member whose copies are allowed;
// where Claude Code will create it is shown before starting, as the service reports it; stopping a
// copy conversation says the copy is the user's.
test("own copy: offered only when allowed; where it will be shown first; started only once confirmed", async () => {
  const calls: { url: string; body: Record<string, unknown> | null }[] = [];
  const allow = { app: true, site: false };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : null;
      calls.push({ url, body });
      if (url.endsWith("/presets")) return new Response(JSON.stringify({ presets: [] }));
      if (url === "/api/v1/projects/harbour")
        return new Response(
          JSON.stringify({
            workspace: "harbour",
            members: Object.entries(allow).map(([name, worktrees]) => ({ name, path: `/srv/${name}`, worktrees, worktree_root: `/srv/${name}/.claude/worktrees`, brief: false, role: "" })),
          }),
        );
      if (!body?.confirm)
        return new Response(
          JSON.stringify({ notice: "worktree_created_inside_member", path: "/srv/app/.claude/worktrees/fix-login" }),
          { status: 409 },
        );
      return new Response(JSON.stringify({ conversation: item({ starting: true }), warning: null }), { status: 202 });
    }),
  );
  const { unmount } = renderNewConversation("site");
  await waitFor(() => expect(calls.some((c) => c.url === "/api/v1/projects/harbour")).toBe(true));
  expect(screen.queryByRole("radio", { name: /In its own copy/, hidden: true })).toBeNull(); // not allowed
  unmount();
  renderNewConversation();
  fireEvent.click(await screen.findByRole("radio", { name: /In its own copy/, hidden: true }));
  fireEvent.change(screen.getByLabelText("Copy name"), { target: { value: "fix-login" } });
  // Where it will be, as the slug is typed, before anything is asked of the service.
  expect(document.querySelector(".copy-where bdi")?.textContent).toBe("/srv/app/.claude/worktrees/fix-login");
  fireEvent.click(screen.getByRole("button", { name: "Start", hidden: true }));
  const where = await screen.findByRole("group", { name: /Claude Code will create the copy here/, hidden: true });
  expect(where.textContent).toContain("/srv/app/.claude/worktrees/fix-login");
  expect(where.textContent).toContain("Claude Code creates it, not Rubban");
  expect(calls.at(-1)?.body).toEqual({ member: "app", mode: "normal", worktree: "fix-login" }); // nothing started
  // Said once, with one way on: the preview and the plain Start give way to the service's notice.
  expect(document.querySelectorAll(".copy-where")).toHaveLength(1);
  expect(screen.queryByRole("button", { name: "Start", hidden: true })).toBeNull();
  // A new name withdraws the confirmation shown for the old one: it is never confirmed unseen.
  fireEvent.change(screen.getByLabelText("Copy name"), { target: { value: "fix-other" } });
  expect(screen.queryByRole("button", { name: "Let Claude Code create it and start", hidden: true })).toBeNull();
  expect(document.querySelector(".copy-where bdi")?.textContent).toBe("/srv/app/.claude/worktrees/fix-other");
  fireEvent.change(screen.getByLabelText("Copy name"), { target: { value: "fix-login" } });
  fireEvent.click(screen.getByRole("button", { name: "Start", hidden: true }));
  await screen.findByRole("group", { name: /Claude Code will create the copy here/, hidden: true });
  fireEvent.click(screen.getByRole("button", { name: "Let Claude Code create it and start", hidden: true }));
  await waitFor(() => expect(calls.at(-1)?.body).toEqual({ member: "app", mode: "normal", worktree: "fix-login", confirm: true }));
});

test("stopping a conversation in its own copy says the copy is yours (FR-072)", () => {
  render(<ConversationActions conversation={item({ state: "running", running: true, resumable: null, worktree: "fix-login", copy_path: "/srv/app/.claude/worktrees/fix-login" })} onChanged={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "Stop the conversation" }));
  expect(document.body.textContent).toMatch(/The copy is yours: Rubban never deletes, merges or cleans it/);
});

// Codex final #10: every retention sweep that removes rows invalidates the older pages shown,
// not only the first one (pruned_at moves with each sweep).
test("older pages are dropped after every pruning, not only the first", () => {
  const was = (pruned: boolean, pruned_at: string | null) => ({ pruned, pruned_at });
  expect(prunedSince(null, { pruned: true, pruned_at: "2026-10-20T10:00:00Z" })).toBe(false); // first load
  expect(prunedSince(was(false, null), { pruned: true, pruned_at: "2026-10-20T10:00:00Z" })).toBe(true);
  expect(prunedSince(was(true, "2026-10-20T10:00:00Z"), { pruned: true, pruned_at: "2026-10-20T10:00:00Z" })).toBe(false);
  expect(prunedSince(was(true, "2026-10-20T10:00:00Z"), { pruned: true, pruned_at: "2026-10-20T10:10:00Z" })).toBe(true); // a later sweep
  // And the merge then starts again from the newest page.
  const old = { messages: [{ id: "a" }, { id: "b" }, { id: "c" }] as RoomMessage[], before: "x" };
  const page = { messages: [{ id: "b" }, { id: "c" }] as RoomMessage[], before: null };
  expect(mergeNewest(old, page, true)).toEqual(page);
});

// Final review (2a): a project start reports a session's own refusal as `failed:<code>`; every
// outcome the service lists has its own words, never the generic error.
test("every project start outcome has its own words", async () => {
  const { outcomeText } = await import("../../src/app/Home");
  const t = i18next.t.bind(i18next) as unknown as (key: string, options?: Record<string, unknown>) => string;
  const generic = t("errors.unknown_error");
  const codes = ["clash", "missing_path", "folder_held", "tmux_failed", "brief_invalid", "failed"];
  const refusals = ["launch_busy", "unsupported", "claude_missing", "not_resumable", "running", "archived", "unknown_member"];
  for (const code of [...codes, ...refusals.map((c) => `failed:${c}`)]) {
    const text = outcomeText(t, code);
    expect(text, code).not.toBe(generic);
    expect(text, code).not.toContain("{{");
  }
});

// Final review (2b): stopping a project says, per copy conversation it ended, that the copy is yours.
test("a project stop names each copy it left in place", async () => {
  const { Home } = await import("../../src/app/Home");
  const { resetSpaces } = await import("../../src/app/spaceList");
  resetSpaces();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      url.endsWith("/stop")
        ? new Response(
            JSON.stringify({ stopped: ["rub_atlas_api"], copies: [{ conversation: "k1", member: "api", worktree: "fix-1", copy_path: "/srv/api/.claude/worktrees/fix-1" }] }),
            { status: 202 },
          )
        : new Response(JSON.stringify({ spaces: [], unassigned: [] })),
    ),
  );
  render(
    <LiveContext.Provider value={live({ projects: [{ ...summary("atlas", null), state: "running" as const }] })}>
      <Home />
    </LiveContext.Provider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "Stop project" }));
  fireEvent.click(screen.getByRole("button", { name: "Stop project" })); // the confirmation's
  const note = await screen.findByText(/The copies are yours: Rubban never deletes, merges or cleans them/);
  expect(note.closest(".copy-yours")?.textContent).toContain("/srv/api/.claude/worktrees/fix-1");
  resetSpaces();
});

// Maintainer report (2026-10-20): an empty conversation showed nothing, and "writing from the
// board is turned off" was a faint line at the foot of the pane. Empty says so, with how to start;
// turned off is a notice where the box would be, naming the setting and the restart, never a path.
const card = (over: Partial<CardData> = {}): CardData => ({
  id: "k1", name: "app", kind: "member_session", lane: "idle", reason: null, error: false, origin: null,
  source: "hook:Stop", observed_at: null, age_seconds: 5,
  remote_control: { url: "https://claude.ai/code/session_demo0001", kind: "session" },
  terminal_available: false, terminal_state: "off", composer_available: true, composer_block_reason: null,
  interrupt_block_reason: "not_working", remote_control_state: "on", remote_control_name: null,
  remote_control_source: "hook:Stop", remote_control_observed_at: null, remote_control_requested: null, remote_control_requested_at: null,
  remote_control_on_block_reason: "already_on", remote_control_off_block_reason: null, turn_from: null,
  message_policy: "accept", tool: null, permission: null, can_answer: false, ...over,
});

test("an empty conversation says so, and how to start: write below, or how writing is turned on", () => {
  const { rerender } = render(threadAt(card()));
  expect(screen.getByText("No messages yet.")).toBeTruthy();
  expect(screen.getByText("Write below to start.")).toBeTruthy();
  expect(screen.getByText(/as Claude Code reports them/)).toBeTruthy(); // the record line stays
  expect(screen.getByLabelText(`Message to ${"⁨app⁩"}`)).toBeTruthy();
  // Waiting on you: empty, but no invitation the box would refuse.
  rerender(threadAt(card({ lane: "waiting_on_me", composer_available: false, composer_block_reason: "waiting_on_me" })));
  expect(screen.getByText("No messages yet.")).toBeTruthy();
  expect(screen.queryByText("Write below to start.")).toBeNull();
  // Writing from the board turned off, in the lead's room: said in the empty state and in a notice.
  rerender(threadAt(card({ kind: "lead_session", name: "lead", composer_available: false, composer_block_reason: "composer_disabled" }), "room"));
  expect(screen.getByText("No messages yet.")).toBeTruthy();
  expect(screen.queryByText("Write below to start.")).toBeNull();
  expect(screen.getByText(/Writing from the board is turned off\. How the owner turns it on is below\./)).toBeTruthy();
  const off = screen.getByRole("region", { name: "Writing from the board is turned off." });
  const setting = off.querySelector("pre[dir='ltr'] code");
  expect(setting?.textContent).toBe("[composer]\nenabled = true"); // a code island, never translated
  expect(off.textContent).toContain("⁨rubban.toml⁩"); // the file by name, isolated
  expect(off.textContent).toContain("restarts Rubban");
  expect(off.textContent).toContain("⁨rub attach lead⁩"); // the alternatives stay
  expect(off.textContent).toContain("Claude app");
  expect(off.textContent).not.toMatch(/\/|~/); // no path on disk
  expect(screen.queryByRole("textbox")).toBeNull();
  // A member's thread names its own attach command.
  rerender(threadAt(card({ composer_available: false, composer_block_reason: "composer_disabled" })));
  expect(screen.getByRole("region", { name: "Writing from the board is turned off." }).textContent).toContain("⁨rub attach app⁩");
});

test("a held folder: the notice names the holder and is the only way on (no second Start or Cancel)", async () => {
  let holder: Record<string, unknown> = { conversation: "0193abcd-ef01-7000-8000-000000000001", project: "harbour", title: "Fix the login page" };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith("/presets")) return new Response(JSON.stringify({ presets: [] }));
      if (url === "/api/v1/projects/harbour") return new Response(JSON.stringify({ workspace: "harbour", members: [{ name: "app" }] }));
      if (init?.method === "POST") return new Response(JSON.stringify({ error: { code: "folder_held", params: holder } }), { status: 409 });
      return new Response("{}");
    }),
  );
  const { unmount } = renderNewConversation();
  const buttons = (name: string) => screen.queryAllByRole("button", { name, hidden: true });
  fireEvent.click(screen.getByRole("button", { name: "Start", hidden: true }));
  const alert = await screen.findByRole("alert", { hidden: true });
  expect(alert.textContent).toContain("⁨Fix the login page⁩");
  expect(alert.textContent).toContain("is running in this folder");
  expect(buttons("Start")).toHaveLength(0); // it would only be refused again
  expect(buttons("Cancel")).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "Stop it first", hidden: true }));
  expect(buttons("Stop it and try again")).toHaveLength(1);
  expect(buttons("Start")).toHaveLength(0);
  expect(buttons("Cancel")).toHaveLength(1); // the question's own, nothing else
  unmount();
  // No title yet: its short id instead.
  holder = { conversation: "0193abcd-ef01-7000-8000-000000000001", project: "harbour", title: "" };
  renderNewConversation();
  fireEvent.click(screen.getByRole("button", { name: "Start", hidden: true }));
  expect((await screen.findByRole("alert", { hidden: true })).textContent).toContain("⁨0193abcd⁩");
});

// Maintainer report (2026-10-20): a member working on the lead's request showed "No messages yet.
// Write below to start.", nothing said who it was working for, and it could not be stopped from
// the board. Now: who the turn answers, Interrupt (one Esc, never while it asks), the session's
// own Claude app link, and replies that name whom they answer. Never what was asked (VI).
test("a working agent says whom it works for, can be interrupted, and opens in the Claude app", () => {
  const working = card({
    lane: "working", composer_available: false, composer_block_reason: "working", interrupt_block_reason: null,
    turn_from: { kind: "lead", name: null },
    remote_control: { url: "https://claude.ai/code/session_demo0001", kind: "session" },
  });
  const { rerender } = render(threadAt(working));
  expect(screen.getByText("⁨app⁩ is working on a request from the lead…")).toBeTruthy();
  expect(screen.queryByText("Write below to start.")).toBeNull(); // the box would refuse it now
  expect(screen.getByText(/Its reply will appear here when it finishes/)).toBeTruthy();
  const open = screen.getByRole("link", { name: /Open in Claude app/ });
  expect(open.getAttribute("href")).toBe("https://claude.ai/code/session_demo0001");
  expect(open.getAttribute("target")).toBe("_blank");
  expect(open.getAttribute("rel")).toContain("noopener");
  expect((screen.getByRole("button", { name: "Interrupt" }) as HTMLButtonElement).disabled).toBe(false); // what a tap sends: "interrupt: one request per tap"
  // Another member asked: named, and isolated.
  rerender(threadAt({ ...working, turn_from: { kind: "member", name: "web" } }));
  expect(screen.getByText("⁨app⁩ is working on a request from ⁨web⁩…")).toBeTruthy();
  // Waiting on you: Interrupt is there but off, and says why (Esc would answer the question).
  rerender(threadAt({ ...working, lane: "waiting_on_me", interrupt_block_reason: "waiting_on_me" }));
  const off = screen.getByRole("button", { name: "Interrupt" });
  expect((off as HTMLButtonElement).disabled).toBe(true);
  expect(screen.getByText(/Esc would answer its question/)).toBeTruthy();
  // Writing from the board turned off: no Interrupt at all.
  rerender(threadAt({ ...working, interrupt_block_reason: "composer_disabled" }));
  expect(screen.queryByRole("button", { name: "Interrupt" })).toBeNull();
});

test("replies name whom they answer, and the list says whom a working agent works for", () => {
  const reply = (id: string, origin: string): RoomMessage => ({ ...msg(id), author: "agent", mine: false, origin });
  render(
    <LiveContext.Provider value={live({
      cards: [card({ lane: "working", turn_from: { kind: "member", name: "web" } })],
      threads: { app: [reply("r1", "message:lead"), reply("r2", "message:web"), reply("r3", "message:")] },
    })}>
      <Thread thread="app" />
      <ThreadList selected="app" />
    </LiveContext.Provider>,
  );
  expect(screen.getByText("Reply to the lead")).toBeTruthy();
  expect(screen.getByText("Reply to ⁨web⁩")).toBeTruthy();
  expect(screen.getByText("Reply to a message from another session")).toBeTruthy(); // unnamed
  expect(screen.getByText("on a request from ⁨web⁩")).toBeTruthy();
});

// Maintainer (2026-10-20): "per conversation is needed too", then "after turning it on, should be
// able to turn it off, also … give the remote-control session a custom name". A running
// conversation turns Remote Control on in its own session (Claude Code's /remote-control <name>,
// typed like a message, only while idle), named as the user chooses, and off through Claude Code's
// own panel. What the session's latest Claude Code hook said decides which is offered (002
// research F-rc): off only while on; on also while unknown; neither while a change is requested.
const RC_OFF = card({ remote_control: null, remote_control_state: "off", remote_control_on_block_reason: null,
  remote_control_off_block_reason: "not_on" });  // prettier-ignore
const MORE = { name: "More actions" };
const RC_NAME = "Name on claude.ai and in the Claude app";

test("Remote Control on: named first, the name checked as it is typed, then typed in the session", async () => {
  const fetchMock = answer(202, { outcome: "requested" });
  render(threadAt(RC_OFF));
  expect(screen.queryByText("Remote Control on")).toBeNull();
  fireEvent.click(screen.getByRole("button", MORE));
  expect(screen.queryByRole("button", { name: "Turn off Remote Control" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Turn on Remote Control" }));
  // Its name first: the session's own by default, one line of visible text.
  const field = (await screen.findByLabelText(RC_NAME)) as HTMLInputElement;
  expect(field.value).toBe("app");
  fireEvent.change(field, { target: { value: "two\u0007bells" } });
  // (jsdom has no modal dialogs: the dialog's content counts as hidden there.)
  // Said politely as it is typed (a status, not an alert on every keystroke).
  const fieldHint = document.getElementById(field.getAttribute("aria-describedby") ?? "");
  expect(fieldHint?.getAttribute("role")).toBe("status");
  expect(fieldHint?.textContent).toContain("Use one line of visible text");
  expect(screen.queryByRole("alert", { hidden: true })).toBeNull();
  const turnOn = screen.getByRole("button", { name: "Turn on", hidden: true }) as HTMLButtonElement;
  expect(turnOn.disabled).toBe(true);
  fireEvent.change(field, { target: { value: "-x" } }); // as the service: never read as an option
  expect(turnOn.disabled).toBe(true);
  fireEvent.change(field, { target: { value: "  Reel review  " } });
  field.focus();
  fireEvent.click(turnOn);
  expect(await screen.findByText(/Typed \/remote-control in ⁨app⁩'s session/)).toBeTruthy();
  // The dialog closed: focus is back on the menu's button it was opened from.
  expect(document.activeElement).toBe(screen.getByRole("button", MORE));
  expect(fetchMock).toHaveBeenCalledWith(
    "/api/v1/cards/k1/remote-control",
    expect.objectContaining({ method: "POST", body: JSON.stringify({ name: "Reel review" }) }),
  );
});

test("Remote Control while the session is busy: offered, but off, saying why", () => {
  render(threadAt({ ...RC_OFF, lane: "working", remote_control_on_block_reason: "working" }));
  fireEvent.click(screen.getByRole("button", MORE));
  expect((screen.getByRole("button", { name: "Turn on Remote Control" }) as HTMLButtonElement).disabled).toBe(true);
  expect(screen.getByText("The session is busy; write when it has finished.")).toBeTruthy();
});

test("Remote Control on: the header says so with its name, source and age; off from the menu", async () => {
  const fetchMock = answer(202, { outcome: "requested_off" });
  // Its source and age, as every observed state (Constitution V): the hook that said it, 3 s
  // before the card's own observation, which was 5 s ago by the service's clock.
  render(threadAt(card({ remote_control_name: "Reel review", observed_at: "2026-01-01T00:00:10Z",
    remote_control_source: "hook:UserPromptSubmit", remote_control_observed_at: "2026-01-01T00:00:07Z" })));  // prettier-ignore
  expect(screen.getByText("Remote Control on")).toBeTruthy();
  const rcSaid = "\u2068Claude Code (UserPromptSubmit)\u2069, \u20688 seconds ago\u2069";
  const rcSeen = screen.getByText(rcSaid);
  expect(rcSeen.className).toContain("thread-rc-age");
  // 005: said to assistive technology; the header's one line keeps only the "on" mark visible.
  expect(rcSeen.className).toContain("visually-hidden");
  // What the name is, in words (not only a tooltip), whole however short the line is shown.
  const named = "Remote Control on. Its name on claude.ai and in the Claude app: ⁨Reel review⁩";
  expect(screen.getByText(named).className).toBe("visually-hidden");
  expect(screen.getByTitle(named).textContent).toContain("Reel review");
  fireEvent.click(screen.getByRole("button", MORE));
  expect(screen.queryByRole("button", { name: "Turn on Remote Control" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Turn off Remote Control" }));
  expect(await screen.findByText(/Chose "Disconnect this session" in ⁨app⁩'s Remote Control panel/)).toBeTruthy();
  expect(fetchMock).toHaveBeenCalledWith("/api/v1/cards/k1/remote-control/off", expect.objectContaining({ method: "POST" }));
});

test("Remote Control asked, unknown, or writing off: what is offered then", () => {
  // Asked, with no later hook yet: said in the header, and neither is offered.
  // Its age is said too, on the service's clock (review W2): asked at :00; the card was observed at
  // :10 and was 5 s old when received, so the service's now is :15: 15 seconds ago.
  const { rerender } = render(threadAt(card({ remote_control_requested: "off", remote_control_on_block_reason: "rc_requested",
    remote_control_off_block_reason: "rc_requested", remote_control_requested_at: "2026-01-01T00:00:00Z",
    observed_at: "2026-01-01T00:00:10Z" })));  // prettier-ignore
  expect(screen.getByText("\u2068Remote Control: asked to turn off, waiting for Claude Code\u2069, \u206815 seconds ago\u2069")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", MORE));
  expect(screen.queryByRole("button", { name: /Turn (on|off) Remote Control/ })).toBeNull();
  fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
  // Unknown (no hook since the service started): it may be turned on, never off, and says why.
  rerender(threadAt(card({ remote_control: null, remote_control_state: "unknown", remote_control_source: null,
    remote_control_on_block_reason: null, remote_control_off_block_reason: "rc_unknown" })));  // prettier-ignore
  fireEvent.click(screen.getByRole("button", MORE));
  expect(screen.getByRole("button", { name: "Turn on Remote Control" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Turn off Remote Control" })).toBeNull();
  expect(screen.getByText(/doesn't know yet whether Remote Control is on for ⁨app⁩/)).toBeTruthy();
  fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
  // Stopped: unknown too, but the note would contradict "the session isn't running" (review W1).
  rerender(threadAt(card({ lane: "offline", remote_control: null, remote_control_state: "unknown", remote_control_source: null,
    remote_control_on_block_reason: "offline", remote_control_off_block_reason: "rc_unknown" })));  // prettier-ignore
  fireEvent.click(screen.getByRole("button", MORE));
  expect(screen.queryByText(/doesn't know yet whether Remote Control is on/)).toBeNull();
  fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
  // Writing from the board turned off: it cannot type the command, so neither is offered.
  rerender(threadAt({ ...RC_OFF, remote_control_on_block_reason: "composer_disabled", remote_control_off_block_reason: "composer_disabled" }));
  expect(screen.queryByRole("button", { name: "Turn on Remote Control" })).toBeNull();
});

test("resume chooses Remote Control for that launch alone, from what the settings give", async () => {
  const fetchMock = vi.fn(async (url: string) =>
    url.startsWith("/api/v1/projects/")
      ? new Response(JSON.stringify({ members: [{ name: "app", remote_control_effective: false }], lead_remote_control_effective: true }), { status: 200 })
      : new Response(JSON.stringify({ conversation: item({ starting: true, state: "running", resumable: null }) }), { status: 202 }),
  );
  vi.stubGlobal("fetch", fetchMock);
  render(<ConversationActions conversation={item()} onChanged={vi.fn()} />);
  const tick = (await screen.findByRole("checkbox", { name: /Reachable from the Claude app/ })) as HTMLInputElement;
  expect(tick.checked).toBe(false); // app's next session gets it off
  expect(screen.queryByLabelText(RC_NAME)).toBeNull(); // off: no name
  fireEvent.click(tick);
  fireEvent.click(screen.getByRole("button", { name: "Resume" }));
  await waitFor(() =>
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/conversations/c1/resume",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ remote_control: true }) }),
    ),
  );
  // Named for this launch: the name turns it on with that title.
  fireEvent.change(screen.getByLabelText(RC_NAME), { target: { value: "Reel" } });
  fireEvent.click(screen.getByRole("button", { name: "Resume" }));
  await waitFor(() =>
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/conversations/c1/resume",
      expect.objectContaining({ body: JSON.stringify({ remote_control: true, remote_control_name: "Reel" }) }),
    ),
  );
});

// Review (002, E1): an invalid name typed while "Reachable from the Claude app" was ticked, then
// unticked, no longer blocks the launch: the name only counts while the choice is on.
test("an invalid Remote Control name stops a launch only while the choice is on", async () => {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) =>
    init?.method === "POST"
      ? new Response(JSON.stringify({ conversation: item({ starting: true, resumable: null }), warning: null }), { status: 202 })
      : url.endsWith("/presets")
        ? new Response(JSON.stringify({ presets: [] }))
        : new Response(JSON.stringify({ members: [{ name: "app", remote_control_effective: true }], lead_remote_control_effective: true })),
  );
  vi.stubGlobal("fetch", fetchMock);
  // Resume, from a conversation's record.
  const { unmount } = render(<ConversationActions conversation={item()} onChanged={vi.fn()} />);
  // Left empty it is named after the session (the placeholder); too long, the field says the limit.
  const field = (await screen.findByLabelText(RC_NAME)) as HTMLInputElement;
  expect(field.placeholder).toBe("app");
  fireEvent.change(field, { target: { value: "x".repeat(81) } });
  expect(screen.getByText("Use \u206880\u2069 characters or fewer.")).toBeTruthy();
  fireEvent.change(await screen.findByLabelText(RC_NAME), { target: { value: "two\u0007bells" } });
  fireEvent.click(screen.getByRole("button", { name: "Resume" }));
  expect(posts(fetchMock)).toHaveLength(0); // on, with a name the service would refuse: the field says why
  fireEvent.click(screen.getByRole("checkbox", { name: /Reachable from the Claude app/ }));
  fireEvent.click(screen.getByRole("button", { name: "Resume" }));
  await waitFor(() =>
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/conversations/c1/resume",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ remote_control: false }) }),
    ),
  );
  unmount();
  // Start, from the new conversation dialog.
  renderNewConversation();
  fireEvent.change(await screen.findByLabelText(RC_NAME), { target: { value: "two\u0007bells" } });
  fireEvent.click(screen.getByRole("checkbox", { name: /Reachable from the Claude app/, hidden: true }));
  fireEvent.click(screen.getByRole("button", { name: "Start", hidden: true }));
  await waitFor(() =>
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/projects/harbour/conversations",
      expect.objectContaining({ method: "POST", body: expect.stringContaining('"remote_control":false') as unknown }),
    ),
  );
  followWhenRunning.clear();
});

// Review (002, E2/W7): a start or resume from this board follows its session to the live thread
// only from the record view that start opened. Opened any other way, after Back, or after the
// start failed, the record stays put.
function serveConversation(now: () => ConversationItem) {
  const fetchMock = vi.fn(async (url: string) =>
    url === "/api/v1/conversations/c1"
      ? new Response(JSON.stringify({ conversation: now(), record: { messages: [], before: null }, plan: null, reviews: [] }))
      : url.endsWith("/timeline")
        ? new Response(JSON.stringify({ events: [] }))
        : new Response(JSON.stringify({ error: { code: "not_found", params: {} } }), { status: 404 }),
  );
  vi.stubGlobal("fetch", fetchMock);
}
const record = (n: number, c: ConversationItem | null = null) => (
  <LiveContext.Provider value={live({ changed: c && { conversation: c, n } })}>
    <Conversation id="c1" />
  </LiveContext.Provider>
);
const STARTING = item({ starting: true, state: "running", resumable: null });
const RUNNING = item({ running: true, state: "running", resumable: null });
const STOPPED = item({ state: "stopped", resume_failed: "exited" });

test("a record opened any other way stays on the record while its session runs", async () => {
  followWhenRunning.clear();
  serveConversation(() => RUNNING);
  window.location.hash = "#/c/c1";
  const { rerender } = render(record(0));
  await screen.findByRole("heading", { name: "t" });
  rerender(record(1, RUNNING));
  await act(async () => new Promise((r) => setTimeout(r, 20)));
  expect(window.location.hash).toBe("#/c/c1");
});

test("a start from this board follows its session to the live thread once, then forgets", async () => {
  followWhenRunning.clear();
  let now = STARTING;
  serveConversation(() => now);
  window.location.hash = destination(STARTING);
  expect(window.location.hash).toBe("#/c/c1");
  const { rerender } = render(record(0));
  await screen.findByRole("heading", { name: "t" });
  expect(window.location.hash).toBe("#/c/c1"); // starting: its record
  now = RUNNING;
  rerender(record(1, RUNNING));
  await waitFor(() => expect(window.location.hash).toBe("#/p/harbour/t/app"));
  expect(followWhenRunning.has("c1")).toBe(false);
});

test("a failed start, or leaving its record, forgets the follow", async () => {
  // Failed: seen stopped, then running later (resumed elsewhere): the record stays.
  followWhenRunning.clear();
  let now = STOPPED;
  serveConversation(() => now);
  window.location.hash = destination(STARTING);
  const first = render(record(0));
  await screen.findByRole("heading", { name: "t" });
  now = RUNNING;
  first.rerender(record(1, RUNNING));
  await act(async () => new Promise((r) => setTimeout(r, 20)));
  expect(window.location.hash).toBe("#/c/c1");
  first.unmount();
  // Back before the session was seen: opening the record later does not bounce to live.
  now = STARTING;
  window.location.hash = destination(STARTING);
  const second = render(record(0));
  await screen.findByRole("heading", { name: "t" });
  second.unmount();
  window.location.hash = "#/c/c1";
  now = RUNNING;
  render(record(0));
  await screen.findByRole("heading", { name: "t" });
  await act(async () => new Promise((r) => setTimeout(r, 20)));
  expect(window.location.hash).toBe("#/c/c1");
  expect(followWhenRunning.has("c1")).toBe(false);
});

// Review (002, E4/W1/W6): Interrupt is one request at a time, says what was sent (not an outcome
// it did not see), says so plainly when the service could not confirm it, and a notice from
// before the session started waiting on you does not come back once the wait is over.
test("interrupt: one request per tap, what was sent, and no stale notice after a wait", async () => {
  let release: (r: Response) => void = () => undefined;
  const fetchMock = vi.fn(() => new Promise<Response>((r) => (release = r)));
  vi.stubGlobal("fetch", fetchMock);
  const working = card({ lane: "working", composer_available: false, composer_block_reason: "working", interrupt_block_reason: null });
  const { rerender } = render(threadAt(working));
  const button = screen.getByRole("button", { name: "Interrupt" }) as HTMLButtonElement;
  fireEvent.click(button);
  fireEvent.click(button);
  await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
  expect(button.disabled).toBe(true);
  await act(async () => release(new Response(JSON.stringify({ outcome: "interrupted" }), { status: 202 })));
  expect(await screen.findByText(INTERRUPT_SENT)).toBeTruthy();
  expect(fetchMock).toHaveBeenCalledWith("/api/v1/cards/k1/interrupt", expect.objectContaining({ method: "POST" }));
  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(button.disabled).toBe(false);
  // Waiting on you: the notice gives way to the card, and does not return when the wait ends.
  rerender(threadAt({ ...working, lane: "waiting_on_me", interrupt_block_reason: "waiting_on_me" }));
  rerender(threadAt(working));
  expect(screen.queryByText(INTERRUPT_SENT)).toBeNull();
  // The service could not confirm the session stopped: said plainly, never "stopped".
  fireEvent.click(screen.getByRole("button", { name: "Interrupt" }));
  await act(async () => release(new Response(JSON.stringify({ outcome: "uncertain" }), { status: 202 })));
  expect(await screen.findByText(/Esc was sent to ⁨app⁩'s session, but Rubban couldn't confirm that it stopped/)).toBeTruthy();
});

// Review (002, W5): the lead's Remote Control name defaults to its session's name, never to the
// translated label shown for it.
test("the lead's Remote Control name defaults to the session's name, not its label", async () => {
  render(threadAt({ ...RC_OFF, id: "k0", kind: "lead_session", name: "lead" }, "room"));
  fireEvent.click(screen.getByRole("button", MORE));
  fireEvent.click(screen.getByRole("button", { name: "Turn on Remote Control" }));
  const field = (await screen.findByLabelText(RC_NAME)) as HTMLInputElement;
  expect(field.value).toBe("lead");
});

// 005 FR-016: Alt/Option+digit jumps by physical key, never while typing or in the terminal,
// and nothing they do answers or sends anything.
import { jumpTarget } from "../../src/components/keys";

const key = (over: Partial<KeyboardEventInit> & { target?: EventTarget }) => {
  const e = new KeyboardEvent("keydown", { altKey: true, code: "Digit1", key: "¡", bubbles: true, ...over });
  if (over.target) Object.defineProperty(e, "target", { value: over.target });
  return e;
};

test("Alt+1..9 opens agents in deck order, Alt+0 the lead, by physical key", () => {
  const agents = ["app", "site", "infra"];
  expect(jumpTarget(key({ code: "Digit0", key: "º" }), agents)).toBe("room");
  expect(jumpTarget(key({ code: "Digit1" }), agents)).toBe("app");
  expect(jumpTarget(key({ code: "Digit3", key: "£" }), agents)).toBe("infra");
  expect(jumpTarget(key({ code: "Digit4" }), agents)).toBeNull(); // no fourth agent
  expect(jumpTarget(key({ altKey: false }), agents)).toBeNull();
  expect(jumpTarget(key({ ctrlKey: true }), agents)).toBeNull();
  expect(jumpTarget(key({ metaKey: true }), agents)).toBeNull();
});

test("never while typing, composing or in the terminal", () => {
  const box = document.createElement("textarea");
  const field = document.createElement("input");
  const editable = document.createElement("div");
  editable.contentEditable = "true";
  const term = document.createElement("div");
  term.className = "terminal";
  const inside = document.createElement("span");
  term.append(inside);
  for (const target of [box, field, editable, inside])
    expect(jumpTarget(key({ target }), ["app"])).toBeNull();
  expect(jumpTarget(key({ isComposing: true }), ["app"])).toBeNull();
});

// 005 FR-017 (Codex review): closing the open tab takes it off the strip; the render before the
// address follows does not put it back.
import { TabStrip } from "../../src/app/TabStrip";

test("closing the open tab removes it, and nothing stops", () => {
  sessionStorage.setItem("rubban.tabs.harbour", JSON.stringify(["room", "app"]));
  const value = live({ workspace: { workspace: "harbour", members: [{ name: "app", role: "", path: "" }] } });
  const { rerender } = render(
    <LiveContext.Provider value={value}>
      <TabStrip current="app" />
    </LiveContext.Provider>,
  );
  const tabs = () => screen.getByRole("navigation", { name: "Open conversations" }).querySelectorAll("a.tab-link");
  expect(tabs()).toHaveLength(2);
  fireEvent.click(screen.getByRole("button", { name: /Close \p{Cf}*app/u }));
  expect(tabs()).toHaveLength(1);
  rerender(
    <LiveContext.Provider value={value}>
      <TabStrip current="room" />
    </LiveContext.Provider>,
  );
  expect([...tabs()].map((t) => t.textContent)).toEqual([expect.stringContaining("Lead")]);
  expect(JSON.parse(sessionStorage.getItem("rubban.tabs.harbour") ?? "[]")).toEqual(["room"]);
});

// 005 Principle VI (Codex review BLOCKER): a pending command fetched for a queue item is gone the
// moment the item stops being a permission, even on the same launch and before any new fetch.
import { api as client } from "../../src/api";
import { QueueDetail } from "../../src/app/QueueDetail";
import type { QueueEntry } from "../../src/app/Queue";

test("a queue permission's command goes as soon as the item is no longer a permission", async () => {
  const waiting = card({
    lane: "waiting_on_me", tool: "Bash", can_answer: true,
    permission: { request: "r1", tool: "Bash", command: "echo secret-command", digest: "d1" },
  });
  let release: (v: { cards: CardData[] }) => void = () => undefined;
  const cards = vi.spyOn(client, "cards")
    .mockResolvedValueOnce({ cards: [waiting] })
    .mockImplementation(() => new Promise((r) => { release = r; })); // the next fetch stalls
  vi.spyOn(client, "thread").mockImplementation(() => new Promise(() => undefined));
  const entry = (kind: QueueEntry["kind"], lane: CardData["lane"]): QueueEntry => ({
    project: "harbour", kind, state: lane === "waiting_on_me" ? "waiting_on_me" : "ready_to_review",
    item: { name: "app", kind: "member_session", lane, card: "k1", reason: null, error: false, tool: "Bash" },
  });
  const at = (e: QueueEntry, revision: number) => (
    <LiveContext.Provider value={live({ summaryRevision: revision })}>
      <QueueDetail entry={e} index={0} total={1} previous={null} next={null} layout="split" />
    </LiveContext.Provider>
  );
  const { rerender } = render(at(entry("permission", "waiting_on_me"), 1));
  await waitFor(() => expect(screen.getByText("echo secret-command")).toBeTruthy());
  // Answered elsewhere: the summary now calls it a reply on the same launch; the refetch stalls.
  rerender(at(entry("reply", "ready_to_review"), 2));
  expect(screen.queryByText("echo secret-command")).toBeNull();
  release({ cards: [waiting] }); // a late answer for the old item is not shown either
  await act(async () => undefined);
  expect(screen.queryByText("echo secret-command")).toBeNull();
  cards.mockRestore();
});

// 005 review: offline, a queue permission shows nothing fetched earlier as current (VI, XII), and
// an item no longer in the queue is not numbered as if it were its first.
test("offline, a queue permission's command is not shown; a held item has no position", async () => {
  const waiting = card({
    lane: "waiting_on_me", tool: "Bash", can_answer: true,
    permission: { request: "r1", tool: "Bash", command: "echo secret-command", digest: "d1" },
  });
  const cards = vi.spyOn(client, "cards").mockResolvedValue({ cards: [waiting] });
  const e: QueueEntry = {
    project: "harbour", kind: "permission", state: "waiting_on_me",
    item: { name: "app", kind: "member_session", lane: "waiting_on_me", card: "k1", reason: null, error: false, tool: "Bash" },
  };
  const at = (online: boolean, index: number | null) => (
    <LiveContext.Provider value={live({ online })}>
      <QueueDetail entry={e} index={index} total={3} previous={null} next={null} layout="split" />
    </LiveContext.Provider>
  );
  const { rerender } = render(at(true, 0));
  await waitFor(() => expect(screen.getByText("echo secret-command")).toBeTruthy());
  expect(screen.getByText(/^\p{Cf}*1\p{Cf}* of \p{Cf}*3\p{Cf}*$/u)).toBeTruthy();
  rerender(at(false, 0));
  expect(screen.queryByText("echo secret-command")).toBeNull();
  expect(screen.getByText("Reconnecting…")).toBeTruthy();
  rerender(at(true, null));
  expect(screen.queryByText(/ of \p{Cf}*3/u)).toBeNull();
  cards.mockRestore();
});

// 005 review (Principle V): the terminal says it is off only from the session's own card.
import { TerminalHost } from "../../src/app/TerminalHost";

test("the terminal says off only from its card: opening while cards load, not running when absent", () => {
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q, addEventListener: () => undefined, removeEventListener: () => undefined }));
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.open = true; };
  const at = (cards: CardData[] | null) => (
    <LiveContext.Provider value={live({ cards })}>
      <TerminalHost thread="app" cardId="gone" />
    </LiveContext.Provider>
  );
  const { rerender } = render(at(null));
  expect(screen.getByText("Opening the terminal…")).toBeTruthy();
  expect(screen.queryByText(/web terminal is off/)).toBeNull();
  rerender(at([card({ id: "other" })]));
  expect(screen.getByText("The session isn't running.")).toBeTruthy();
  expect(screen.queryByText(/web terminal is off/)).toBeNull();
  vi.unstubAllGlobals();
});

// 005 review (W-03, I4, I6, W2): the queue's keys by physical key, from a row's session control
// too; no key help on a phone; each needs-you row says where its state was observed.
import { Queue, queueOf } from "../../src/app/Queue";
import { Deck } from "../../src/app/Deck";
import { leaveWithCtrlBracket } from "../../src/app/TerminalHost";

const phone = () =>
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q, addEventListener: () => undefined, removeEventListener: () => undefined }));

const needsItems = (n: number) =>
  Array.from({ length: n }, (_, i) => ({
    name: `m${i}`, kind: "member_session" as const, lane: "ready_to_review" as const, card: `c${i}`, reason: null, error: false,
    source: "hook:Stop", observed_at: new Date(Date.now() - (n - i) * 60_000).toISOString(), age_seconds: null,
  }));
const queueAt = (n: number) => {
  const projects = [{ project: "harbour", needs_you: n, needs_you_items: needsItems(n), sessions: [] }] as unknown as NonNullable<Live["projects"]>;
  return (
    <LiveContext.Provider value={live({ projects })}>
      <Queue entries={queueOf(projects)} shown={projects} selected={null} />
    </LiveContext.Provider>
  );
};

test("queue keys: J and K by physical key, relative to the row whose control has focus", () => {
  const { container } = render(queueAt(3));
  const links = Array.from(container.querySelectorAll<HTMLAnchorElement>("a.queue-link"));
  expect(links).toHaveLength(3);
  const [first, second, third] = links as [HTMLAnchorElement, HTMLAnchorElement, HTMLAnchorElement];
  first.focus();
  // A layout whose J key types another letter still moves (matched by code, not by character).
  fireEvent.keyDown(first, { code: "KeyJ", key: "о" });
  expect(document.activeElement).toBe(second);
  // From the second row's session control, J goes to the third row, K back to the first.
  const control = container.querySelectorAll<HTMLElement>("li.queue-item")[1]?.querySelector<HTMLElement>(".session-control button");
  control?.focus();
  expect(document.activeElement).toBe(control);
  fireEvent.keyDown(control as HTMLElement, { code: "KeyJ", key: "j" });
  expect(document.activeElement).toBe(third);
  control?.focus();
  fireEvent.keyDown(control as HTMLElement, { code: "KeyK", key: "k" });
  expect(document.activeElement).toBe(first);
  // A character that is "j" on another key moves nothing.
  fireEvent.keyDown(first, { code: "KeyQ", key: "j" });
  expect(document.activeElement).toBe(first);
  // With a modifier, nothing.
  fireEvent.keyDown(first, { code: "KeyJ", key: "j", altKey: true });
  expect(document.activeElement).toBe(first);
});

test("each needs-you row says where its state was observed; the key help only where there is a keyboard", () => {
  const { container, unmount } = render(queueAt(1));
  const link = container.querySelector<HTMLAnchorElement>("a.queue-link");
  // Said once to assistive tech: the hidden text, not a title as well (005 review pass 2, I4).
  expect(link?.querySelector(".visually-hidden")?.textContent).toMatch(/^⁨Claude Code \(Stop\)⁩, ⁨.+ ago⁩$/);
  expect(link?.hasAttribute("title")).toBe(false);
  expect(screen.getByText(/J \/ K move/)).toBeTruthy();
  unmount();
  phone();
  render(queueAt(1));
  expect(screen.queryByText(/J \/ K move/)).toBeNull();
  expect(screen.getByText("No key answers a permission")).toBeTruthy();
  vi.unstubAllGlobals();
});

// 005 review (W-02): counts are written in the reader's digits, from locale data.
test("counts and positions use the locale's digits; a phone's deck has its page heading", async () => {
  const digits = "ar-EG"; // Arabic-Indic digits in Intl; the English catalogue keeps the words readable
  i18next.addResourceBundle(digits, "board", en);
  await i18next.changeLanguage(digits);
  try {
    const members = Array.from({ length: 12 }, (_, i) => ({ name: `m${i}`, role: "", path: "" }));
    const value = live({ workspace: { workspace: "harbour", members } });
    const { unmount } = render(
      <LiveContext.Provider value={value}>
        <ThreadList selected={null} />
      </LiveContext.Provider>,
    );
    expect(screen.getByRole("heading", { name: /Agents/ }).textContent).toContain("١٢");
    unmount();
    phone();
    const deck = render(
      <LiveContext.Provider value={value}>
        <Deck layout="phone" owner={false} />
      </LiveContext.Provider>,
    );
    expect(screen.getByRole("heading", { level: 2, name: /Team/ }).textContent).toContain("١٢");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("harbour");
    deck.unmount();
    vi.spyOn(client, "cards").mockResolvedValue({ cards: [] });
    const e: QueueEntry = {
      project: "harbour", kind: "reply", state: "ready_to_review",
      item: { name: "app", kind: "member_session", lane: "ready_to_review", card: "k1", reason: null, error: false },
    };
    vi.spyOn(client, "thread").mockImplementation(() => new Promise(() => undefined));
    render(
      <LiveContext.Provider value={live()}>
        <QueueDetail entry={e} index={1} total={3} previous={null} next={null} layout="phone" />
      </LiveContext.Provider>,
    );
    expect(screen.getByText(/^\p{Cf}*٢\p{Cf}* of \p{Cf}*٣\p{Cf}*$/u)).toBeTruthy();
  } finally {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    await i18next.changeLanguage("en");
  }
});

// 005 review (W-07): on a phone, Interrupt sits in ⋯; off while the session asks, saying why.
test("phone: the ⋯ menu's Interrupt is off while the session asks, and says why", () => {
  phone();
  const asking = card({ lane: "waiting_on_me", interrupt_block_reason: "waiting_on_me", composer_available: false, composer_block_reason: "waiting_on_me" });
  render(threadAt(asking));
  fireEvent.click(screen.getByRole("button", MORE));
  const item = screen.getAllByRole("button", { name: "Interrupt" }).find((b) => b.classList.contains("menu-item")) as HTMLButtonElement;
  expect(item.disabled).toBe(true);
  const why = document.getElementById(item.getAttribute("aria-describedby") ?? "");
  expect(why?.textContent).toMatch(/Esc would answer its question/);
  expect(item.closest(".menu-panel")?.contains(why)).toBe(true); // visible beside it, in the menu
  vi.unstubAllGlobals();
});

// 005 review (INFO): a terminal frame that loads again never gets Ctrl+] twice.
test("Ctrl+] is hooked once per terminal document, however often it loads", () => {
  const frame = document.createElement("iframe");
  document.body.appendChild(frame);
  const leave = vi.fn();
  leaveWithCtrlBracket(frame, leave);
  leaveWithCtrlBracket(frame, leave); // a second load event on the same document
  frame.contentDocument?.dispatchEvent(new KeyboardEvent("keydown", { ctrlKey: true, code: "BracketRight", key: "]", bubbles: true }));
  expect(leave).toHaveBeenCalledTimes(1);
  frame.remove();
});

// 005 review pass 2 (Principle V): a queue permission whose card could not be fetched is not
// "answered": the summary's title stays and the failure is said.
test("a failed fetch never reads as an answered permission", async () => {
  const cards = vi.spyOn(client, "cards").mockRejectedValue(new Error("down"));
  const e: QueueEntry = {
    project: "harbour", kind: "permission", state: "waiting_on_me",
    item: { name: "app", kind: "member_session", lane: "waiting_on_me", card: "k1", reason: null, error: false, tool: "Bash" },
  };
  render(
    <LiveContext.Provider value={live()}>
      <QueueDetail entry={e} index={0} total={1} previous={null} next={null} layout="split" />
    </LiveContext.Provider>,
  );
  await waitFor(() => expect(screen.getByRole("alert").textContent).toBe("Something went wrong. Try again."));
  expect(screen.queryByText("This no longer needs you.")).toBeNull();
  expect(screen.getByRole("heading", { level: 1 }).textContent).toMatch(/app/);
  cards.mockRestore();
});

// 005 review pass 2: the Arabic catalogue's own plural forms, with Arabic-Indic digits.
import { countOptions } from "../../src/components/numbers";

test("Arabic counts pick Arabic plural forms and digits", async () => {
  const ar = JSON.parse(readFileSync(join(process.cwd(), "..", "i18n", "ar", "board.json"), "utf-8")) as object;
  i18next.addResourceBundle("ar", "board", ar);
  const tAr = i18next.getFixedT("ar", "board");
  const cases: [number, string][] = [[0, "zero"], [1, "one"], [2, "two"], [3, "few"], [11, "many"]];
  const forms = cases.map(([n]) => tAr("header.needs_you", countOptions(n, "ar")));
  const raw = ar as { header: Record<string, string> };
  const expected = cases.map(([n, f]) =>
    (raw.header[`needs_you_${f}`] ?? "").replace("{{count}}", `\u2068${new Intl.NumberFormat("ar").format(n)}\u2069`),
  );
  expect(forms).toEqual(expected);
  expect(new Set(forms).size).toBe(5);
});
