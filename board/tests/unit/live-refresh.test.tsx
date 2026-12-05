/// <reference types="node" />
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { act, cleanup, render, screen, within } from "@testing-library/react";
import i18next from "i18next";
import { I18nextProvider, initReactI18next } from "react-i18next";
import { afterEach, beforeAll, expect, test, vi } from "vitest";

import { fireEvent, waitFor } from "@testing-library/react";

import { ApiError, api, appendThread, connectLive, LIVE_SILENCE_MS, liveOrder, setCsrf, uploadAttachment, type CardData, type TicketDetail, type UsageReport, type ConversationItem, type Prompt, type RoomMessage } from "../../src/api";
import { MAX_ATTACHMENTS, planChips, readyIds, sendState, type Chip } from "../../src/app/Attachments";
import { insertAtCaret, orderPrompts } from "../../src/app/SavedPrompts";
import { ConversationActions, destination, followWhenRunning } from "../../src/app/ConversationActions";
import { ConversationState } from "../../src/components/ConversationState";
import { Conversation, mergeNewest, prunedSince } from "../../src/app/Conversation";
import { batchByFrame, LiveContext, type Live } from "../../src/app/live";
import { NewConversationDialog } from "../../src/app/NewConversation";
import { useLiveRefresh } from "../../src/app/refresh";
import { Messages } from "../../src/app/Messages";
import { PromptEditor } from "../../src/app/PromptEditor";
import { PermissionCard } from "../../src/components/PermissionCard";
import { Thread } from "../../src/app/Thread";
import { Agents, SidebarButton } from "../../src/app/Sidebar";
import { NeedsPinned } from "../../src/app/LeftPane";
import { NotInTicket } from "../../src/app/Roster";
import { TicketDialog } from "../../src/app/TicketActions";
import { PlanWindows } from "../../src/app/BoardFacts";
import { AgentTile } from "../../src/components/AgentTile";
import { ContextMeter } from "../../src/components/ContextMeter";
import { knownSum } from "../../src/components/usage";
import { Report } from "../../src/app/Usage";
import { displayState } from "../../src/components/displayState";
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
  summaryAge: () => 0,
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
  plan: null,
  ticket: null,
  ...over,
});

/** The live thread of one card (the lead's room: ``thread="room"``). */
const threadAt = (c: CardData, thread = "app") => (
  <LiveContext.Provider value={live({ cards: [c] })}>
    <Thread thread={thread} />
  </LiveContext.Provider>
);

/** Unfold the session strip under the thread's name: every reading with its source on screen. */
const openFacts = () => {
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.open = true; };
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) { this.open = false; };
  if (document.querySelector("dialog.statusbar-sheet")) return;
  fireEvent.click(screen.getByRole("button", { name: "More actions" }));
  fireEvent.click(screen.getByRole("button", { name: "Session facts" }));
};

/** A reading's source and age, as the session's facts say it. */
const whyOf = (fact: Element | null | undefined) => fact?.querySelector(".fact-why")?.textContent;

/** Open the box's saved prompts (a sheet at every size, 010 FR-008) and press the one labelled so. */
const promptsSheet = async () => {
  fireEvent.click(screen.getByRole("button", { name: "Saved prompts" }));
  return waitFor(() => document.querySelector("dialog.saved-prompts-sheet") as HTMLDialogElement);
};
const pickPrompt = (sheet: Element, label: string) =>
  fireEvent.click(
    [...sheet.querySelectorAll(".saved-prompts-use")].find((b) => b.querySelector(".saved-prompts-label")?.textContent === label) as Element,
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
  truncated: false, missed: false, origin: null, created_at: "2026-10-20T10:00:00Z", attachments: [],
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
  resumable: { value: "available", reason: null }, session_lock: null, ...over,
});

function answer(status: number, body: unknown) {
  const fetchMock = vi.fn(async () => new Response(JSON.stringify(body), { status }));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

test("resume: offered as a probability, then the live thread once the service says running", async () => {
  const fetchMock = answer(202, { conversation: item({ running: true, state: "running", resumable: null }) });
  const changed = vi.fn();
  window.history.replaceState(null, "", "/-/record/c1");
  render(<ConversationActions conversation={item()} onChanged={changed} />);
  expect(screen.getByText("Can probably be resumed: Claude Code still keeps this conversation.")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Resume" }));
  await waitFor(() => expect(window.location.pathname).toBe("/harbour/agents/app"));
  expect(fetchMock).toHaveBeenCalledWith("/api/v1/conversations/c1/resume", expect.objectContaining({ method: "POST" }));
  expect(changed).toHaveBeenCalledWith(expect.objectContaining({ id: "c1", running: true }));
});

test("branch: the board goes to the new conversation's record while it is starting", async () => {
  answer(202, { conversation: item({ id: "c2", origin: "branch", origin_id: "c1", starting: true }) });
  window.history.replaceState(null, "", "/-/record/c1");
  render(<ConversationActions conversation={item()} onChanged={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "Branch into a new conversation" }));
  await waitFor(() => expect(window.location.pathname).toBe("/-/record/c2"));
});

test("unknown: no plain Resume; trying anyway asks first and says so to the service (FR-013)", async () => {
  const fetchMock = answer(202, { conversation: item({ starting: true, resumable: null }) });
  window.history.replaceState(null, "", "/-/record/c1");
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
  expect(window.location.pathname).toBe("/-/record/c1"); // starting: its record, not the live thread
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

// 013: a stopped thread of a stored conversation (after a plain Reopen) is continued in place:
// Resume goes to the service; never while its ticket is closed; "rub up" only with no conversation.
test("a stopped thread offers its conversation's Resume in place, not rub up; none while its ticket is closed", async () => {
  const hint = i18next.t("thread.not_running", { name: "app" });
  const shown = (c: ConversationItem, meta: Live["threadMeta"] = { app: { conversation: "c1", pruned: false } }) => {
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) =>
      new Response(
        JSON.stringify(
          init?.method === "POST"
            ? { conversation: item({ running: true, state: "running", resumable: null }) }
            : { conversation: c, record: { messages: [], before: null } },
        ),
        { status: url.endsWith("/resume") ? 202 : 200 },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);
    const view = render(
      <LiveContext.Provider value={live({ threadMeta: meta })}>
        <Thread thread="app" />
      </LiveContext.Provider>,
    );
    return { fetchMock, view };
  };
  const open = shown(item());
  fireEvent.click(await screen.findByRole("button", { name: "Resume" }));
  await waitFor(() => expect(open.fetchMock).toHaveBeenCalledWith("/api/v1/conversations/c1/resume", expect.objectContaining({ method: "POST" })));
  expect(screen.queryByText(hint)).toBeNull();
  open.view.unmount();

  const closed = shown(item({ ticket_outcome: "done" }));
  await waitFor(() => expect(closed.fetchMock).toHaveBeenCalled());
  await act(async () => new Promise((r) => setTimeout(r, 0))); // its answer is in
  expect(screen.queryByRole("button", { name: "Resume" })).toBeNull();
  closed.view.unmount();

  shown(item(), {});
  expect(screen.getByText(hint)).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Resume" })).toBeNull();
  vi.unstubAllGlobals();
});

// 002 US3 (T058): addresses name their project; addresses from before projects still parse.
test("routes: Home, projects, their places, legacy forms, and round trips", async () => {
  const { href, legacy, parse } = await import("../../src/app/router");
  expect(parse("/")).toEqual({ name: "home" });
  expect(parse("")).toEqual({ name: "home" });
  expect(parse("/atlas")).toEqual({ name: "list", project: "atlas" });
  expect(parse("/atlas/agents/mobile/terminal")).toEqual({ name: "thread", project: "atlas", thread: "mobile", terminal: true });
  expect(parse("/atlas/history")).toEqual({ name: "history", project: "atlas", thread: null });
  expect(parse("/-/record/abc")).toEqual({ name: "conversation", id: "abc" });
  expect(parse("/x/agents/%E0%A4%A")).toEqual({ name: "home" }); // unreadable: never a crash
  // Old "#/…" addresses, those from before projects included, read as what they meant.
  expect(legacy("#/")).toEqual({ name: "home" });
  expect(legacy("#/p/atlas")).toEqual({ name: "list", project: "atlas" });
  expect(legacy("#/p/atlas/t/mobile/terminal")).toEqual({ name: "thread", project: "atlas", thread: "mobile", terminal: true });
  expect(legacy("#/t/app")).toEqual({ name: "thread", project: null, thread: "app", terminal: false });
  expect(legacy("#/history/room")).toEqual({ name: "history", project: null, thread: "room" });
  expect(legacy("#/c/abc")).toEqual({ name: "conversation", id: "abc" });
  expect(legacy("#/p/x/t/%E0%A4%A")).toEqual({ name: "home" });
  for (const h of ["/a%20b/agents/web-", "/atlas/history/lead", "/-/record/abc", "/-/users", "/"]) {
    const [path, query = ""] = h.split("?");
    expect(href(parse(path ?? "", query))).toBe(h);
  }
});

// G005: a project start answers per session; what did not start is said, with its reason and,
// for a held folder, the conversation holding it.
test("after a project start, the sessions that did not start are listed with why", async () => {
  vi.spyOn((await import("../../src/api")).api.tickets, "list").mockResolvedValue({ items: [] } as never); // no open conversations
  vi.spyOn((await import("../../src/api")).api, "replies").mockResolvedValue({ items: [] });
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
  expect(report.textContent).toContain(i18next.t("errors.folder_held"));
  expect(report.textContent).toContain("The session couldn't be started on the host."); // the lead
  expect(report.textContent).not.toContain("backend"); // it started
  expect(screen.getByRole("link", { name: "Open that conversation" }).getAttribute("href")).toBe("/-/record/c9");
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
    truncated: false, missed: false, origin: null, created_at: "2026-10-19T10:00:00Z", attachments: [],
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
    missed: false, origin: null, created_at: "2026-10-19T10:00:00Z", attachments: [],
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
  expect(screen.getByRole("link", { name: "Open its conversation", hidden: true }).getAttribute("href")).toBe("/-/record/A1");
  expect(screen.getByText("Its plan conversation didn't start.")).toBeTruthy();
  expect(screen.getByText(i18next.t("errors.folder_held_by", { title: "S0" }))).toBeTruthy(); // named by its short id
  expect(screen.getByRole("link", { name: "Open that conversation", hidden: true }).getAttribute("href")).toBe("/-/record/S0");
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
        messages={[{ id: "m1", author: "agent", user: null, user_removed: false, mine: false, mentions: [], text: "p", truncated: false, missed: false, origin: null, created_at: "2026-10-19T10:00:00Z", attachments: [] }]}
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
  await waitFor(() => expect(screen.getByRole("link", { name: "Open that conversation", hidden: true }).getAttribute("href")).toBe("/-/record/c6"));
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
  vi.spyOn((await import("../../src/api")).api.tickets, "list").mockResolvedValue({ items: [] } as never); // no open conversations
  vi.spyOn((await import("../../src/api")).api, "replies").mockResolvedValue({ items: [] });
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
  expect(screen.getByRole("link", { name: "Manage spaces" }).getAttribute("href")).toBe("/-/spaces");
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
  vi.spyOn((await import("../../src/api")).api.tickets, "list").mockResolvedValue({ items: [] } as never); // no open conversations
  vi.spyOn((await import("../../src/api")).api, "replies").mockResolvedValue({ items: [] });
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
  fireEvent.click(screen.getByRole("button", { name: "More actions" }));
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
  message_policy: "accept", tool: null, permission: null, can_answer: false,
  session_lock: null, retry_block_reason: null, compact_block_reason: null, restart_block_reason: null, attach_block_reason: null, ...over,
});

test("an empty conversation says so, and how to start: write below, or how writing is turned on", () => {
  const { rerender } = render(threadAt(card()));
  expect(screen.getByText("No messages yet.")).toBeTruthy();
  expect(screen.getByText("Write below to start.")).toBeTruthy();
  // The record's notice is behind the head's ⓘ on every layout (010 FR-017), and says it there.
  expect(screen.queryByText(/as Claude Code reports them/)).toBeNull();
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.open = true; };
  fireEvent.click(screen.getByRole("button", MORE));
  fireEvent.click(screen.getByRole("button", { name: i18next.t("thread.about") }));
  expect(screen.getByText(/as Claude Code reports them/)).toBeTruthy();
  fireEvent.keyDown(document.querySelector("dialog.bottom-sheet") as HTMLDialogElement, { key: "Escape" });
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
  expect(alert.textContent).toContain(i18next.t("errors.folder_held_by", { title: "Fix the login page" }));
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
  fireEvent.click(screen.getByRole("button", MORE));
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
    </LiveContext.Provider>,
  );
  expect(screen.getByText("Reply to the lead")).toBeTruthy();
  expect(screen.getByText("Reply to ⁨web⁩")).toBeTruthy();
  expect(screen.getByText("Reply to a message from another session")).toBeTruthy(); // unnamed
  expect(document.querySelector(".thread-activity")?.textContent).toContain("⁨web⁩");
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
  // 005: said to assistive technology; the head's one line keeps only the "on" mark visible, and
  // the session's facts say it on screen.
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
  window.history.replaceState(null, "", "/-/record/c1");
  const { rerender } = render(record(0));
  await screen.findByRole("heading", { name: "t" });
  rerender(record(1, RUNNING));
  await act(async () => new Promise((r) => setTimeout(r, 20)));
  expect(window.location.pathname).toBe("/-/record/c1");
});

