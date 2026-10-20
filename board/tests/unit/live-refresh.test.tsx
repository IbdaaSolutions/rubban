/// <reference types="node" />
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { act, cleanup, render, screen, within } from "@testing-library/react";
import i18next from "i18next";
import { initReactI18next } from "react-i18next";
import { afterEach, beforeAll, expect, test, vi } from "vitest";

import { fireEvent, waitFor } from "@testing-library/react";

import type { ConversationItem, RoomMessage } from "../../src/api";
import { ConversationActions } from "../../src/app/ConversationActions";
import { ConversationState } from "../../src/components/ConversationState";
import { mergeNewest, prunedSince } from "../../src/app/Conversation";
import { LiveContext, type Live } from "../../src/app/live";
import { useLiveRefresh } from "../../src/app/refresh";
import { Thread } from "../../src/app/Thread";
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
  ...over,
});

const PRUNED = "Older messages were removed by the retention setting.";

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
  vi.unstubAllGlobals();
});

test("branch: the board goes to the new conversation's record while it is starting", async () => {
  answer(202, { conversation: item({ id: "c2", origin: "branch", origin_id: "c1", starting: true }) });
  window.location.hash = "#/c/c1";
  render(<ConversationActions conversation={item()} onChanged={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "Branch into a new conversation" }));
  await waitFor(() => expect(window.location.hash).toBe("#/c/c2"));
  vi.unstubAllGlobals();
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
  expect(fetchMock).not.toHaveBeenCalled(); // nothing before the confirmation
  fireEvent.click(screen.getByRole("button", { name: "Try to resume" }));
  await waitFor(() =>
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/conversations/c1/resume",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ confirm_unknown: true }) }),
    ),
  );
  expect(window.location.hash).toBe("#/c/c1"); // starting: its record, not the live thread
  vi.unstubAllGlobals();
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
  vi.unstubAllGlobals();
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
  vi.unstubAllGlobals();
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
  const { NewConversationDialog } = await import("../../src/app/NewConversation");
  const fetchMock = vi.fn(async (url: string) =>
    url.endsWith("/presets")
      ? new Response(JSON.stringify({ presets: [{ name: "review", mode: "plan", model: "opus", brief: true, side_windows: false }] }))
      : new Response(JSON.stringify({ conversation: item({ starting: true }), warning: null }), { status: 202 }),
  );
  vi.stubGlobal("fetch", fetchMock);
  render(
    <LiveContext.Provider value={live()}>
      <NewConversationDialog project="harbour" thread="app" onClose={vi.fn()} />
    </LiveContext.Provider>,
  );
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
  vi.unstubAllGlobals();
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
  vi.unstubAllGlobals();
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
  vi.unstubAllGlobals();
});

// FR-041 (T075): a lead plan conversation may name members; only then is the picker offered and
// `with` sent. Each member's outcome is said on its own, with its link or its refusal.
test("a lead plan names members: sent as `with`, each member's outcome said apart", async () => {
  const { NewConversationDialog } = await import("../../src/app/NewConversation");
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
  render(
    <LiveContext.Provider value={live()}>
      <NewConversationDialog project="harbour" thread="room" onClose={vi.fn()} />
    </LiveContext.Provider>,
  );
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
  expect(screen.getByText(/Another conversation is running in this folder/)).toBeTruthy();
  expect(screen.getByRole("link", { name: "Open that conversation", hidden: true }).getAttribute("href")).toBe("#/c/S0");
  vi.unstubAllGlobals();
});

test("a member's conversation never offers the member picker", async () => {
  const { NewConversationDialog } = await import("../../src/app/NewConversation");
  answer(200, { presets: [] });
  render(
    <LiveContext.Provider value={live()}>
      <NewConversationDialog project="harbour" thread="app" onClose={vi.fn()} />
    </LiveContext.Provider>,
  );
  fireEvent.click(screen.getByRole("radio", { name: /Plan first/, hidden: true }));
  expect(screen.queryAllByRole("checkbox", { hidden: true })).toHaveLength(0);
  vi.unstubAllGlobals();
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
  vi.unstubAllGlobals();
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
  vi.unstubAllGlobals();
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
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(spaceList))));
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
  vi.unstubAllGlobals();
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
  vi.unstubAllGlobals();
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
  vi.unstubAllGlobals();
});

// US8 (T090; FR-070 to FR-072): "in its own copy" only for a member whose copies are allowed;
// where Claude Code will create it is shown before starting, as the service reports it; stopping a
// copy conversation says the copy is the user's.
test("own copy: offered only when allowed; where it will be shown first; started only once confirmed", async () => {
  const { NewConversationDialog } = await import("../../src/app/NewConversation");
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
  const { unmount } = render(
    <LiveContext.Provider value={live()}>
      <NewConversationDialog project="harbour" thread="site" onClose={vi.fn()} />
    </LiveContext.Provider>,
  );
  await waitFor(() => expect(calls.some((c) => c.url === "/api/v1/projects/harbour")).toBe(true));
  expect(screen.queryByRole("radio", { name: /In its own copy/, hidden: true })).toBeNull(); // not allowed
  unmount();
  render(
    <LiveContext.Provider value={live()}>
      <NewConversationDialog project="harbour" thread="app" onClose={vi.fn()} />
    </LiveContext.Provider>,
  );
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
  vi.unstubAllGlobals();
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
  vi.unstubAllGlobals();
});