test("a start from this board follows its session to the live thread once, then forgets", async () => {
  followWhenRunning.clear();
  let now = STARTING;
  serveConversation(() => now);
  window.history.replaceState(null, "", destination(STARTING));
  expect(window.location.pathname).toBe("/-/record/c1");
  const { rerender } = render(record(0));
  await screen.findByRole("heading", { name: "t" });
  expect(window.location.pathname).toBe("/-/record/c1"); // starting: its record
  now = RUNNING;
  rerender(record(1, RUNNING));
  await waitFor(() => expect(window.location.pathname).toBe("/harbour/agents/app"));
  expect(followWhenRunning.has("c1")).toBe(false);
});

test("a failed start, or leaving its record, forgets the follow", async () => {
  // Failed: seen stopped, then running later (resumed elsewhere): the record stays.
  followWhenRunning.clear();
  let now = STOPPED;
  serveConversation(() => now);
  window.history.replaceState(null, "", destination(STARTING));
  const first = render(record(0));
  await screen.findByRole("heading", { name: "t" });
  now = RUNNING;
  first.rerender(record(1, RUNNING));
  await act(async () => new Promise((r) => setTimeout(r, 20)));
  expect(window.location.pathname).toBe("/-/record/c1");
  first.unmount();
  // Back before the session was seen: opening the record later does not bounce to live.
  now = STARTING;
  window.history.replaceState(null, "", destination(STARTING));
  const second = render(record(0));
  await screen.findByRole("heading", { name: "t" });
  second.unmount();
  window.history.replaceState(null, "", "/-/record/c1");
  now = RUNNING;
  render(record(0));
  await screen.findByRole("heading", { name: "t" });
  await act(async () => new Promise((r) => setTimeout(r, 20)));
  expect(window.location.pathname).toBe("/-/record/c1");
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
  const item = () => screen.getByRole("button", { name: "Interrupt" }) as HTMLButtonElement;
  fireEvent.click(screen.getByRole("button", MORE));
  fireEvent.click(item());
  // POSTs only: the composer also reads the project's saved prompts (006).
  await waitFor(() => expect(posts(fetchMock)).toHaveLength(1));
  // While it is under way, reopened from the menu: off, so a second tap sends nothing.
  fireEvent.click(screen.getByRole("button", MORE));
  expect(item().disabled).toBe(true);
  fireEvent.click(item());
  await act(async () => release(new Response(JSON.stringify({ outcome: "interrupted" }), { status: 202 })));
  expect(await screen.findByText(INTERRUPT_SENT)).toBeTruthy();
  expect(fetchMock).toHaveBeenCalledWith("/api/v1/cards/k1/interrupt", expect.objectContaining({ method: "POST" }));
  expect(posts(fetchMock)).toHaveLength(1);
  expect(item().disabled).toBe(false);
  fireEvent.click(screen.getByRole("button", MORE));
  // Waiting on you: the notice gives way to the card, and does not return when the wait ends.
  rerender(threadAt({ ...working, lane: "waiting_on_me", interrupt_block_reason: "waiting_on_me" }));
  rerender(threadAt(working));
  expect(screen.queryByText(INTERRUPT_SENT)).toBeNull();
  // The service could not confirm the session stopped: said plainly, never "stopped".
  fireEvent.click(screen.getByRole("button", MORE));
  fireEvent.click(item());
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
  const tabs = () => document.querySelectorAll("a.tab-link");
  expect(tabs()).toHaveLength(2);
  fireEvent.click(screen.getByRole("button", { name: /Close \p{Cf}*app/u }));
  expect(tabs()).toHaveLength(0); // 016 FR-028: the strip shows only with two or more open
  rerender(
    <LiveContext.Provider value={value}>
      <TabStrip current="room" />
    </LiveContext.Provider>,
  );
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
  const entry = (kind: Exclude<QueueEntry["kind"], "agent_request">, lane: CardData["lane"]): QueueEntry => ({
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
      <Queue entries={queueOf(projects)} shown={projects} />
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
  // On screen, not hidden text (016 FR-023, FR-024), and not a title as well (005 review pass 2, I4).
  expect(link?.querySelector(".queue-src")?.textContent).toMatch(/^⁨Claude Code \(Stop\)⁩, ⁨.+ ago⁩$/);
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
        <Agents ticket={null} selected={null} />
      </LiveContext.Provider>,
    );
    expect(screen.getByRole("heading", { name: /Agents/ }).textContent).toContain("١٣");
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
    // 010 review (FR-011): at either end there is no dead arrow, only none.
    expect(screen.queryByRole("link", { name: i18next.t("queue.previous") })).toBeNull();
    expect(screen.queryByRole("link", { name: i18next.t("queue.next") })).toBeNull();
    expect(document.querySelectorAll(".queue-pager [aria-disabled]")).toHaveLength(0);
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
  // 010 FR-015: on a phone ⋯ is a bottom sheet; the reason is beside it there, on screen.
  expect(item.closest(".thread-sheet-menu")?.contains(why)).toBe(true);
  expect(item.closest("dialog.bottom-sheet")).toBeTruthy();
  vi.unstubAllGlobals();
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

// 006 T008: an image upload sends the raw bytes with its own type, the display name in the query
// and the CSRF header; an old token is refreshed and retried once; a refusal keeps its code.
test("uploadAttachment sends raw bytes with CSRF, retries a stale token once, and keeps the code", async () => {
  type Sent = { method: string; url: string; headers: Record<string, string>; body: unknown };
  const sent: Sent[] = [];
  const answers: { status: number; body: unknown }[] = [
    { status: 403, body: { error: { code: "csrf" } } },
    { status: 201, body: { id: "a1", name: "shot 1.png", size: 3, media_type: "image/png" } },
    { status: 413, body: { error: { code: "attachment_too_large", params: { max: 10485760 } } } },
  ];
  class FakeXhr {
    status = 0;
    responseText = "";
    withCredentials = false;
    upload: { onprogress: ((e: { lengthComputable: boolean; loaded: number; total: number }) => void) | null } = { onprogress: null };
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;
    onabort: (() => void) | null = null;
    private req: Sent = { method: "", url: "", headers: {}, body: null };
    open(method: string, url: string) {
      this.req = { method, url, headers: {}, body: null };
    }
    setRequestHeader(k: string, v: string) {
      this.req.headers[k] = v;
    }
    abort() {
      this.onabort?.();
    }
    send(body: unknown) {
      this.req.body = body;
      sent.push(this.req);
      const answer = answers.shift() ?? { status: 500, body: {} };
      queueMicrotask(() => {
        this.upload.onprogress?.({ lengthComputable: true, loaded: 1, total: 2 });
        this.status = answer.status;
        this.responseText = JSON.stringify(answer.body);
        this.onload?.();
      });
    }
  }
  vi.stubGlobal("XMLHttpRequest", FakeXhr);
  vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(JSON.stringify({ csrf: "fresh" }), { status: 200 }))));
  setCsrf("stale");
  const file = new File(["abc"], "shot 1.png", { type: "image/png" });
  const progress: number[] = [];
  try {
    const got = await uploadAttachment({ card: "k1" }, file, (f) => progress.push(f));
    expect(got.id).toBe("a1");
    expect(sent.map((r) => [r.method, r.url, r.headers["x-rubban-csrf"], r.headers["content-type"]])).toEqual([
      ["POST", "/api/v1/cards/k1/attachments?name=shot%201.png", "stale", "image/png"],
      ["POST", "/api/v1/cards/k1/attachments?name=shot%201.png", "fresh", "image/png"],
    ]);
    expect(sent.every((r) => r.body === file)).toBe(true);
    expect(progress.at(-1)).toBe(1);
    const refused = await uploadAttachment({ conversation: "c1" }, file).catch((e: unknown) => e);
    expect(sent.at(-1)?.url).toBe("/api/v1/conversations/c1/attachments?name=shot%201.png");
    expect(refused).toBeInstanceOf(ApiError);
    expect([(refused as ApiError).status, (refused as ApiError).code, (refused as ApiError).params]).toEqual([
      413, "attachment_too_large", { max: 10485760 },
    ]);
  } finally {
    setCsrf(null);
    vi.unstubAllGlobals();
  }
});

// 006 T013: a saved prompt goes in at the caret (or is the box, when empty), never altered; a
// thread shows its own prompts first (the member's, or the lead's in the room), then the
// project's, each by label; other members' never.
const prompt = (id: string, scope: Prompt["scope"], label: string, member: string | null = null): Prompt => ({
  id, scope, member, label, text: `${label} text`, created_by: "owner", created_at: "2026-10-21T10:00:00Z", updated_at: null,
});

test("saved prompts: insert at the caret, and this thread's own first, then the project's, by label", () => {
  expect(insertAtCaret("", 0, 0, "Run the tests")).toEqual({ value: "Run the tests", caret: 13 });
  expect(insertAtCaret("Hello world", 5, 5, ", ")).toEqual({ value: "Hello,  world", caret: 7 });
  expect(insertAtCaret("Hello world", 6, 11, "there")).toEqual({ value: "Hello there", caret: 11 }); // over a selection
  expect(insertAtCaret("abc", 99, 99, "!")).toEqual({ value: "abc!", caret: 4 }); // a stale caret stays inside
  const arabic = "  شغّل الاختبارات\n"; // spaces and the new line kept: never trimmed (FR-013)
  expect(insertAtCaret("x", 1, 1, arabic).value).toBe(`x${arabic}`);

  const all = [
    prompt("p1", "project", "Summarise"),
    prompt("m1", "member", "Zed", "app"),
    prompt("o1", "member", "Other", "web"),
    prompt("l1", "lead", "Plan"),
    prompt("p2", "project", "Open a PR"),
    prompt("m2", "member", "Check", "app"),
  ];
  const labels = (ps: Prompt[]) => ps.map((p) => p.id);
  expect(labels(orderPrompts(all, { kind: "member", name: "app" }, "en"))).toEqual(["m2", "m1", "p2", "p1"]);
  expect(labels(orderPrompts(all, { kind: "lead" }, "en"))).toEqual(["l1", "p2", "p1"]);
});

const chip = (over: Partial<Chip>): Chip => ({
  key: "k", name: "shot.png", size: 3, url: null, state: "done", progress: 1, id: "a", error: null, ...over,
});

// 006 T018: Send waits for every upload, may carry images alone, and a sixth image is refused
// here with its reason; the rest keep their order.
test("send rule with images: never while uploading, images alone are enough, at most five", () => {
  expect(sendState("", [])).toBe("empty");
  expect(sendState("  ", [])).toBe("empty");
  expect(sendState("hi", [])).toBe("ready");
  expect(sendState("", [chip({ id: "a1" })])).toBe("ready");
  expect(sendState("hi", [chip({ id: "a1" }), chip({ key: "u", state: "uploading", id: null, progress: 0.4 })])).toBe("uploading");
  expect(sendState("", [chip({ state: "failed", id: null, error: { code: "not_an_image", params: {} } })])).toBe("empty");
  expect(readyIds([chip({ id: "a2" }), chip({ state: "failed", id: null }), chip({ id: "a1" })])).toEqual(["a2", "a1"]);

  let n = 0;
  const png = (name: string, size = 10) => new File(["x".repeat(size)], name, { type: "image/png" });
  const four = Array.from({ length: 4 }, (_, i) => chip({ key: `c${i}`, id: `a${i}` }));
  const planned = planChips(four, [png("five.png"), png("six.png"), new File(["x"], "notes.txt", { type: "text/plain" })], () => `n${(n += 1)}`);
  expect(planned.map((p) => [p.chip.name, p.chip.state, p.chip.error?.code ?? null, p.file !== null])).toEqual([
    ["five.png", "uploading", null, true],
    ["six.png", "failed", "too_many_attachments", false],
    ["notes.txt", "failed", "not_an_image", false],
  ]);
  expect(planned[1]?.chip.error?.params).toEqual({ max: MAX_ATTACHMENTS });
  // A refused chip does not take a place: four plus a failed one still leaves room for a fifth.
  expect(planChips([...four, chip({ key: "f", state: "failed", id: null })], [png("five.png")], () => "z")[0]?.chip.state).toBe("uploading");
  const big = new File([], "big.png", { type: "image/png" });
  Object.defineProperty(big, "size", { value: 10_485_761 });
  expect(planChips([], [big], () => "b")[0]?.chip.error).toEqual({ code: "attachment_too_large", params: { max: 10_485_760 } });
});

test("composer: a chip fills the box without sending; Send waits for the upload, then sends the image alone", async () => {
  const listed = [prompt("p1", "project", "Run the tests"), prompt("m1", "member", "Check", "app"), prompt("o1", "member", "Other", "web")];
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) =>
    url.endsWith("/prompts") && (init?.method ?? "GET") === "GET"
      ? new Response(JSON.stringify({ prompts: listed }))
      : new Response(JSON.stringify({ outcome: "delivered" }), { status: 202 }),
  );
  vi.stubGlobal("fetch", fetchMock);
  let finish: (() => void) | null = null;
  class HeldXhr {
    status = 0;
    responseText = "";
    withCredentials = false;
    upload = { onprogress: null as ((e: { lengthComputable: boolean; loaded: number; total: number }) => void) | null };
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;
    onabort: (() => void) | null = null;
    open() {}
    setRequestHeader() {}
    abort() {
      this.onabort?.();
    }
    send() {
      finish = () => {
        this.status = 201;
        this.responseText = JSON.stringify({ id: "a1", name: "shot.png", size: 2048, media_type: "image/png" });
        this.onload?.();
      };
    }
  }
  vi.stubGlobal("XMLHttpRequest", HeldXhr);
  try {
    const { container } = render(threadAt(card()));
    sheetStub();
    let sheet = await promptsSheet();
    await within(sheet).findByText("Check");
    const uses = Array.from(sheet.querySelectorAll(".saved-prompts-use .saved-prompts-label")).map((b) => b.textContent);
    expect(uses).toEqual(["Check", "Run the tests"]); // the member's own, then the project's; never web's
    const box = screen.getByLabelText(`Message to ${"⁨app⁩"}`) as HTMLTextAreaElement;
    pickPrompt(sheet, "Run the tests");
    expect(box.value).toBe("Run the tests text"); // an empty box becomes the text
    fireEvent.focus(box);
    box.setSelectionRange(3, 3);
    sheet = await promptsSheet();
    pickPrompt(sheet, "Check");
    expect(box.value).toBe("RunCheck text the tests text"); // at the caret, as written
    expect(posts(fetchMock)).toHaveLength(0); // nothing sent by a chip
    fireEvent.change(box, { target: { value: "" } });

    const send = screen.getByRole("button", { name: "Send" }) as HTMLButtonElement;
    expect(send.disabled).toBe(true); // nothing to send yet
    const input = container.querySelector("input[type=file]") as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File(["xy"], "shot.png", { type: "image/png" })] } });
    expect(await screen.findByText(/^Uploading, /)).toBeTruthy();
    expect(send.disabled).toBe(true); // in flight: Send waits, and says why
    expect(screen.getByText("Uploading… Send is available once every image is attached.")).toBeTruthy();
    expect(send.getAttribute("aria-describedby")).toBeTruthy();
    await act(async () => finish?.());
    await waitFor(() => expect(send.disabled).toBe(false)); // an image alone is enough
    expect(screen.getByRole("list", { name: "Images to send" }).textContent).toContain("shot.png");
    fireEvent.click(send);
    await waitFor(() => expect(posts(fetchMock)).toHaveLength(1));
    const [url, init] = posts(fetchMock)[0] as [string, RequestInit];
    expect(url).toBe("/api/v1/cards/k1/compose");
    expect(JSON.parse(String(init.body))).toEqual({ text: "", attachments: ["a1"] });
    await waitFor(() => expect(screen.queryByRole("list", { name: "Images to send" })).toBeNull()); // cleared after delivery
  } finally {
    vi.unstubAllGlobals();
  }
});

test("Attach is off with the card's reason, said to screen readers too", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ prompts: [] }))));
  try {
    render(threadAt(card({ attach_block_reason: "too_old" })));
    const attach = screen.getByRole("button", { name: "Attach image" }) as HTMLButtonElement;
    expect(attach.getAttribute("aria-disabled")).toBe("true"); // a press says why (010 FR-011)
    const reason = document.getElementById(attach.getAttribute("aria-describedby") ?? "");
    expect(reason?.textContent).toBe("Attaching images needs a newer Claude Code on the host.");
  } finally {
    vi.unstubAllGlobals();
  }
});

// 006 T021/T022: a locked conversation turns off everything on the board that would type into
// its session, each saying why through the lock line; Answer in terminal, Stop and the record stay.
const LOCK = { by: "owner", by_removed: false, at: "2026-10-21T09:30:00Z" };
const LOCK_LINE = /^Locked from the board by owner at /;
const describedText = (el: Element) =>
  (el.getAttribute("aria-describedby") ?? "")
    .split(" ")
    .map((id) => document.getElementById(id)?.textContent ?? "")
    .join(" ");

test("locked: box, Send, Attach and prompts are off with the lock line; Unlock is offered; the menu's Lock is pressed", async () => {
  const fetchMock = vi.fn(async (url: string) =>
    url.endsWith("/prompts") ? new Response(JSON.stringify({ prompts: [] })) : new Response(JSON.stringify({ session_lock: null })),
  );
  vi.stubGlobal("fetch", fetchMock);
  try {
    const locked = card({ session_lock: LOCK, composer_available: false, composer_block_reason: "locked", attach_block_reason: "locked" });
    render(threadAt(locked));
    const box = screen.getByLabelText(`Message to ${"⁨app⁩"}`) as HTMLTextAreaElement;
    expect(box.disabled).toBe(true);
    const send = screen.getByRole("button", { name: "Send" }) as HTMLButtonElement;
    expect(send.disabled).toBe(true);
    expect(describedText(send)).toMatch(LOCK_LINE);
    const attach = screen.getByRole("button", { name: "Attach image" }) as HTMLButtonElement;
    expect(attach.getAttribute("aria-disabled")).toBe("true");
    expect(describedText(attach)).toMatch(LOCK_LINE); // the lock line, not a second sentence
    // The user's name is an LTR island inside the sentence; the header says it too.
    const lines = screen.getAllByText((_, el) => el?.tagName === "SPAN" && LOCK_LINE.test(el.textContent ?? "") && el.querySelector("bdi[dir='ltr']") !== null);
    expect(lines.length).toBeGreaterThanOrEqual(2);
    fireEvent.click(screen.getByRole("button", MORE));
    const [lockItem] = screen.getAllByRole("button", { name: "Unlock" }).filter((b) => b.classList.contains("menu-item"));
    expect(lockItem?.getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(lockItem as HTMLElement);
    await waitFor(() => expect(posts(fetchMock).map(([u]) => u)).toEqual(["/api/v1/cards/k1/unlock"]));
  } finally {
    vi.unstubAllGlobals();
  }
});

test("locked: Interrupt and Remote Control are off with the lock line; Allow and Deny too, Answer in terminal stays", () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ prompts: [] }))));
  try {
    const working = card({ lane: "working", session_lock: LOCK, composer_available: false, composer_block_reason: "locked", interrupt_block_reason: "locked" });
    const { rerender } = render(threadAt(working));
    fireEvent.click(screen.getByRole("button", { name: "More actions" }));
    const interrupt = screen.getByRole("button", { name: "Interrupt" }) as HTMLButtonElement;
    expect(interrupt.disabled).toBe(true);
    expect(describedText(interrupt)).toMatch(LOCK_LINE);
    fireEvent.click(screen.getByRole("button", { name: "More actions" }));
    rerender(threadAt(card({ session_lock: LOCK, composer_available: false, composer_block_reason: "locked", remote_control: null, remote_control_state: "off", remote_control_on_block_reason: "locked" })));
    fireEvent.click(screen.getByRole("button", { name: "More actions" }));
    const rcOn = screen.getByRole("button", { name: "Turn on Remote Control" }) as HTMLButtonElement;
    expect(rcOn.disabled).toBe(true);
    expect(describedText(rcOn)).toMatch(LOCK_LINE);
    rerender(
      threadAt(
        card({
          lane: "waiting_on_me", session_lock: LOCK, composer_available: false, composer_block_reason: "locked",
          can_answer: true, terminal_available: true, terminal_state: "ready", tool: "Bash",
          permission: { request: "r1", tool: "Bash", command: "ls", digest: "d1" },
        }),
      ),
    );
    for (const name of ["Allow once", "Deny"]) {
      const b = screen.getByRole("button", { name }) as HTMLButtonElement;
      expect(b.disabled).toBe(true);
      expect(describedText(b)).toMatch(LOCK_LINE);
    }
    expect((screen.getByRole("button", { name: "Answer in terminal" }) as HTMLButtonElement).disabled).toBe(false);
  } finally {
    vi.unstubAllGlobals();
  }
});

// 006 review: images are never sent again. "Send it again" is off for a message that was only
// images, saying why; with text it resends the text alone, saying so before the press.
test("Send it again: off with a reason for images alone; text only, said first, for text and images", async () => {
  const fetchMock = vi.fn(async () => new Response(JSON.stringify({ outcome: "sent" })));
  vi.stubGlobal("fetch", fetchMock);
  try {
    const failed = card({ error: true, reason: "api_error" });
    const shot = { id: "a1", name: "shot.png", size: 2, media_type: "image/png" };
    const { rerender } = render(<PermissionCard project="p" thread="app" name="app" card={failed} messages={[{ ...msg(""), attachments: [shot] }]} />);
    const off = screen.getByRole("button", { name: "Send it again" }) as HTMLButtonElement;
    expect(off.disabled).toBe(true);
    expect(describedText(off)).toBe("Images aren't sent again; attach them anew.");
    rerender(<PermissionCard project="p" thread="app" name="app" card={failed} messages={[{ ...msg("look"), attachments: [shot] }]} />);
    const on = screen.getByRole("button", { name: "Send it again" }) as HTMLButtonElement;
    expect(on.disabled).toBe(false);
    expect(describedText(on)).toBe("Only the text is sent again; attach the images anew.");
    expect(fetchMock).not.toHaveBeenCalled(); // a press, never automatic
    fireEvent.click(on);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({ text: "look" });
  } finally {
    vi.unstubAllGlobals();
  }
});

/** An XMLHttpRequest stand-in that answers each upload at once with ``status`` and ``body``. */
const answeringXhr = (status: number, body: object) =>
  class {
    status = 0;
    responseText = "";
    withCredentials = false;
    upload = { onprogress: null };
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;
    onabort: (() => void) | null = null;
    open() {}
    setRequestHeader() {}
    abort() {
      this.onabort?.();
    }
    send() {
      this.status = status;
      this.responseText = JSON.stringify(body);
      queueMicrotask(() => this.onload?.());
    }
  };

test("chips belong to one conversation: a new one starts empty; thumbnails are released on refusal, removal and change", async () => {
  const fetchMock = vi.fn(async (url: string) =>
    url.endsWith("/prompts") ? new Response(JSON.stringify({ prompts: [] })) : new Response(null, { status: 204 }),
  );
  vi.stubGlobal("fetch", fetchMock);
  const revoked: string[] = [];
  let n = 0;
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: () => `blob:t${(n += 1)}`, revokeObjectURL: (u: string) => revoked.push(u) }));
  const at = (conversation: string, c = card()) => (
    <LiveContext.Provider value={live({ cards: [c], project: "lockp", threadMeta: { app: { conversation, pruned: false } } })}>
      <Thread thread="app" />
    </LiveContext.Provider>
  );
  const png = (name: string) => new File(["xy"], name, { type: "image/png" });
  try {
    vi.stubGlobal("XMLHttpRequest", answeringXhr(413, { error: { code: "attachment_too_large", params: { max: 10_485_760 } } }));
    const { container, rerender } = render(at("c1"));
    const input = () => container.querySelector("input[type=file]") as HTMLInputElement;
    fireEvent.change(input(), { target: { files: [png("big.png")] } });
    await waitFor(() => expect(revoked).toEqual(["blob:t1"])); // refused: its thumbnail goes at once

    vi.stubGlobal("XMLHttpRequest", answeringXhr(201, { id: "a2", name: "shot.png", size: 2, media_type: "image/png" }));
    fireEvent.change(input(), { target: { files: [png("shot.png")] } });
    const list = await screen.findByRole("list", { name: "Images to send" });
    await waitFor(() => expect(within(list).getByText("shot.png")).toBeTruthy());
    await waitFor(() => expect(list.textContent).not.toContain("Uploading"));

    // Locked: removing a chip is off too, saying why.
    rerender(at("c1", card({ session_lock: LOCK, composer_available: false, composer_block_reason: "locked", attach_block_reason: "locked" })));
    const remove = screen.getByRole("button", { name: `Remove ${"⁨shot.png⁩"}` }) as HTMLButtonElement;
    expect(remove.disabled).toBe(true);
    expect(describedText(remove)).toMatch(LOCK_LINE);

    // Another conversation: the old chips go, and the unsent image is deleted on the service.
    rerender(at("c2"));
    await waitFor(() => expect(screen.queryByRole("list", { name: "Images to send" })).toBeNull());
    expect(revoked).toContain("blob:t2");
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith("/api/v1/attachments/a2", expect.objectContaining({ method: "DELETE" })),
    );
  } finally {
    vi.unstubAllGlobals();
  }
});

// 006 T025: Retry where the card allows it, with what it does said first; the record tags a
// Retry message instead of showing the word it typed.
test("rate-limited: Retry with its note, one request per press, and its result; absent when the card says no", async () => {
  let release: (r: Response) => void = () => undefined;
  const fetchMock = vi.fn((url: string) =>
    url.endsWith("/prompts") ? Promise.resolve(new Response(JSON.stringify({ prompts: [] }))) : new Promise<Response>((r) => (release = r)),
  );
  vi.stubGlobal("fetch", fetchMock);
  try {
    const limited = card({ error: true, reason: "rate_limit" });
    const { rerender } = render(threadAt(limited));
    const note = screen.getByText((_, el) => el?.tagName === "P" && (el.textContent ?? "").startsWith("Retry sends"));
    expect(note.textContent).toBe("Retry sends “continue” to app when you press it. Rubban never retries on its own.");
    expect(note.querySelector("bdi[dir='ltr']")?.textContent).toBe("app"); // the name an LTR island
    expect(screen.getByText("The limit may still apply.")).toBeTruthy();
    const retry = screen.getByRole("button", { name: "Retry" }) as HTMLButtonElement;
    fireEvent.click(retry);
    fireEvent.click(retry);
    await waitFor(() => expect(posts(fetchMock).map(([u]) => u)).toEqual(["/api/v1/cards/k1/retry"]));
    expect(retry.disabled).toBe(true);
    expect(retry.textContent).toBe("Sending “continue”…");
    await act(async () => release(new Response(JSON.stringify({ outcome: "delivered" }), { status: 202 })));
    expect(await screen.findAllByText("“continue” sent to ⁨app⁩.")).toBeTruthy();
    rerender(threadAt({ ...limited, retry_block_reason: "locked", session_lock: LOCK }));
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  } finally {
    vi.unstubAllGlobals();
  }
});

// 016: Retry is on the tile, the queue row and the opened item (the audit keeps a row one line).
test("a sidebar row marks a locked agent; a rate-limited row has its word and nothing to press but its state", () => {
  render(
    <LiveContext.Provider value={live({ cards: [card({ error: true, reason: "rate_limit", session_lock: LOCK, retry_block_reason: "locked" })] })}>
      <Agents ticket={null} selected={null} />
    </LiveContext.Provider>,
  );
  expect(screen.getAllByText("Locked").length).toBeGreaterThan(0);
  expect(screen.getAllByText("Limited").length).toBeGreaterThan(0);
  expect(screen.queryByRole("button", { name: `Retry ${"⁨app⁩"}` })).toBeNull();
});

test("a Retry message shows the Retry tag, never the word it typed", () => {
  render(<Messages thread="app" messages={[{ ...msg("r1"), text: "continue", kind: "retry" }, { ...msg("t1"), text: "continue" }]} />);
  expect(screen.getByText("Retry")).toBeTruthy();
  expect(screen.getAllByText("continue")).toHaveLength(1); // only the typed one
});

test("a saved prompt's author: an LTR island, the removed wording, or Someone", () => {
  const p = prompt("p1", "member", "Check", "app");
  const { rerender } = render(<PromptEditor project="harbour" scope={{ kind: "member", name: "app" }} name="app" prompt={p} onSaved={vi.fn()} onClose={vi.fn()} />);
  const saved = () => screen.getByText((_, el) => el?.tagName === "P" && (el.textContent ?? "").startsWith("Saved by"));
  expect(saved().textContent).toBe("Saved by owner");
  expect(saved().querySelector("bdi[dir='ltr']")?.textContent).toBe("owner");
  expect(screen.getByText((_, el) => el?.tagName === "SPAN" && el.textContent === "Only app")?.querySelector("bdi[dir='ltr']")).toBeTruthy();
  rerender(<PromptEditor project="harbour" scope={{ kind: "member", name: "app" }} name="app" prompt={{ ...p, created_by_removed: true }} onSaved={vi.fn()} onClose={vi.fn()} />);
  expect(saved().textContent).toBe("Saved by owner (removed)");
  rerender(<PromptEditor project="harbour" scope={{ kind: "member", name: "app" }} name="app" prompt={{ ...p, created_by: null }} onSaved={vi.fn()} onClose={vi.fn()} />);
  expect(saved().textContent).toBe("Saved by Someone");
});

// 008: usage facts. The meter is a meter with its % as text; unknown is "—" with the reason;
// stale says "as of"; money is Claude Code's estimate; Rate-limited says when it resets.
const USAGE = {
  at: "2026-10-20T09:58:00Z", age_seconds: 120, stale: false, source: "statusline" as const, model: "claude-opus-4", effort: "high",
  context_pct: 61, context_tokens: 122_000, context_size: 200_000, lines_added: 412, lines_removed: 96, cost_usd: null,
};

test("status bar: effort, a context meter with its text, lines labelled as Claude Code's count; cost only when shown", () => {
  const { rerender } = render(threadAt(card({ usage: USAGE, usage_missing: null, effort: "high" })));
  openFacts();
  const meter = screen.getAllByRole("meter", { name: "Context" }).at(-1) as HTMLElement;
  expect(meter.getAttribute("aria-valuenow")).toBe("61");
  expect(meter.getAttribute("aria-valuetext")).toContain("61%");
  expect(document.body.textContent).toContain("61%"); // the % as text, never colour alone
  expect(screen.getAllByText("high").length).toBeGreaterThan(0);
  expect(screen.getByText("Added: ⁨412⁩, removed: ⁨96⁩")).toBeTruthy();
  expect(screen.getByText(/^Claude Code's count of this session's edits/)).toBeTruthy();
  expect(screen.queryByText("Claude Code's estimate", { selector: "dt" })).toBeNull(); // cost hidden: no money at all
  // Not shown: no cost fact even if a figure arrived.
  rerender(threadAt(card({ usage: { ...USAGE, cost_usd: 3.12 }, usage_missing: null, cost_shown: false })));
  expect(screen.queryByText("Claude Code's estimate", { selector: "dt" })).toBeNull();
  rerender(threadAt(card({ usage: { ...USAGE, cost_usd: 3.12 }, usage_missing: null, cost_shown: true })));
  expect(screen.getByText("Claude Code's estimate", { selector: "dt" })).toBeTruthy();
  // The catalogue's words in the page direction, only the amount an LTR island (XI).
  const shownCost = screen.getByText("Claude Code's estimate", { selector: "dt" }).parentElement?.querySelector("dd");
  expect(shownCost?.textContent).toBe("≈ $3.12");
  expect(shownCost?.querySelector("bdi[dir='ltr']")?.textContent).toBe("$3.12");
  // Shown but not reported: "—" with why, never hidden and never 0.
  rerender(threadAt(card({ usage: USAGE, usage_missing: null, cost_shown: true })));
  const costFact = screen.getByText("Claude Code's estimate", { selector: "dt" }).parentElement;
  expect(costFact?.querySelector("dd")?.textContent).toBe("—");
  expect(whyOf(costFact)).toBe("Not reported by Claude Code");
  // Stale: said in words beside the dimmed figures.
  rerender(threadAt(card({ usage: { ...USAGE, stale: true }, usage_missing: null })));
  expect(screen.getAllByText(/^as of /).length).toBeGreaterThan(0);
});

test("status bar and tile: no sample shows a dash with the reason, never a number", () => {
  const why = "Rubban can't read context use from this Claude Code version.";
  render(threadAt(card({ usage: null, usage_missing: "too_old" })));
  openFacts();
  expect(screen.queryByRole("meter")).toBeNull();
  expect(screen.getAllByText(why).length).toBeGreaterThan(0);
  cleanup();
  const c = card({ usage: null, usage_missing: "not_reported" });
  render(
    <LiveContext.Provider value={live({ cards: [c] })}>
      <ul>
        <AgentTile project="harbour" name="app" role="" index={0} card={c} shown={displayState(c, null)} messages={undefined} />
      </ul>
    </LiveContext.Provider>,
  );
  // 010 FR-018: a tile with no reading leaves its readings line out ("Context —" was noise there);
  // the status bar still says the dash with its reason.
  expect(document.querySelector(".tile-readings")).toBeNull();
  expect(document.querySelector(".tile .ctx-unknown")).toBeNull();
  cleanup();
  // A sample with a null field: that field only, "not reported by Claude Code".
  render(threadAt(card({ usage: { ...USAGE, lines_added: null }, usage_missing: null })));
  openFacts();
  expect(screen.getAllByRole("meter", { name: "Context" }).length).toBeGreaterThan(0);
  expect(screen.getByText("Not reported by Claude Code")).toBeTruthy();
});

// XI: the context sentence is the catalogue's own, in the page direction; only its numbers are
// LTR islands. One island around the whole sentence would reverse "used of size" in Arabic.
test("context text in Arabic: the sentence in the page direction, numbers as islands, used before size", async () => {
  const ar = JSON.parse(readFileSync(join(process.cwd(), "..", "i18n", "ar", "board.json"), "utf-8")) as object;
  const i = i18next.createInstance();
  await i.init({ lng: "ar", resources: { ar: { board: ar } }, defaultNS: "board", interpolation: INTERPOLATION });
  render(
    <I18nextProvider i18n={i}>
      <LiveContext.Provider value={live()}>
        <ContextMeter usage={USAGE} missing={null} />
      </LiveContext.Provider>
    </I18nextProvider>,
  );
  const text = document.querySelector(".ctx-text");
  expect(text).not.toBeNull();
  const islands = [...(text?.querySelectorAll("bdi[dir='ltr']") ?? [])];
  const whole = text?.textContent ?? "";
  // Not one island holding the whole sentence: the words around the numbers are outside every island.
  expect(islands.some((b) => b.textContent === whole)).toBe(false);
  expect(islands.length).toBe(3);
  const used = new Intl.NumberFormat("ar", { notation: "compact", maximumFractionDigits: 0 }).format(122_000);
  const size = new Intl.NumberFormat("ar", { notation: "compact", maximumFractionDigits: 0 }).format(200_000);
  expect(islands.map((b) => b.textContent)).toEqual([expect.any(String), used, size]);
  expect(whole.indexOf(used)).toBeLessThan(whole.indexOf(size)); // the catalogue's order, kept
  expect(text?.closest("[dir='ltr']")).toBeNull();
  // Assistive tech still hears the whole value.
  expect(screen.getByRole("meter").getAttribute("aria-valuetext")).toContain(used);
});

test("status bar and tile: model and effort from the sample, with its age; launch model only as a labelled fallback", () => {
  const { rerender } = render(threadAt(card({ usage: { ...USAGE, model: "claude-sonnet-4" }, usage_missing: null, model: "opus", effort: "high" })));
  openFacts();
  const modelFact = screen.getByText("Model").parentElement;
  expect(modelFact?.querySelector("dd")?.textContent).toBe("claude-sonnet-4");
  expect(whyOf(modelFact)).toMatch(/^From Claude Code's status line, /);
  rerender(threadAt(card({ usage: { ...USAGE, model: null }, usage_missing: null, model: "opus" })));
  const fallback = screen.getByText("Model").parentElement;
  expect(fallback?.querySelector("dd")?.textContent).toBe("opus");
  expect(whyOf(fallback)).toBe("From the launch settings");
  rerender(threadAt(card({ usage: null, usage_missing: "too_old", model: null })));
  const none = screen.getByText("Model").parentElement;
  expect(none?.querySelector("dd")?.textContent).toBe("—");
  expect(whyOf(none)).toBe("Started without a model choice: Claude Code's default");
  cleanup();
  const c = card({ usage: USAGE, usage_missing: null, effort: "high" });
  render(
    <LiveContext.Provider value={live({ cards: [c] })}>
      <ul>
        <AgentTile project="harbour" name="app" role="" index={0} card={c} shown={displayState(c, null)} messages={undefined} />
      </ul>
    </LiveContext.Provider>,
  );
  const effort = [...document.querySelectorAll(".tile-reading")].find((e) => e.textContent?.includes("high"));
  expect(effort?.getAttribute("title")).toMatch(/^From Claude Code's status line, .+/);
  expect(effort?.getAttribute("title")).not.toBe("From Claude Code's status line");
});

// V: lines and active time never reported are "—", never 0, like cost.
test("usage page: lines and active time never reported read as a dash, never 0", () => {
  const data: UsageReport = {
    range: "30d", from: "2026-10-01", to: "2026-10-20", cost_shown: false, source: "statusline", turns_source: "hooks",
    headline: { cost: null, last7: null, prev7: null, change_pct: null, lines: null, lines_last7: null, lines_prev7: null, lines_change_pct: null, cache_ratio: null },
    days: [{ day: "2026-10-20", cost: null, lines_added: null, lines_removed: null, active_ms: null }],
    models: [{ model: "claude-opus-4", cost: null, active_ms: null, conversations: 1 }],
    projects: [{ project: "harbour", cost: null, lines_added: null, conversations: 1 }],
    members: [{ project: "harbour", member: "app", cost: null, lines_added: null, conversations: 1 }],
    conversations: [],
    without_usage: 0,
  };
  render(
    <LiveContext.Provider value={live()}>
      <Report data={data} />
    </LiveContext.Provider>,
  );
  const cards = [...document.querySelectorAll(".usage-card-value")];
  // Lines changed (total, and added/removed beneath it) and lines in the last 7 days.
  expect(cards[0]?.childNodes[0]?.textContent).toBe("—");
  expect(cards[0]?.querySelector(".usage-card-sub")?.textContent).toBe("—");
  expect(cards[1]?.childNodes[0]?.textContent).toBe("—");
  for (const b of screen.getAllByRole("button", { name: "Show as table" })) fireEvent.click(b);
  const rows = [...document.querySelectorAll(".usage-table tbody tr")];
  expect(rows.length).toBeGreaterThan(0);
  for (const r of rows) {
    const tds = [...r.querySelectorAll("td")];
    // The day table has no count column; a breakdown's last column is its conversation count.
    const figures = r.closest("table")?.querySelector("caption") ? tds : tds.slice(0, -1);
    for (const td of figures) expect(td.textContent).toBe("—");
  }
  expect(knownSum([null, null])).toBeNull();
  expect(knownSum([null, 3, 0])).toBe(3);
});

test("Rate-limited says when it resets, only for a time still ahead", () => {
  const ahead = new Date(Date.now() + 2 * 3600_000).toISOString();
  const { rerender } = render(
    <LiveContext.Provider value={live({ cards: [card({ error: true, reason: "rate_limit", rate_limit_resets_at: ahead })] })}>
      <Thread thread="app" />
    </LiveContext.Provider>,
  );
  expect(screen.getAllByText(/usage limit · resets /).length).toBeGreaterThan(0);
  const past = new Date(Date.now() - 60_000).toISOString();
  rerender(
    <LiveContext.Provider value={live({ cards: [card({ error: true, reason: "rate_limit", rate_limit_resets_at: past })] })}>
      <Thread thread="app" />
    </LiveContext.Provider>,
  );
  expect(screen.queryByText(/resets/)).toBeNull();
  expect(screen.getAllByText("Claude Code reported a usage limit").length).toBeGreaterThan(0);
});

test("plan windows: shown with their meters, a passed reset as a dash, hidden after 6 h with no new message", () => {
  vi.useFakeTimers();
  const start = Date.parse("2026-10-20T10:00:00Z");
  vi.setSystemTime(start);
  const plan = {
    value: {
      five: { pct: 41, resets_at: new Date(start + 3 * 3600_000).toISOString() },
      week: { pct: 12, resets_at: new Date(start + 3600_000).toISOString() },
      at: new Date(start - 3600_000).toISOString(),
      age_seconds: 3600,
    },
    receivedAt: start,
  };
  render(
    <LiveContext.Provider value={live({ plan, serviceNow: () => new Date(Date.now()) })}>
      <PlanWindows />
    </LiveContext.Provider>,
  );
  expect(screen.getByRole("meter", { name: "5-hour" }).getAttribute("aria-valuenow")).toBe("41");
  expect(screen.getByRole("meter", { name: "Week" })).toBeTruthy();
  expect(screen.getAllByText(/^resets /).length).toBe(2);
  // The weekly window's reset passes: that window shows a dash, the 5-hour one stays.
  act(() => vi.advanceTimersByTime(3600_000 + 1000));
  expect(screen.queryByRole("meter", { name: "Week" })).toBeNull();
  expect(screen.getByTitle("This window has reset since Claude Code last reported it")).toBeTruthy();
  // Six hours old: gone, with no new message, at the boundary itself (not at the next 30 s tick).
  act(() => vi.advanceTimersByTime(4 * 3600_000 - 10_000));
  expect(screen.getByRole("group", { name: "Plan usage" })).toBeTruthy();
  act(() => vi.advanceTimersByTime(10_000));
  expect(screen.queryByRole("group", { name: "Plan usage" })).toBeNull();
});

// 006 review fix: the box, toolbar and status bar are keyed by the conversation the thread shows,
// so a Restart, Clear or Resume into another conversation leaves no result of the last one.
test("a new conversation in the thread starts the box and status bar afresh; the typed draft stays", async () => {
  const fetchMock = vi.fn(async (url: string) =>
    url.endsWith("/prompts")
      ? new Response(JSON.stringify({ prompts: [] }))
      : new Response(JSON.stringify({ error: { code: "unknown_error" } }), { status: 500 }),
  );
  vi.stubGlobal("fetch", fetchMock);
  const drafts = new Map<string, { text: string; mentions: string[] }>();
  const busy = card({ compact_block_reason: "working" });
  const at = (conversation: string) => (
    <LiveContext.Provider value={live({ cards: [busy], drafts, threadMeta: { app: { conversation, pruned: false } } })}>
      <Thread thread="app" />
    </LiveContext.Provider>
  );
  try {
    const { rerender } = render(at("c1"));
    const box = screen.getByLabelText(`Message to ${"⁨app⁩"}`) as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "hello" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    const failed = i18next.t("errors.unknown_error");
    await waitFor(() => expect(document.querySelector(".composer-status")?.textContent).toBe(failed));
    // Compact while busy: the unfolded strip says why.
    openFacts();
    fireEvent.click(screen.getByRole("button", { name: i18next.t("statusbar.compact") }));
    const why = i18next.t("statusbar.compact_blocked.working");
    expect(document.querySelector(".statusbar-result")?.textContent).toBe(why);
    fireEvent.change(screen.getByLabelText(`Message to ${"⁨app⁩"}`), { target: { value: "next" } });
    rerender(at("c2"));
    expect(document.querySelector(".composer-status")?.textContent).not.toBe(failed);
    // Afresh: another conversation's facts start with nothing said (their sheet is opened anew).
    expect(document.querySelector("dialog.statusbar-sheet .statusbar-result")?.textContent ?? "").toBe("");
    expect((screen.getByLabelText(`Message to ${"⁨app⁩"}`) as HTMLTextAreaElement).value).toBe("next"); // FR-091
  } finally {
    vi.unstubAllGlobals();
  }
});

// The one Modal (XII): portalled to the body, named by its title, focus in on open, Escape
// closes, Tab stays inside, and focus goes back to what opened it.
import { Modal } from "../../src/components/Modal";
import { useState } from "react";

function ModalHarness() {
  const [open, setOpen] = useState(false);
  return (
    <form data-testid="outer" onSubmit={() => { throw new Error("the opener's form must not hear the dialog's submit"); }}>
      <button type="button" onClick={() => setOpen(true)}>open</button>
      {open && (
        <Modal className="sheet" labelledBy="m-title" onClose={() => setOpen(false)}>
          <h2 id="m-title">title</h2>
          <form onSubmit={(e) => e.preventDefault()}>
            <input aria-label="first" />
            <button type="submit">last</button>
          </form>
        </Modal>
      )}
    </form>
  );
}

test("Modal: portalled to the body, labelled and modal, focus in, Tab trapped, Escape closes, focus returns", async () => {
  render(<ModalHarness />);
  const opener = screen.getByRole("button", { name: "open" });
  opener.focus();
  fireEvent.click(opener);
  const dialog = document.querySelector("dialog") as HTMLDialogElement;
  expect(dialog.parentElement).toBe(document.body); // portalled: never inside the opener's form
  expect(screen.getByTestId("outer").contains(dialog)).toBe(false);
  expect(dialog.getAttribute("aria-modal")).toBe("true");
  expect(dialog.getAttribute("aria-labelledby")).toBe("m-title");
  const first = screen.getByLabelText("first");
  expect(document.activeElement).toBe(first); // focus moved in
  const last = screen.getByRole("button", { name: "last", hidden: true });
  last.focus();
  fireEvent.keyDown(last, { key: "Tab" });
  expect(document.activeElement).toBe(first); // trapped: wraps to the first
  fireEvent.keyDown(first, { key: "Tab", shiftKey: true });
  expect(document.activeElement).toBe(last);
  fireEvent.submit(last.closest("form") as HTMLFormElement); // stays in the dialog's own form
  fireEvent.keyDown(last, { key: "Escape" });
  expect(document.querySelector("dialog")).toBeNull();
  expect(document.activeElement).toBe(opener); // back to what opened it
});

// 010: the phone board (spec US3 to US5). ``phone()`` makes every media query false: a phone.
import { clampBox, storedBox } from "../../src/app/terminalWindow";
import { TERMINAL_KEYS } from "../../src/app/TerminalControls";
import { storedPlace } from "../../src/app/terminalPlace";
import { attachTerminal, closeAllTerminals, PENDING_LIMIT, RETRY_MAX_MS, setEngineLoader, storedFontSize, terminalInput, type EngineEvents, type TerminalEngine } from "../../src/app/terminal/terminalStore";
import { keyboardOpen, useKeyboardAside } from "../../src/app/keyboard";
import { needsYouCount } from "../../src/app/needsCount";
import { hideWhy, WhyNote } from "../../src/components/WhyNote";
import { SessionControl, cardTarget } from "../../src/components/SessionControl";
import { useRef } from "react";

const sheetStub = () => {
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.open = true; };
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) { this.open = false; };
};

test("phone: the session's facts open as a sheet: every reading with its source and age on screen, Close back (Constitution V)", () => {
  phone();
  sheetStub();
  try {
    render(threadAt(card({ usage: USAGE, usage_missing: null })));
    expect(document.querySelector(".statusbar-facts")).toBeNull(); // on demand: no list on the page
    fireEvent.click(screen.getByRole("button", MORE));
    fireEvent.click(screen.getByRole("button", { name: i18next.t("statusbar.label") }));
    const sheet = document.querySelector("dialog.statusbar-sheet") as HTMLDialogElement;
    expect(sheet.getAttribute("aria-labelledby")).toBeTruthy();
    const whys = Array.from(sheet.querySelectorAll(".fact-why")).map((e) => e.textContent ?? "");
    expect(whys.length).toBeGreaterThanOrEqual(4); // model, effort, context, lines, conversation
    expect(whys.some((w) => w.includes("status line") && w.includes("ago"))).toBe(true);
    expect(sheet.querySelectorAll(".statusbar-facts .visually-hidden.fact-why")).toHaveLength(0);
    fireEvent.click(within(sheet).getByRole("button", { name: i18next.t("context.close") }));
    expect(document.querySelector("dialog.statusbar-sheet")).toBeNull();
  } finally {
    vi.unstubAllGlobals();
  }
});

test("phone: the head shows the name, word and age; a press says the source; ⋯ opens a sheet with the rest", () => {
  phone();
  sheetStub();
  try {
    render(threadAt(card({ lane: "idle" })));
    const press = document.querySelector(".head-state .state-press") as HTMLButtonElement;
    expect(press.textContent).toMatch(/Idle/);
    expect(press.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(press);
    expect(press.getAttribute("aria-expanded")).toBe("true");
    // Where the state came from and how old it is, on screen (V).
    expect(document.querySelector(".state-panel")?.textContent).toMatch(/Claude Code \(Stop\).*ago/);
    fireEvent.click(screen.getByRole("button", MORE));
    const more = document.querySelector("dialog.thread-sheet") as HTMLDialogElement;
    fireEvent.click(within(more).getByRole("button", { name: i18next.t("thread.about") }));
    expect((document.querySelector("dialog.bottom-sheet") as HTMLDialogElement).textContent).toContain("as Claude Code reports them");
  } finally {
    vi.unstubAllGlobals();
  }
});

test("phone: the box is one row, its reason above it; a pending permission keeps it off (Constitution IV)", () => {
  phone();
  sheetStub();
  try {
    const asking = card({ lane: "waiting_on_me", composer_available: false, composer_block_reason: "waiting_on_me" });
    render(threadAt(asking));
    const form = document.querySelector("form.composer") as HTMLFormElement;
    expect(form.classList.contains("is-one-row")).toBe(true);
    const box = screen.getByLabelText(`Message to ${"⁨app⁩"}`) as HTMLTextAreaElement;
    expect(box.disabled).toBe(true);
    expect((form.querySelector("button[type=submit]") as HTMLButtonElement).disabled).toBe(true);
    // The reason, on screen above the box; no keyboard hint on a phone.
    expect(form.querySelector(".composer-status")?.textContent).toBe(i18next.t("composer.blocked.waiting_on_me"));
    expect(form.querySelector(".composer-hint")).toBeNull();
    // Attach says why on a press; Send cannot be pressed at all.
    fireEvent.click(within(form).getByRole("button", { name: i18next.t("attach.button") }));
    // Saved prompts open as a sheet, every prompt off there too, with the reason.
    fireEvent.click(within(form).getByRole("button", { name: i18next.t("prompts.title") }));
    const sheet = document.querySelector("dialog.saved-prompts-sheet") as HTMLDialogElement;
    expect(sheet.textContent).toContain(i18next.t("composer.blocked.waiting_on_me"));
    for (const b of Array.from(sheet.querySelectorAll<HTMLButtonElement>(".saved-prompts-use"))) expect(b.disabled).toBe(true);
  } finally {
    vi.unstubAllGlobals();
  }
});

test("phone: an unavailable Terminal says why on a press, not only in a title (FR-011)", () => {
  act(() => hideWhy()); // one note for the whole board: none left from an earlier press
  render(
    <>
      <SessionControl target={cardTarget("harbour", "app", "app", card({ terminal_state: "off" }))} variant="icon" />
      <WhyNote />
    </>,
  );
  const terminal = screen.getByRole("button", { name: /Terminal of/ });
  expect(terminal.getAttribute("aria-disabled")).toBe("true");
  expect(document.querySelector(".why-note")).toBeNull();
  fireEvent.click(terminal);
  expect(document.querySelector(".why-note-text")?.textContent).toBe(i18next.t("terminal.off"));
  expect(document.querySelector(".why-note")?.closest("[role=status]")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: i18next.t("context.close") }));
  expect(document.querySelector(".why-note")).toBeNull();
  act(() => hideWhy());
});

// 016: the store around xterm. A fake engine and a fake socket: what matters here is what goes out
// on which socket, and when it tries again.
class FakeSocket {
  static all: FakeSocket[] = [];
  static OPEN = 1;
  readyState = 0;
  binaryType = "";
  sent: (string | Uint8Array)[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: string | ArrayBuffer }) => void) | null = null;
  onclose: ((e: { code: number }) => void) | null = null;
  constructor(public url: string) {
    FakeSocket.all.push(this);
  }
  send(data: string | Uint8Array) {
    this.sent.push(data);
  }
  close() {
    this.readyState = 3;
  }
  open() {
    this.readyState = 1;
    this.onopen?.();
  }
  frame(data: object) {
    this.onmessage?.({ data: JSON.stringify(data) });
  }
  drop(code: number) {
    this.readyState = 3;
    this.onclose?.({ code });
  }
  typed() {
    return this.sent.filter((d): d is Uint8Array => typeof d !== "string").map((d) => new TextDecoder().decode(d));
  }
}

async function liveTerminal() {
  vi.useFakeTimers();
  FakeSocket.all = [];
  vi.stubGlobal("WebSocket", FakeSocket);
  let events: EngineEvents | null = null;
  const writes: (() => void)[] = [];
  const engine: TerminalEngine = {
    write: (_d, done) => void (done && writes.push(done)),
    reset: () => undefined,
    input: (d) => events?.onData(d),
    setInputEnabled: () => undefined,
    focus: () => undefined,
    focused: () => false,
    size: () => ({ cols: 80, rows: 24 }),
    propose: () => ({ cols: 80, rows: 24 }),
    resize: () => undefined,
    setFontSize: () => undefined,
    setBackground: () => undefined,
    setLabel: () => undefined,
    setSelecting: () => undefined,
    selection: () => "",
    refresh: () => undefined,
    dispose: () => undefined,
  };
  setEngineLoader((_host, _font, e) => {
    events = e;
    return Promise.resolve(engine);
  });
  const place = document.createElement("div");
  document.body.append(place);
  attachTerminal("card:t", "/term/t/ws", place);
  await vi.advanceTimersByTimeAsync(0);
  const socket = () => {
    const last = FakeSocket.all.at(-1);
    if (!last) throw new Error("no socket");
    return last;
  };
  const end = () => {
    closeAllTerminals();
    setEngineLoader(null);
    place.remove();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  };
  return { socket, writes, end, type: (d: string) => terminalInput("card:t", d) };
}

test("016 FR-007: a reconnect never replays what was typed while disconnected, and a key goes once", async () => {
  const t = await liveTerminal();
  try {
    const first = t.socket();
    first.open();
    first.frame({ t: "live" });
    t.type("a");
    expect(first.typed()).toEqual(["a"]);
    first.drop(1006);
    t.type("LOST");
    await vi.advanceTimersByTimeAsync(RETRY_MAX_MS);
    const second = t.socket();
    expect(second).not.toBe(first);
    second.open();
    t.type("EARLY"); // connected, but its screen image is not complete: the person cannot see it
    second.frame({ t: "reset" });
    second.frame({ t: "live" });
    t.type("b");
    expect(second.typed()).toEqual(["b"]);
    expect(first.typed()).toEqual(["a"]);
  } finally {
    t.end();
  }
});

test("016: 4403 and 4404 never retry, others back off to the limit, and a stuck xterm rebuilds on a new socket", async () => {
  const api401 = vi.spyOn(client, "me").mockResolvedValue({} as never);
  const t = await liveTerminal();
  try {
    t.socket().open();
    t.socket().frame({ t: "live" });
    const stuck = t.socket();
    stuck.onmessage?.({ data: new Uint8Array(PENDING_LIMIT + 1).buffer });
    expect(stuck.readyState).toBe(3);
    t.writes.forEach((done) => done()); // xterm catches up
    expect(t.socket()).not.toBe(stuck);
    t.socket().open();
    t.socket().drop(1006);
    await vi.advanceTimersByTimeAsync(249);
    const before = FakeSocket.all.length;
    await vi.advanceTimersByTimeAsync(1);
    expect(FakeSocket.all.length).toBe(before + 1);
    for (const code of [4403, 4404]) {
      closeAllTerminals();
      const place = document.createElement("div");
      document.body.append(place);
      attachTerminal("card:t", "/term/t/ws", place);
      await vi.advanceTimersByTimeAsync(0);
      const count = FakeSocket.all.length;
      t.socket().open();
      t.socket().drop(code);
      await vi.advanceTimersByTimeAsync(RETRY_MAX_MS * 3);
      expect(FakeSocket.all.length).toBe(count);
      place.remove();
    }
  } finally {
    t.end();
    api401.mockRestore();
  }
});

test("016: a sheet over a docked terminal gives it back on closing, and a sign-in that ends drops the terminal", async () => {
  const t = await liveTerminal();
  try {
    const docked = document.querySelector<HTMLElement>(".terminal-host")?.parentElement;
    const sheet = document.createElement("div");
    document.body.append(sheet);
    const close = attachTerminal("card:t", "/term/t/ws", sheet);
    expect(sheet.querySelector(".terminal-host")).not.toBeNull();
    const socket = t.socket();
    close();
    await vi.advanceTimersByTimeAsync(5000);
    expect(docked?.querySelector(".terminal-host")).not.toBeNull();
    expect(t.socket()).toBe(socket); // the same connection, not a new one
    sheet.remove();
    socket.open();
    socket.frame({ t: "live" });
    socket.drop(4401);
    expect(document.querySelector(".terminal-host")).toBeNull(); // nothing of it stays on the page
    const count = FakeSocket.all.length;
    await vi.advanceTimersByTimeAsync(RETRY_MAX_MS * 3);
    expect(FakeSocket.all.length).toBe(count);
  } finally {
    t.end();
  }
});

test("terminal keys: the phone's keys, each with its one sequence, and a text size that storage can refuse", () => {
  // The plan's key map (T020): Esc, Tab, Shift+Tab (014), arrows, Ctrl-C and Enter, in that order.
  expect(TERMINAL_KEYS.map(([k, d]) => [k, d])).toEqual([
    ["esc", "\x1b"], ["tab", "\t"], ["shift_tab", "\x1b[Z"], ["left", "\x1b[D"], ["up", "\x1b[A"], ["down", "\x1b[B"], ["right", "\x1b[C"], ["ctrl_c", "\x03"], ["enter", "\r"],
  ]);
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("denied"); });
  expect(storedFontSize()).toBeNull();
  vi.restoreAllMocks();
});

test("terminal window: a bad stored box is the default; a box larger than the screen is clamped onto it", () => {
  for (const bad of ['{"x":"1","y":0,"w":400,"h":300}', '{"x":NaN}', "not json", "[]"]) {
    localStorage.setItem("rubban.terminal.window", bad);
    expect(storedBox()).toBeNull();
  }
  localStorage.removeItem("rubban.terminal.window");
  expect(clampBox({ x: -50, y: 900, w: 5000, h: 5000 }, 1000, 700)).toEqual({ x: 0, y: 0, w: 1000, h: 700 });
  expect(clampBox({ x: 900, y: 600, w: 400, h: 300 }, 1000, 700)).toEqual({ x: 600, y: 400, w: 400, h: 300 });
});

// 010 FR-019: Docked or Overlay, this device's choice.
test("terminal place: Docked by default, Overlay and Floating remembered, storage that throws is Docked", () => {
  localStorage.removeItem("rubban.terminal.place");
  expect(storedPlace()).toBe("docked");
  localStorage.setItem("rubban.terminal.place", "overlay");
  expect(storedPlace()).toBe("overlay");
  localStorage.setItem("rubban.terminal.place", "floating"); // 014
  expect(storedPlace()).toBe("floating");
  localStorage.setItem("rubban.terminal.place", "cloud"); // unknown: the default
  expect(storedPlace()).toBe("docked");
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("denied"); });
  expect(storedPlace()).toBe("docked");
  vi.restoreAllMocks();
  localStorage.removeItem("rubban.terminal.place");
});

function KeyboardProbe() {
  const box = useRef<HTMLTextAreaElement>(null);
  useKeyboardAside(box, true);
  return <textarea ref={box} aria-label="box" />;
}

test("keyboard open: the header and tabs step aside only while the box has focus and the view shrank", () => {
  expect(keyboardOpen(500, 844)).toBe(true);
  expect(keyboardOpen(800, 844)).toBe(false);
  const vv = Object.assign(new EventTarget(), { height: 844, offsetTop: 0 });
  vi.stubGlobal("visualViewport", vv);
  vi.stubGlobal("innerHeight", 844);
  try {
    render(<KeyboardProbe />);
    const box = screen.getByLabelText("box");
    act(() => box.focus());
    expect(document.documentElement.dataset.keyboard).toBeUndefined(); // focus alone: no keyboard yet
    act(() => {
      vv.height = 480;
      vv.dispatchEvent(new Event("resize"));
    });
    expect(document.documentElement.dataset.keyboard).toBe("open");
    act(() => box.blur());
    expect(document.documentElement.dataset.keyboard).toBeUndefined();
  } finally {
    vi.unstubAllGlobals();
  }
});

test("the header and the Needs you tab count the same set (FR-014)", () => {
  phone();
  try {
    const projects = [
      { project: "harbour", needs_you: 4, needs_you_items: [], sessions: [] },
      { project: "atlas", needs_you: 2, needs_you_items: [], sessions: [] },
    ] as unknown as NonNullable<Live["projects"]>;
    const waiting = card({ lane: "waiting_on_me" });
    expect(needsYouCount(projects, true)).toBe(6);
    // Before the summaries: unknown, never this project's count first and the total later.
    expect(needsYouCount(null, true)).toBeNull();
    expect(needsYouCount(projects, false)).toBeNull(); // offline: nothing counted (V)
    render(
      <LiveContext.Provider value={live({ projects, cards: [waiting] })}>
        <SidebarButton drawer />
      </LiveContext.Provider>,
    );
    expect(document.querySelector(".sidebar-badge")?.textContent).toBe("6");
  } finally {
    vi.unstubAllGlobals();
  }
});

test("phone: Home's queue rows are text only; Terminal and the Claude app are in the opened item", () => {
  render(queueAt(2));
  expect(document.querySelectorAll("li.queue-item .session-control")).toHaveLength(2);
  cleanup();
  phone();
  try {
    render(queueAt(2));
    expect(document.querySelectorAll("li.queue-item")).toHaveLength(2);
    expect(document.querySelectorAll("li.queue-item .session-control")).toHaveLength(0);
  } finally {
    vi.unstubAllGlobals();
  }
});

test("Modal sheet: a Close button, the title names it, a press on the backdrop closes it", () => {
  sheetStub();
  const onClose = vi.fn();
  render(
    <Modal variant="sheet" title="Sheet title" onClose={onClose}>
      <button type="button">inside</button>
    </Modal>,
  );
  const dialog = document.querySelector("dialog.bottom-sheet") as HTMLDialogElement;
  expect(document.getElementById(dialog.getAttribute("aria-labelledby") ?? "")?.textContent).toBe("Sheet title");
  expect(document.activeElement?.textContent).toBe("inside"); // its body's first control, not Close
  fireEvent.click(within(dialog).getByRole("button", { name: i18next.t("context.close") }));
  expect(onClose).toHaveBeenCalledTimes(1);
  fireEvent.click(dialog); // the backdrop is the dialog element itself
  expect(onClose).toHaveBeenCalledTimes(2);
});

test("touch at a split width: the box is compact, the head one line with its switch (010 FR-017, 016 FR-027)", () => {
  // A coarse pointer (an unfolded foldable, a tablet), 768 px and up: split, but touch.
  vi.stubGlobal("matchMedia", (q: string) => ({
    matches: q.includes("pointer: coarse") || q === "(min-width: 48rem)",
    media: q, addEventListener: () => undefined, removeEventListener: () => undefined,
  }));
  sheetStub();
  try {
    render(threadAt(card({ usage: USAGE, usage_missing: null })));
    expect(document.querySelector("form.composer.is-one-row")).toBeTruthy();
    expect(screen.getByRole("group", { name: i18next.t("session.view") })).toBeTruthy();
  } finally {
    vi.unstubAllGlobals();
  }
});

// 010 review (Codex P2): a reason for a control inside an open sheet shows in that sheet's top layer.
test("a press inside an open sheet shows the reason in that sheet, its Close in reach", () => {
  sheetStub();
  act(() => hideWhy());
  render(
    <>
      <Modal variant="sheet" title="Live session" onClose={() => undefined}>
        <SessionControl target={cardTarget("harbour", "app", "app", card({ terminal_state: "off" }))} variant="icon" />
      </Modal>
      <WhyNote />
    </>,
  );
  const dialog = document.querySelector("dialog.bottom-sheet") as HTMLDialogElement;
  fireEvent.click(within(dialog).getByRole("button", { name: /Terminal of/ }));
  const note = document.querySelector(".why-note") as HTMLElement;
  expect(note.textContent).toContain(i18next.t("terminal.off"));
  expect(dialog.contains(note)).toBe(true); // in the top layer with it, never behind it
  // In the Modal's own slot, not mixed into the children React renders into the <dialog>.
  expect(note.parentElement?.parentElement).toBe(dialog.querySelector(":scope > .why-note-slot"));
  expect(note.closest("[role=status]")).toBeTruthy();
  const close = within(note).getByRole("button", { name: i18next.t("context.close") });
  close.focus();
  expect(document.activeElement).toBe(close);
  // It goes with the dialog.
  act(() => {
    dialog.dispatchEvent(new Event("close"));
  });
  expect(document.querySelector(".why-note")).toBeNull();
});

// 010 review (Codex P2): preference writes go one at a time, the newest last.
import { prefWriter } from "../../src/app/prefs";

test("palette writes: Slate then Tide quickly saves Tide, whichever answer comes first", async () => {
  const answers: (() => void)[] = [];
  const sent: unknown[] = [];
  const settled = vi.fn();
  const w = prefWriter(
    (change) => {
      sent.push(change);
      return new Promise<void>((resolve) => answers.push(resolve));
    },
    settled,
  );
  w.write({ palette: "slate" });
  w.write({ palette: "tide" });
  expect(sent).toEqual([{ palette: "slate" }]); // never two in flight
  w.write({ theme: "dark" }); // merged into the next request
  answers[0]?.();
  await Promise.resolve();
  await Promise.resolve();
  expect(sent).toEqual([{ palette: "slate" }, { palette: "tide", theme: "dark" }]);
  expect(settled).not.toHaveBeenCalled();
  answers[1]?.();
  await Promise.resolve();
  await Promise.resolve();
  expect(settled).toHaveBeenCalledWith(new Set());
  expect(sent).toHaveLength(2);
});

test("palette writes: a later theme save never clears an earlier palette failure", async () => {
  const answers: { ok: () => void; fail: () => void }[] = [];
  const settled = vi.fn();
  const w = prefWriter(
    () => new Promise<void>((resolve, reject) => answers.push({ ok: resolve, fail: () => reject(new Error("x")) })),
    settled,
  );
  const tick = async () => {
    for (let i = 0; i < 4; i++) await Promise.resolve();
  };
  w.write({ palette: "slate" });
  w.write({ theme: "dark" }); // waits while the palette saves
  answers[0]?.fail();
  await tick();
  answers[1]?.ok();
  await tick();
  expect(settled).toHaveBeenLastCalledWith(new Set(["palette"])); // the palette was never saved
  w.write({ palette: "slate" }); // pressed again, and this time saved
  answers[2]?.ok();
  await tick();
  expect(settled).toHaveBeenLastCalledWith(new Set());
});

// 010 FR-018 (T062): the deck tile is one link, says its age once, leaves the readings line out
// when there is no reading; needs-you then working come first; three or more idle agents with
// nothing to show fold into one roster row. FR-021 (T061): a reported mode beyond default or plan
// is a badge with its source and age on the tile, the thread head and the queue row.
import { deckLayout, ROSTER_MIN } from "../../src/app/deckOrder";

const tileOf = (c: CardData | null, over: { messages?: RoomMessage[]; name?: string } = {}) => {
  const name = over.name ?? c?.name ?? "app";
  return (
    <LiveContext.Provider value={live({ cards: c ? [c] : [], workspace: { workspace: "harbour", members: [{ name, role: "", path: "" }] } })}>
      <ul>
        <AgentTile project="harbour" name={name} role="builds the app" index={0} card={c} shown={displayState(c, null)} messages={over.messages} />
      </ul>
    </LiveContext.Provider>
  );
};
const replyMsg = (text: string): RoomMessage => ({ ...msg("r1"), author: "agent", mine: false, text });
const plain = (s: string | null | undefined) => (s ?? "").replace(/[\u2066-\u2069]/g, ""); // isolates off
const INTERACTIVE = "a[href], button, input, select, textarea, [tabindex], [role=button]";

test("010 tile: one link to the thread with nothing interactive inside; Terminal and app beside it", () => {
  const c = card({ age_seconds: 120 });
  const { container } = render(tileOf(c, { messages: [replyMsg("Done: tests pass.\nDetails follow.")] }));
  const li = container.querySelector("li.tile");
  const links = li?.querySelectorAll("a[href]") ?? [];
  const inner = [...links].filter((a) => a.classList.contains("tile-link"));
  expect(inner).toHaveLength(1);
  const link = inner[0] as HTMLAnchorElement;
  expect(link.getAttribute("href")).toBe("/harbour/agents/app");
  expect(link.querySelectorAll(INTERACTIVE)).toHaveLength(0); // no nested control
  const tools = li?.querySelector(".tile-tools");
  expect(tools && link.contains(tools)).toBe(false);
  expect(tools?.querySelectorAll("button, a[href]").length).toBe(2); // Terminal, the Claude app
  // Its accessible name is the agent and its state line; the reply's first line is the main text.
  expect(screen.getByRole("link", { name: /^app Idle/ })).toBe(link);
  expect(link.querySelector(".tile-last")?.textContent).toBe("Done: tests pass.");
  expect(container.textContent).not.toContain("Open thread");
});

test("010 tile: one state line with the age once and the source in small type", () => {
  const c = card({ age_seconds: 120, source: "hook:Stop" });
  const { container } = render(tileOf(c));
  const age = "2 minutes ago";
  const all = container.querySelector("li.tile")?.textContent ?? "";
  expect(all.split(age).length - 1).toBe(1);
  const line = container.querySelector(".tile-state");
  expect(line?.querySelector(".state[data-state=idle] .state-word")?.textContent).toBe("Idle");
  expect(line?.querySelector(".tile-age")?.textContent).toBe(age);
  expect(plain(line?.querySelector(".tile-src")?.textContent)).toBe("Claude Code (Stop)");
});

test("010 tile: the readings line only with a reading, labelled", () => {
  const { container, unmount } = render(tileOf(card({ usage: null, usage_missing: "not_reported", model: null, effort: null })));
  expect(container.querySelector(".tile-readings")).toBeNull();
  expect(container.textContent).not.toContain("Context");
  unmount();
  const r = render(tileOf(card({ usage: { ...USAGE, context_pct: 32 }, usage_missing: null, model: "opus", effort: "medium" })));
  const line = r.container.querySelector(".tile-readings");
  expect(line).not.toBeNull();
  const text = line?.textContent ?? "";
  expect(text).toContain("opus");
  expect(text).toMatch(/Effort.*medium/);
  expect(text).toMatch(/Context.*32%/);
});

const deckWith = (cards: CardData[], threads: Record<string, RoomMessage[]> = {}) => {
  const members = cards.map((c) => ({ name: c.name, role: "", path: "" }));
  return (
    <LiveContext.Provider value={live({ cards, threads, workspace: { workspace: "harbour", members } })}>
      <Deck layout="phone" owner={false} />
    </LiveContext.Provider>
  );
};
const fresh = (name: string, i: number) => card({ id: `k${i}`, name, lane: "idle", reason: "no_turn_yet", source: "hook:SessionStart" });

test("010 deck: needs you, then working, then the rest, in workspace order inside each", () => {
  phone();
  const cards = [
    card({ id: "k1", name: "a", lane: "idle" }),
    card({ id: "k2", name: "b", lane: "working", source: "hook:PreToolUse" }),
    card({ id: "k3", name: "c", lane: "waiting_on_me", source: "hook:PermissionRequest" }),
    card({ id: "k4", name: "d", lane: "ready_to_review" }),
    card({ id: "k5", name: "e", lane: "offline", source: "tmux" }),
  ];
  const { container } = render(deckWith(cards, { a: [replyMsg("hi")] }));
  const names = [...container.querySelectorAll(".deck-grid .tile-name")].map((h) => h.textContent);
  expect(names).toEqual(["c", "d", "b", "a", "e"]);
  vi.unstubAllGlobals();
});

test("010 deck: three or more idle agents with nothing to show fold into one roster row of links", () => {
  phone();
  const four = ["w", "x", "y", "z"].map(fresh);
  const { container, unmount } = render(deckWith(four));
  expect(container.querySelector(".deck-grid")).toBeNull();
  const roster = container.querySelector(".deck-roster");
  expect(plain(roster?.querySelector(".roster-h")?.textContent)).toContain("4 idle · waiting for their first instruction");
  const links = [...(roster?.querySelectorAll("a.roster-name") ?? [])];
  expect(links.map((a) => a.textContent)).toEqual(["w", "x", "y", "z"].map((n) => expect.stringContaining(n)));
  expect(links.map((a) => a.getAttribute("href"))).toEqual(["w", "x", "y", "z"].map((n) => `/harbour/agents/${n}`));
  // Their source and age, said once for all (they agree), never dropped (V).
  expect(plain(roster?.querySelector(".roster-h .roster-src")?.textContent)).toBe("Claude Code (SessionStart)");
  expect(roster?.querySelector(".roster-h .roster-age")?.textContent).toBe("5 seconds ago");
  expect(roster?.querySelectorAll(".roster-name .roster-src, .roster-name .roster-age")).toHaveLength(0); // once, not per name
  unmount();
  // Below the minimum, or with a reply in the thread, they stay ordinary tiles.
  expect(ROSTER_MIN).toBe(3);
  const two = render(deckWith([fresh("w", 1), fresh("x", 2), card({ id: "k9", name: "v", lane: "working" })]));
  expect(two.container.querySelector(".deck-roster")).toBeNull();
  expect(two.container.querySelectorAll(".deck-grid li.tile")).toHaveLength(3);
  two.unmount();
  const replied = deckLayout(["w", "x", "y"].map((n, i) => ({ name: n, card: fresh(n, i), shown: displayState(fresh(n, i), null), messages: n === "y" ? [replyMsg("hi")] : [] })));
  expect(replied.roster).toHaveLength(0);
  vi.unstubAllGlobals();
});

const MODE_AT = new Date(Date.now() - 180_000).toISOString();
const mode = (value: string | null) => ({ value, source: value === null ? null : "hook", at: value === null ? null : MODE_AT, age_seconds: value === null ? null : 180 });

test("010 deck: an idle agent with a badge-worthy permission mode never folds into the roster", () => {
  phone();
  const cards = ["w", "x", "y"].map(fresh);
  for (const v of ["auto", "acceptEdits", "dontAsk", "bypassPermissions"]) {
    const withMode = [...cards, { ...fresh("m", 9), permission_mode: mode(v) }];
    const laid = deckLayout(withMode.map((c) => ({ name: c.name, card: c, shown: displayState(c, null), messages: [] })));
    expect(laid.roster.map((e) => e.name)).toEqual(["w", "x", "y"]);
    expect(laid.tiles.map((e) => e.name)).toEqual(["m"]);
  }
  // default and plan are not badges: those agents still fold.
  const plain4 = [...cards, { ...fresh("m", 9), permission_mode: mode("default") }, { ...fresh("p", 8), permission_mode: mode("plan") }];
  expect(deckLayout(plain4.map((c) => ({ name: c.name, card: c, shown: displayState(c, null), messages: [] }))).tiles).toHaveLength(0);
  // Rendered: the badge is on m's full tile.
  const { container } = render(deckWith([...cards, { ...fresh("m", 9), permission_mode: mode("auto") }]));
  const tile = [...container.querySelectorAll(".deck-grid li.tile")].find((li) => li.querySelector(".tile-name")?.textContent === "m");
  expect(tile?.textContent).toContain("Auto");
  const rostered = [...container.querySelectorAll(".deck-roster a.roster-name")].map((a) => a.getAttribute("href"));
  expect(rostered).toEqual(["w", "x", "y"].map((n) => `/harbour/agents/${n}`));
  expect(tile?.querySelector(".tile-link")?.textContent).toContain("Auto mode");
  vi.unstubAllGlobals();
});

test("010 permission mode: a badge for auto (and any non-default mode) with source and age; none for default, plan or unknown", () => {
  const { container, rerender } = render(tileOf(card({ permission_mode: mode("auto") })));
  const flag = () => container.querySelector(".tile-link .mode-flag");
  expect(flag()?.querySelector(".mode-flag-word")?.textContent).toBe("Auto mode");
  expect(flag()?.querySelector(".mode-flag-src")?.textContent).toMatch(/^⁨Claude Code⁩, ⁨3 minutes ago⁩$/);
  // The hook event that reported it, when the service kept it (schema v17): named like any state.
  rerender(tileOf(card({ permission_mode: { ...mode("auto"), source: "hook:Stop" } })));
  expect(plain(flag()?.querySelector(".mode-flag-src")?.textContent)).toBe("Claude Code (Stop), 3 minutes ago");
  rerender(tileOf(card({ permission_mode: mode("acceptEdits") })));
  expect(flag()?.querySelector(".mode-flag-word")?.textContent).toBe("Accepting edits");
  rerender(tileOf(card({ permission_mode: mode("someNewMode") })));
  expect(flag()?.textContent).toContain("A mode other than the default");
  expect(flag()?.textContent).not.toContain("someNewMode"); // never the raw code
  for (const v of ["default", "plan", null]) {
    rerender(tileOf(card({ permission_mode: mode(v) })));
    expect(flag(), String(v)).toBeNull();
  }
  rerender(tileOf(card({ permission_mode: undefined })));
  expect(flag()).toBeNull();
});

test("010 permission mode: on the thread head and the queue row too", () => {
  const { container, unmount } = render(threadAt(card({ permission_mode: mode("dontAsk") })));
  expect(container.querySelector(".thread-head .mode-flag-word")?.textContent).toBe("Not asking for permission");
  unmount();
  const items = needsItems(1).map((i) => ({ ...i, permission_mode: mode("auto") }));
  const projects = [{ project: "harbour", needs_you: 1, needs_you_items: items, sessions: [] }] as unknown as NonNullable<Live["projects"]>;
  const q = render(
    <LiveContext.Provider value={live({ projects })}>
      <Queue entries={queueOf(projects)} shown={projects} />
    </LiveContext.Provider>,
  );
  expect(q.container.querySelector("a.queue-link .mode-flag-word")?.textContent).toBe("Auto mode");
});

// 011 review: a conversation's main pane for an agent not in it. The Lead (thread "room") is
// named as the Lead, never by the protocol word, and is not offered Add (the service adds only
// members); a configured member is offered Add.
test("not in this conversation: the Lead under its own name and without Add, a member with Add", () => {
  const ticket = {
    id: "t1", project: "harbour", number: 3, ref: "HA-3", title: "", title_source: "first_message", title_settled: false,
    state: "open", started_agent: "app", roster: [], created_at: "2026-10-22T10:00:00Z", last_activity_at: "2026-10-22T10:00:00Z",
    lead_may_add: null, lead_may_add_effective: false, lead_may_add_source: "server", threads: [],
  } as unknown as TicketDetail;
  const shown = (thread: string) =>
    render(
      <LiveContext.Provider value={live()}>
        <NotInTicket ticket={ticket} thread={thread} />
      </LiveContext.Provider>,
    );
  const lead = shown("room");
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Lead");
  expect(screen.getByText(i18next.t("roster.lead_not_in", { ref: "HA-3" }))).toBeTruthy();
  expect(screen.queryByText(i18next.t("thread.unknown"))).toBeNull();
  expect(screen.queryByRole("button", { name: /Add/ })).toBeNull();
  lead.unmount();
  shown("app");
  expect(screen.getByRole("button", { name: i18next.t("roster.add_label", { name: "app" }) })).toBeTruthy();
});

// 013 FR-001, FR-011: Close asks how it ended and stays off until an outcome is chosen; "Close as
// suggested" opens it filled in from the Lead's suggestion, labelled so, and says so to the service.
test("close: off until an outcome is chosen; a suggestion fills it in and is sent as suggested", async () => {
  const ticket = {
    id: "t1", project: "harbour", number: 3, ref: "HA-3", title: "", title_source: "first_message", title_settled: false,
    state: "open", started_agent: "app", roster: [], created_at: "2026-10-22T10:00:00Z", last_activity_at: "2026-10-22T10:00:00Z",
    lead_may_add: null, lead_may_add_effective: false, lead_may_add_source: "server", threads: [],
    suggestion: { outcome: "dropped", note: "Not needed after all", replaced_by: null, at: "2026-10-22T11:00:00Z" },
  } as unknown as TicketDetail;
  sheetStub();
  const fetchMock = answer(202, { ticket, result: { stopped: [] } });
  const sent = () => JSON.parse(String((posts(fetchMock).at(-1) as [string, RequestInit])[1].body)) as Record<string, unknown>;
  const confirm = () => screen.getByRole("button", { name: i18next.t("ticket_menu.close_confirm") }) as HTMLButtonElement;

  const plain = render(<TicketDialog kind="close" ticket={ticket} onClose={vi.fn()} />);
  expect(confirm().disabled).toBe(true); // nothing chosen in advance, even with a suggestion waiting
  expect(screen.queryByText(i18next.t("outcome.suggested_label"))).toBeNull();
  fireEvent.click(screen.getByRole("radio", { name: new RegExp(`^${i18next.t("outcome.choice.done")}`) }));
  expect(confirm().disabled).toBe(false);
  fireEvent.click(confirm());
  await waitFor(() => expect(posts(fetchMock)).toHaveLength(1));
  expect(posts(fetchMock)[0]?.[0]).toBe("/api/v1/tickets/t1/close");
  expect(sent()).toEqual({ outcome: "done", note: null });
  plain.unmount();

  const onClose = vi.fn();
  render(<TicketDialog kind="close_suggested" ticket={ticket} onClose={onClose} />);
  expect(screen.getByText(i18next.t("outcome.suggested_label"))).toBeTruthy();
  expect((screen.getByRole("radio", { name: new RegExp(`^${i18next.t("outcome.choice.dropped")}`) }) as HTMLInputElement).checked).toBe(true);
  expect((screen.getByRole("textbox", { name: i18next.t("outcome.note_label") }) as HTMLTextAreaElement).value).toBe("Not needed after all");
  fireEvent.click(confirm());
  await waitFor(() => expect(onClose).toHaveBeenCalled());
  expect(sent()).toEqual({ outcome: "dropped", note: "Not needed after all", suggested: true });
});

// 011 FR-018a: folded Needs you is kept with the requests waiting then; a new one opens it again
// (after render, never during it), and it cannot be folded before the requests are known.
test("Needs you folds once its requests are known and opens again for a new one", async () => {
  localStorage.removeItem("rubban.needs.collapsed");
  const pinned = (waiting: string[] | null) => (
    <NeedsPinned count={1} waiting={waiting}>
      <li>row</li>
    </NeedsPinned>
  );
  const { rerender } = render(pinned(null));
  const toggle = () => screen.getByRole("button", { expanded: true }) as HTMLButtonElement;
  expect(toggle().disabled).toBe(true); // not known yet: folding now would hide the first request
  fireEvent.click(toggle());
  expect(localStorage.getItem("rubban.needs.collapsed")).toBeNull();
  rerender(pinned(["k1:t1"]));
  fireEvent.click(toggle());
  expect(screen.getByRole("button", { expanded: false })).toBeTruthy();
  expect(localStorage.getItem("rubban.needs.collapsed")).toBe(JSON.stringify(["k1:t1"]));
  rerender(pinned(["k1:t1"])); // the same request: stays folded
  expect(screen.getByRole("button", { expanded: false })).toBeTruthy();
  rerender(pinned(["k1:t1", "k2:t2"])); // another session asks
  await waitFor(() => expect(screen.getByRole("button", { expanded: true })).toBeTruthy());
  expect(localStorage.getItem("rubban.needs.collapsed")).toBeNull();
  // The chevron is drawn (mirrored when folded), never a literal arrow.
  expect(screen.getByRole("button").querySelector(".needs-chevron svg")).toBeTruthy();
});

// Constitution IV: tmux answers a program's queries, so an answer from xterm would reach the session
// as if a person had typed it.
test("the terminal answers none of a program's queries, though xterm would", async () => {
  vi.useRealTimers();
  const { Terminal } = await import("@xterm/xterm");
  const { swallowReplies } = await import("../../src/app/terminal/engine");
  const QUERIES = [
    "\x1b[c", "\x1b[>c", "\x1bZ", "\x1b[5n", "\x1b[6n", "\x1b[?6n", "\x1b[2$p", "\x1b[?2$p", "\x1b[>q", "\x1b[18t",
    "\x1bP$qm\x1b\\", "\x1b]4;1;?\x07", "\x1b]10;?\x07", "\x1b]11;?\x07", "\x1b]12;?\x07",
  ].join("");
  const answers = async (swallow: boolean) => {
    const term = new Terminal({ allowProposedApi: true });
    if (swallow) swallowReplies(term);
    let heard = "";
    term.onData((d) => (heard += d));
    await new Promise<void>((done) => term.write(QUERIES, done));
    term.dispose();
    return heard;
  };
  expect(await answers(false)).not.toBe("");
  expect(await answers(true)).toBe("");
});

test("a thread append keeps what the viewer holds from the oldest kept message on", () => {
  const m = (id: string) => ({ id }) as RoomMessage;
  expect(appendThread([m("a"), m("b"), m("c")], { from: "b", messages: [m("d")] }).map((x) => x.id)).toEqual(["b", "c", "d"]);
  expect(appendThread([m("a")], { from: "a", messages: [] }).map((x) => x.id)).toEqual(["a"]);
});

test("live messages that arrive together are applied together, in order, before the next frame", () => {
  vi.useFakeTimers();
  try {
    const applied: number[][] = [];
    let current: number[] = [];
    const batch = batchByFrame((m: number) => current.push(m));
    const frame = () => {
      vi.advanceTimersByTime(100);
      if (current.length) applied.push(current);
      current = [];
    };
    batch.push(1);
    batch.push(2);
    batch.push(3);
    expect(current).toEqual([]); // nothing applied as each one arrives
    frame();
    batch.push(4);
    batch.flush(); // a dropped connection applies what came first
    frame();
    batch.push(5);
    batch.stop(); // closed: nothing left over runs later
    frame();
    expect(applied).toEqual([[1, 2, 3], [4]]);
  } finally {
    vi.useRealTimers();
  }
});

test("a refresh waiting on a long gap runs on the short one once the view goes live", () => {
  vi.useFakeTimers();
  try {
    const refresh = vi.fn();
    function View({ revision, gap }: { revision: number; gap: number }) {
      return (
        <LiveContext.Provider value={{ revision } as Live}>
          <Probe gap={gap} />
        </LiveContext.Provider>
      );
    }
    function Probe({ gap }: { gap: number }) {
      useLiveRefresh(refresh, gap);
      return null;
    }
    const { rerender } = render(<View revision={0} gap={30_000} />);
    rerender(<View revision={1} gap={30_000} />); // a change arms the 30 s wait
    rerender(<View revision={1} gap={2_000} />); // the record went live
    act(() => void vi.advanceTimersByTime(2_000));
    expect(refresh).toHaveBeenCalledTimes(1);
  } finally {
    vi.useRealTimers();
  }
});

test("live messages held for the frame are applied before an action's answer is handled", async () => {
  const order: string[] = [];
  const batch = batchByFrame((m: string) => order.push(m));
  liveOrder.flush = batch.flush;
  const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async () => {
    batch.push("reply"); // arrived on the socket while the request was out
    return new Response(JSON.stringify({}), { status: 200 });
  });
  try {
    await api.retry("card-1");
    order.push("answer");
    expect(order).toEqual(["reply", "answer"]);
  } finally {
    fetchMock.mockRestore();
    batch.stop();
    liveOrder.flush = () => undefined;
  }
});

test("a live feed that goes quiet is replaced, so a dead connection never leaves the board stale", () => {
  vi.useFakeTimers();
  class FakeSocket {
    static CONNECTING = 0;
    static OPEN = 1;
    static made: FakeSocket[] = [];
    readyState = 0;
    onopen: (() => void) | null = null;
    onmessage: ((e: { data: string }) => void) | null = null;
    onclose: ((e: { code: number }) => void) | null = null;
    constructor() {
      FakeSocket.made.push(this);
    }
    up() {
      this.readyState = 1;
      this.onopen?.();
    }
    say() {
      this.onmessage?.({ data: JSON.stringify({ type: "unchanged" }) });
    }
    send() {}
    close() {
      this.readyState = 3;
    }
  }
  vi.stubGlobal("WebSocket", FakeSocket);
  const socket = (i: number): FakeSocket => {
    const found = FakeSocket.made[i];
    if (!found) throw new Error(`no socket ${i}`);
    return found;
  };
  const states: boolean[] = [];
  const live = connectLive(() => undefined, (up) => states.push(up));
  try {
    socket(0).up();
    for (let i = 0; i < 6; i++) {
      vi.advanceTimersByTime(10_000);
      socket(0).say(); // the service's regular messages keep it
    }
    expect(FakeSocket.made).toHaveLength(1);
    vi.advanceTimersByTime(LIVE_SILENCE_MS + 5_000); // silence: the connection died unseen
    expect(FakeSocket.made).toHaveLength(2);
    expect(states).toEqual([true, false]); // said offline, and a fresh feed is on its way
    socket(1).up();
    vi.advanceTimersByTime(16_000);
    window.dispatchEvent(new Event("rubban:service-reached")); // a terminal got through: checked now
    expect(FakeSocket.made).toHaveLength(3);
  } finally {
    live.stop();
    vi.unstubAllGlobals();
    vi.useRealTimers();
  }
});
