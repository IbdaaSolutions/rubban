/// <reference types="node" />
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import i18next from "i18next";
import { initReactI18next } from "react-i18next";
import { useEffect } from "react";
import { displayState } from "../../src/components/displayState";
import { afterEach, beforeAll, expect, test, vi } from "vitest";

import { api, ApiError, type CardData, type FileNote, type MemoryFile, type ProjectDetail, type PullRequest, type WorkbenchFile } from "../../src/api";
import { FileNotes } from "../../src/app/FileNotes";
import { FilesPane } from "../../src/app/FilesPane";
import { FileViewer, inAppWindow } from "../../src/app/FileViewer";
import { LockToggle } from "../../src/app/LockToggle";
import { ConsoleHost } from "../../src/app/ConsoleHost";
import { closeAllTerminals, setEngineLoader } from "../../src/app/terminal/terminalStore";
import { closeConsole, dropConsole, openConsole, setConsoleSwitch, useConsoleOpen } from "../../src/app/consoleStore";
import { refusalText } from "../../src/app/ConversationActions";
import { closeFile, useOpenFile } from "../../src/app/fileView";
import { LiveContext, type Live } from "../../src/app/live";
import { ToolSwitches } from "../../src/app/ProjectSettings";
import { SessionHead } from "../../src/app/SessionHead";
import { Divider } from "../../src/components/Divider";
import { MemoryPane, PartnerPane, PrsPane } from "../../src/app/WorkbenchPanes";
import {
  ageSeconds, clampPct, clockText, nudge, pinAt, pinKind, pinsShown, PRS_POLL_MS, safeLink, toolOn, toolsFor, unsentCount,
} from "../../src/app/workbench";
import { countOptions, sizeText } from "../../src/components/numbers";
import { messageTime } from "../../src/components/time";
import { INTERPOLATION } from "../../src/i18n";

// 007 US1 (T305): the Files tool, notes pinned on a version, Send through the composer's guards,
// and marks. Strings are compared through i18next itself, so these hold whatever the catalogue says.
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
  closeFile(false);
  vi.restoreAllMocks();
});

const t = (key: string, options?: Record<string, unknown>) => i18next.t(key, options);

const card = (over: Partial<CardData> = {}): CardData => ({
  id: "k1", name: "studio", kind: "member_session", lane: "idle", reason: null, error: false, origin: null,
  source: "hook:Stop", observed_at: null, age_seconds: 5, remote_control: null,
  terminal_available: false, terminal_state: "off", composer_available: true, composer_block_reason: null,
  interrupt_block_reason: "not_working", remote_control_state: "off", remote_control_name: null,
  remote_control_source: null, remote_control_observed_at: null, remote_control_requested: null, remote_control_requested_at: null,
  remote_control_on_block_reason: null, remote_control_off_block_reason: null, turn_from: null,
  message_policy: "accept", tool: null, permission: null, can_answer: false,
  session_lock: null, retry_block_reason: null, compact_block_reason: null, restart_block_reason: null, attach_block_reason: null,
  tools: ["files", "notes"], ...over,
});

const live = (over: Partial<Live> = {}): Live => ({
  cards: [card()],
  workspace: { workspace: "harbour", members: [{ name: "studio", role: "", path: "" }] },
  threads: {},
  online: true,
  elapsed: () => 0,
  summaryAge: () => 0,
  drafts: new Map(),
  setDraft: () => undefined,
  threadMeta: { studio: { conversation: "c1", pruned: false } },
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

// --- placing pins ------------------------------------------------------------------------------

test("a tap becomes percentages of the media, kept inside it", () => {
  const box = { left: 100, top: 50, width: 200, height: 100 };
  expect(pinAt(box, 136, 78)).toEqual({ x_pct: 18, y_pct: 28 });
  expect(pinAt(box, 0, 500)).toEqual({ x_pct: 0, y_pct: 100 });
  expect(pinAt({ left: 0, top: 0, width: 0, height: 0 }, 5, 5)).toEqual({ x_pct: 50, y_pct: 50 });
  expect(clampPct(-3)).toBe(0);
});

test("arrow keys move a pin, Shift further, never off the media; other keys do nothing", () => {
  const at = { x_pct: 50, y_pct: 50 };
  expect(nudge(at, "ArrowRight")).toEqual({ x_pct: 52, y_pct: 50 });
  expect(nudge(at, "ArrowUp", true)).toEqual({ x_pct: 50, y_pct: 40 });
  expect(nudge({ x_pct: 1, y_pct: 99 }, "ArrowLeft")).toEqual({ x_pct: 0, y_pct: 99 });
  expect(nudge({ x_pct: 1, y_pct: 99 }, "ArrowDown")).toEqual({ x_pct: 1, y_pct: 100 });
  expect(nudge(at, "Enter")).toBeNull();
});

const note = (over: Partial<FileNote> = {}): FileNote => ({
  id: "n1", version_id: "v2", rel: "out/promo.mp4", kind: "video", x_pct: 18, y_pct: 28, t_ms: 12000, page: null,
  text: "Logo too small here", state: "unsent", author: "Owner", author_removed: false, mine: true,
  created_at: "2026-10-21T09:00:00Z", sent_at: null, ...over,
});

test("video pins show near their time only; PDF notes are list entries, never pins", () => {
  const notes = [note(), note({ id: "n2", t_ms: 30000 })];
  expect(pinsShown(notes, "video", 12500).map((n) => n.id)).toEqual(["n1"]);
  expect(pinsShown(notes, "image", 0)).toHaveLength(2);
  expect(pinsShown(notes, "pdf", 0)).toEqual([]);
  expect(unsentCount([note(), note({ id: "n2", state: "sent" })])).toBe(1);
  expect(clockText(12000, "en")).toBe("0:12");
  expect(clockText(3_725_000, "en")).toBe("1:02:05");
  expect(pinKind("audio")).toBeNull();
  expect(pinKind(null)).toBeNull();
  expect(pinKind("pdf")).toBe("pdf");
});

// --- the toolbar --------------------------------------------------------------------------------

/** A session's head: its menu holds what the tool strip did (016). */
function head(c: CardData | null, thread: string, owner = false) {
  return (
    <SessionHead
      thread={thread}
      name={thread}
      variant="full"
      owner={owner}
      card={c}
      shown={displayState(c, null)}
      agent={null}
      terminalOn={false}
      terminalInMain={false}
      onShowTerminal={() => undefined}
      onShowConversation={() => undefined}
      onCloseTerminal={null}
      onNotice={() => undefined}
      onClearFailed={() => undefined}
    />
  );
}
const openMenu = () => fireEvent.click(screen.getByRole("button", { name: t("thread.more") }));

test("Files is in the session's menu only while its tool is on, after History and before Lock", () => {
  const at = (c: CardData) => <LiveContext.Provider value={live({ cards: [c] })}>{head(c, "studio")}</LiveContext.Provider>;
  const { rerender } = render(at(card({ tools: [] })));
  openMenu();
  expect(screen.queryByRole("button", { name: t("toolbar.files") })).toBeNull();
  expect(toolOn(card({ tools: undefined }).tools, "files")).toBe(false);
  rerender(at(card()));
  const names = [...document.querySelectorAll(".menu-panel button, .menu-panel a")].map((el) => el.textContent ?? "");
  const files = names.indexOf(t("toolbar.files"));
  expect(files).toBeGreaterThan(names.indexOf(t("history.open")));
  expect(files).toBeLessThan(names.findIndex((n) => n === t("lock.lock")));
});

// --- the Files pane -----------------------------------------------------------------------------

const FILES: WorkbenchFile[] = [
  {
    rel: "out/promo-v2.4.mp4", name: "promo-v2.4.mp4", kind: "video", size: 24 * 1024 * 1024, present: true,
    versions: [
      { id: "v2", n: 2, of: 2, v: "2000-25165824", mtime: "2026-10-21T09:12:00Z", size: 24 * 1024 * 1024, current: true, present: true,
        seen_at: "2026-10-21T09:29:00Z", mark: { mark: "approved", user: "Owner", user_removed: false, mine: true, at: "2026-10-21T09:30:00Z" } },
      { id: "v1", n: 1, of: 2, v: "1000-20000000", mtime: "2026-10-21T08:00:00Z", size: 20000000, current: false, present: false,
        seen_at: "2026-10-21T08:10:00Z", mark: null },
    ],
  },
];

const seen: { file: ReturnType<typeof useOpenFile> } = { file: null };
function OpenProbe() {
  const file = useOpenFile();
  useEffect(() => {
    seen.file = file;
  }, [file]);
  return null;
}

test("the Files pane lists versions newest first; only the one on disk now opens, by its version", async () => {
  vi.spyOn(api, "workbenchFiles").mockResolvedValue({ files: FILES, more: false });
  render(
    <LiveContext.Provider value={live()}>
      <FilesPane tool={{ tool: "files", project: "harbour", thread: "studio" }} variant="pane" />
      <OpenProbe />
    </LiveContext.Provider>,
  );
  expect(screen.getByRole("heading", { name: t("workbench.files.title", { name: "studio" }) })).toBeTruthy();
  const rows = await screen.findAllByRole("listitem");
  const [newest, older, ...rest] = rows.filter((r) => r.parentElement?.classList.contains("files-versions"));
  expect(newest && older && rest.length === 0).toBe(true);
  if (!newest || !older) return;
  // The current version: a button, with its mark in words (never colour alone).
  const current = within(newest).getByRole("button");
  expect(current.textContent).toContain(t("workbench.mark.approved"));
  // The older one: listed as missing, and not something to open.
  expect(within(older).queryByRole("button")).toBeNull();
  expect(older.textContent).toContain(t("workbench.files.missing"));
  fireEvent.click(current);
  expect(seen.file?.version?.v).toBe("2000-25165824");
  expect(seen.file?.notes).toEqual({ project: "harbour", thread: "studio" });
  expect(seen.file?.file.kind).toBe("video");
});

test("without a conversation the pane says so and asks nothing", () => {
  const spy = vi.spyOn(api, "workbenchFiles");
  render(
    <LiveContext.Provider value={live({ threadMeta: {} })}>
      <FilesPane tool={{ tool: "files", project: "harbour", thread: "studio" }} variant="sheet" />
    </LiveContext.Provider>,
  );
  expect(screen.getByText(t("workbench.files.no_conversation", { name: "studio" }))).toBeTruthy();
  expect(spy).not.toHaveBeenCalled();
});

test("another conversation's files are never shown: loading until this one's arrive; Checked is the service's time or nothing", async () => {
  const files = vi.spyOn(api, "workbenchFiles").mockResolvedValueOnce({ files: FILES, more: false, at: "2026-10-21T09:40:00Z" });
  const at = (conversation: string) => (
    <LiveContext.Provider value={live({ threadMeta: { studio: { conversation, pruned: false } } })}>
      <FilesPane tool={{ tool: "files", project: "harbour", thread: "studio" }} variant="pane" />
    </LiveContext.Provider>
  );
  const { rerender } = render(at("c1"));
  await screen.findByRole("list", { name: "out/promo-v2.4.mp4" });
  expect(document.querySelector(".files-checked > span")?.textContent).toBe(t("workbench.files.checked", { time: messageTime("2026-10-21T09:40:00Z", "en") }));
  // The next conversation's answer has not arrived: c1's rows are gone, not shown as c2's.
  let answer: (v: { files: WorkbenchFile[]; more: boolean; at?: string }) => void = () => undefined;
  files.mockReturnValueOnce(new Promise((r) => (answer = r)));
  rerender(at("c2"));
  expect(screen.queryByRole("list", { name: "out/promo-v2.4.mp4" })).toBeNull();
  expect(screen.getByText(t("board.loading"))).toBeTruthy();
  expect(files).toHaveBeenLastCalledWith("c2");
  // An answer without the service's time says no time (never this device's clock).
  await act(async () => answer({ files: [], more: false }));
  expect(screen.getByText(t("workbench.files.empty", { name: "studio" }))).toBeTruthy();
  expect(document.querySelector(".files-checked > span")).toBeNull();
});

test("a stopped member keeps the project's tools (read from its settings), but not Partner, which needs the terminal", async () => {
  const project = vi.spyOn(api, "project").mockResolvedValue({
    tools: { files: true, notes: true, prs: true, memory: true, partner: true },
  } as unknown as ProjectDetail);
  render(<LiveContext.Provider value={live({ cards: [] })}>{head(null, "docs", true)}</LiveContext.Provider>);
  openMenu();
  await screen.findByRole("button", { name: t("toolbar.files") });
  expect(project).toHaveBeenCalledWith("harbour");
  expect(screen.getByRole("button", { name: t("toolbar.prs") })).toBeTruthy();
  expect(screen.getByRole("button", { name: t("toolbar.memory") })).toBeTruthy();
  expect(screen.queryByRole("button", { name: t("toolbar.partner") })).toBeNull();
});

// --- notes, Send and marks ----------------------------------------------------------------------

const VERSION = { id: "v2", v: "2000-1", n: 2, of: 2, mark: null };
const notesAt = (c: CardData, kind: "image" | "pdf" = "image") => (
  <LiveContext.Provider value={live({ cards: [c] })}>
    <FileNotes
      conversation="c1"
      rel="out/promo.png"
      name="promo.png"
      kind={kind}
      src="/api/v1/files?x"
      text=""
      truncated={false}
      version={VERSION}
      target={{ project: "harbour", thread: "studio" }}
      onMediaError={() => undefined}
    />
  </LiveContext.Provider>
);
const sendLabel = (n: number) => t("workbench.notes.send", countOptions(n, "en", { name: "studio" }));

test("a note is placed from the keyboard: Add puts the pin at the centre, arrows move it, Save sends its place", async () => {
  vi.spyOn(api, "notes").mockResolvedValue({ notes: [] });
  const add = vi.spyOn(api, "addNote").mockResolvedValue({ note: note({ kind: "image", t_ms: null }) });
  render(notesAt(card()));
  await screen.findByText(t("workbench.notes.empty"));
  fireEvent.click(screen.getByRole("button", { name: t("workbench.notes.add") }));
  const pin = await screen.findByRole("button", { name: t("workbench.notes.pin_place", { x: "50%", y: "50%" }) });
  await waitFor(() => expect(document.activeElement).toBe(pin));
  fireEvent.keyDown(pin, { key: "ArrowRight" });
  fireEvent.keyDown(pin, { key: "ArrowUp", shiftKey: true });
  expect(screen.getByRole("button", { name: t("workbench.notes.pin_place", { x: "52%", y: "40%" }) })).toBeTruthy();
  fireEvent.change(screen.getByLabelText(t("workbench.notes.text_label")), { target: { value: "Logo too small here" } });
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: t("workbench.notes.save") }));
  });
  expect(add).toHaveBeenCalledWith("c1", {
    version_id: "v2", kind: "image", x_pct: 52, y_pct: 40, t_ms: null, page: null, text: "Logo too small here",
  });
});

test("each saved note says where it is in words: the place on an image, the line of a text, the page, the time", async () => {
  vi.spyOn(api, "notes").mockResolvedValue({
    notes: [
      note({ kind: "image", t_ms: null }),
      note({ id: "n2", kind: "text", t_ms: null, y_pct: 40 }),
      note({ id: "n3", kind: "pdf", t_ms: null, page: 3 }),
      note({ id: "n4", kind: "video", t_ms: 12000 }),
    ],
  });
  render(notesAt(card()));
  const items = (await screen.findAllByRole("listitem")).filter((li) => li.classList.contains("note-item"));
  expect(items).toHaveLength(4);
  const [image, text, pdf, video] = items.map((li) => li.textContent ?? "");
  expect(image).toContain(t("workbench.notes.place", { x: "18%", y: "28%" }));
  expect(text).toContain(t("workbench.notes.place_line", { y: "40%" }));
  expect(pdf).toContain(t("workbench.notes.page", { page: "3" }));
  expect(video).toContain(t("workbench.notes.at_time", { time: "0:12" }));
  expect(video).toContain(t("workbench.notes.place", { x: "18%", y: "28%" }));
});

test("Send counts the unsent notes and is off, with the composer's reason, while the session is busy", async () => {
  vi.spyOn(api, "notes").mockResolvedValue({ notes: [note(), note({ id: "n2", state: "sent" })] });
  const { rerender } = render(notesAt(card({ lane: "working", composer_available: false, composer_block_reason: "working" })));
  const send = await screen.findByRole("button", { name: sendLabel(1) });
  expect((send as HTMLButtonElement).disabled).toBe(true);
  expect(screen.getByText(t("composer.blocked.working"))).toBeTruthy();
  // Every note keeps its words as typed; sent ones say so in words.
  expect(screen.getAllByText("Logo too small here")).toHaveLength(2);
  expect(screen.getByText(t("workbench.notes.state.sent"))).toBeTruthy();
  // Only your own unsent note can be changed.
  expect(screen.getAllByRole("button", { name: t("workbench.notes.edit") })).toHaveLength(1);
  rerender(notesAt(card()));
  expect((screen.getByRole("button", { name: sendLabel(1) }) as HTMLButtonElement).disabled).toBe(false);
});

test("Send reports what the service said: delivered, or a refusal from the catalogue", async () => {
  vi.spyOn(api, "notes").mockResolvedValue({ notes: [note()] });
  const sendNotes = vi
    .spyOn(api, "sendNotes")
    .mockResolvedValueOnce({ outcome: "delivered", sent: 1 })
    .mockRejectedValueOnce(new ApiError(409, "waiting_on_me"));
  render(notesAt(card()));
  const send = await screen.findByRole("button", { name: sendLabel(1) });
  await act(async () => {
    fireEvent.click(send);
  });
  expect(sendNotes).toHaveBeenCalledWith("c1", "v2");
  expect(await screen.findByText(t("workbench.notes.sent", countOptions(1, "en", { name: "studio" })))).toBeTruthy();
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: sendLabel(1) }));
  });
  expect((await screen.findByRole("alert")).textContent).toBe(t("composer.result.waiting_on_me"));
});

test("a version changed since shows nothing but saying so", async () => {
  vi.spyOn(api, "notes").mockResolvedValue({ notes: [] });
  vi.spyOn(api, "addNote").mockRejectedValue(new ApiError(409, "stale_version"));
  render(notesAt(card()));
  await screen.findByText(t("workbench.notes.empty"));
  fireEvent.click(screen.getByRole("button", { name: t("workbench.notes.add") }));
  fireEvent.change(screen.getByLabelText(t("workbench.notes.text_label")), { target: { value: "x" } });
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: t("workbench.notes.save") }));
  });
  expect((await screen.findByRole("alert")).textContent).toBe(t("workbench.files.stale"));
  expect(screen.queryByRole("img")).toBeNull();
});

test("Approved and Needs changes are toggles: pressing the pressed one clears it", async () => {
  vi.spyOn(api, "notes").mockResolvedValue({ notes: [] });
  const markVersion = vi
    .spyOn(api, "markVersion")
    .mockResolvedValueOnce({ mark: { mark: "approved", user: "Owner", user_removed: false, mine: true, at: "2026-10-21T09:30:00Z" } })
    .mockResolvedValueOnce({ mark: null });
  render(notesAt(card()));
  const approved = await screen.findByRole("button", { name: t("workbench.mark.approved") });
  expect(approved.getAttribute("aria-pressed")).toBe("false");
  await act(async () => {
    fireEvent.click(approved);
  });
  expect(markVersion).toHaveBeenLastCalledWith("c1", "v2", "approved");
  expect(approved.getAttribute("aria-pressed")).toBe("true");
  await act(async () => {
    fireEvent.click(approved);
  });
  expect(markVersion).toHaveBeenLastCalledWith("c1", "v2", null);
  expect(approved.getAttribute("aria-pressed")).toBe("false");
});

test("a PDF note is a page note: the page number takes focus, and no pin is placed", async () => {
  vi.spyOn(api, "notes").mockResolvedValue({ notes: [] });
  render(notesAt(card(), "pdf"));
  await screen.findByText(t("workbench.notes.empty"));
  fireEvent.click(screen.getByRole("button", { name: t("workbench.notes.add_page") }));
  const page = screen.getByLabelText(t("workbench.notes.page_label"));
  await waitFor(() => expect(document.activeElement).toBe(page));
  expect(document.querySelector(".pin-draft")).toBeNull();
});

// --- project settings → Tools (T312) ------------------------------------------------------------

const detail = (tools: Partial<Record<string, boolean>>): ProjectDetail => ({
  workspace: "harbour", members: [], history: { max_age_days: 30, max_messages: 500 }, board: { start_conversations: true },
  tools: { files: false, notes: false, prs: false, memory: false, partner: false, ...tools },
} as unknown as ProjectDetail);

test("Notes is off, with why, while Files is off; turning Files off turns Notes off with it", async () => {
  vi.spyOn(api, "settingsHistory").mockResolvedValue({
    changes: [{ key: "tools.files", value: true, user: "Owner", user_removed: false, at: "2026-10-21T09:00:00Z" }],
  });
  const save = vi.spyOn(api, "projectSettings").mockResolvedValue({
    history: { max_age_days: 30, max_messages: 500 }, board: { start_conversations: true }, remote_control: false,
    tools: { files: false, notes: false, prs: false, memory: false, partner: false },
  });
  const onSaved = vi.fn();
  const { rerender } = render(<ToolSwitches project="harbour" detail={detail({})} onSaved={onSaved} />);
  const notes = screen.getByRole("switch", { name: t("settings_project.tool.notes") }) as HTMLInputElement;
  expect(notes.disabled).toBe(true);
  expect(screen.getByText(t("settings_project.notes_needs_files"))).toBeTruthy();
  // The recent change, in its own words.
  expect(await screen.findByText(t("settings_project.change_key.tools_files"))).toBeTruthy();
  rerender(<ToolSwitches project="harbour" detail={detail({ files: true, notes: true })} onSaved={onSaved} />);
  expect((screen.getByRole("switch", { name: t("settings_project.tool.notes") }) as HTMLInputElement).disabled).toBe(false);
  await act(async () => {
    fireEvent.click(screen.getByRole("switch", { name: t("settings_project.tool.files") }));
  });
  expect(save).toHaveBeenCalledWith("harbour", { tools: { files: false, notes: false } });
  expect(onSaved).toHaveBeenCalled();
});

// --- 007 US2 to US4: PRs & CI, Memory, Partner (T308, T312) ----------------------------------

test("the menu keeps 005's order; PRs, Memory and Partner are a member's; Partner is the owner's, with the terminal", () => {
  const all = card({ tools: ["files", "prs", "memory", "partner"], terminal_available: true });
  expect(toolsFor(all.tools, all, "studio", true)).toEqual(["files", "prs", "memory", "partner"]);
  expect(toolsFor(all.tools, all, "studio", false)).toEqual(["files", "prs", "memory"]);
  expect(toolsFor(all.tools, { ...all, terminal_available: false }, "studio", true)).toEqual(["files", "prs", "memory"]);
  expect(toolsFor(all.tools, all, "room", true)).toEqual(["files"]);
  expect(toolsFor([], card({ tools: [] }), "studio", true)).toEqual([]);
  render(<LiveContext.Provider value={live({ cards: [all] })}>{head(all, "studio", true)}</LiveContext.Provider>);
  openMenu();
  const names = [...document.querySelectorAll(".menu-panel button, .menu-panel a")].map((el) => el.textContent ?? "");
  const order = ["history.open", "toolbar.files", "toolbar.prs", "toolbar.memory", "toolbar.partner"].map((k) => names.indexOf(t(k)));
  expect(order.every((i) => i >= 0)).toBe(true);
  expect([...order].sort((a, b) => a - b)).toEqual(order);
  expect(order[order.length - 1]).toBeLessThan(names.findIndex((n) => n === t("lock.lock")));
});

test("only https links open; an age is said only when known", () => {
  expect(safeLink("https://github.com/o/r/pull/1")).toBe("https://github.com/o/r/pull/1");
  expect(safeLink("javascript:alert(1)")).toBeNull();
  expect(safeLink("http://github.com/o/r")).toBeNull();
  expect(safeLink(null)).toBeNull();
  expect(ageSeconds(null, new Date())).toBeNull();
  expect(ageSeconds("not a time", new Date())).toBeNull();
  expect(ageSeconds("2026-10-21T09:00:00Z", new Date("2026-10-21T09:01:00Z"))).toBe(60);
});

const PR = (over: Partial<PullRequest> = {}): PullRequest => ({
  number: 42, title: "Add promo cut", url: "https://github.com/example/site/pull/42", branch: "promo-cut",
  updated_at: "2026-10-21T09:00:00Z", review: "changes_requested", checks: { state: "failing", failing: ["lint", "e2e"] }, ...over,
});
const prsAt = () => (
  <LiveContext.Provider value={live()}>
    <PrsPane tool={{ tool: "prs", project: "harbour", thread: "studio" }} variant="pane" />
  </LiveContext.Provider>
);

test("PRs & CI: checks and review in words, failing names listed, https rows open in a new tab", async () => {
  vi.spyOn(api, "memberPrs").mockResolvedValue({
    prs: [PR(), PR({ number: 7, url: "javascript:alert(1)", review: null, checks: { state: "passing", failing: [] } })],
    repo: "https://github.com/example/site", at: "2026-10-21T09:05:00Z",
  });
  render(prsAt());
  expect(screen.getByRole("heading", { name: t("workbench.prs.title", { name: "studio" }) })).toBeTruthy();
  const rows = await screen.findAllByText("Add promo cut");
  expect(rows).toHaveLength(2);
  const link = rows[0]?.closest("a");
  expect(link?.getAttribute("href")).toBe("https://github.com/example/site/pull/42");
  expect(link?.getAttribute("target")).toBe("_blank");
  expect(link?.getAttribute("rel")).toContain("noopener");
  expect(link?.textContent).toContain(t("workbench.prs.checks.failing"));
  expect(link?.textContent).toContain(t("workbench.prs.review.changes_requested"));
  expect(screen.getByText("lint")).toBeTruthy();
  expect(screen.getByText("e2e")).toBeTruthy();
  // Not https: shown, never linked.
  expect(rows[1]?.closest("a")).toBeNull();
  expect(rows[1]?.closest(".pr-row")?.textContent).toContain(t("workbench.prs.checks.passing"));
  expect(screen.getByText(t("workbench.prs.footnote"))).toBeTruthy();
});

test("PRs & CI: gh's outcome says how to fix it on the host", async () => {
  const spy = vi.spyOn(api, "memberPrs").mockResolvedValue({ error: "gh_missing", at: "2026-10-21T09:05:00Z" });
  render(prsAt());
  expect((await screen.findByRole("alert")).textContent).toBe(t("workbench.prs.errors.gh_missing", { name: "studio" }));
  spy.mockResolvedValue({ error: "gh_signed_out", at: "2026-10-21T09:06:00Z" });
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: t("workbench.files.refresh") }));
  });
  await waitFor(() => expect(screen.getByRole("alert").querySelector("code bdi")?.textContent).toBe("gh auth login"));
});

test("PRs & CI reads again once a minute only while open", async () => {
  vi.useFakeTimers();
  try {
    const spy = vi.spyOn(api, "memberPrs").mockResolvedValue({ prs: [], repo: null, at: "2026-10-21T09:05:00Z" });
    const { unmount } = render(prsAt());
    expect(spy).toHaveBeenCalledTimes(1);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(PRS_POLL_MS - 1000);
    });
    expect(spy).toHaveBeenCalledTimes(1);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(spy).toHaveBeenCalledTimes(2);
    unmount();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(PRS_POLL_MS * 3);
    });
    expect(spy).toHaveBeenCalledTimes(2);
  } finally {
    vi.useRealTimers();
  }
});

const MEMORY: MemoryFile[] = [
  { id: "instructions-CLAUDE.md", label: "CLAUDE.md", kind: "instructions", size: 2048, mtime: "2026-10-20T09:00:00Z", stale: false },
  { id: "memory-notes.md", label: "memory/notes.md", kind: "memory", size: 300 * 1024, mtime: "2026-08-01T09:00:00Z", stale: true },
];

test("Memory lists label, kind and stale in words, and shows a file read-only as it is", async () => {
  vi.spyOn(api, "memberMemory").mockResolvedValue({ files: MEMORY, memory_ambiguous: true });
  const read = vi.spyOn(api, "memberMemoryFile").mockResolvedValue({ text: "مرحبا\n# Notes", truncated: true, size: 300 * 1024 });
  render(
    <LiveContext.Provider value={live()}>
      <MemoryPane tool={{ tool: "memory", project: "harbour", thread: "studio" }} variant="pane" />
    </LiveContext.Provider>,
  );
  const row = (await screen.findByText("memory/notes.md")).closest("button");
  expect(row?.textContent).toContain(t("workbench.memory.stale")); // its own words, not a session's "Stale"
  expect(row?.textContent).not.toContain(t("display.stale"));
  expect(row?.textContent).toContain(t("workbench.memory.kind.memory"));
  expect(screen.getByText(t("workbench.memory.ambiguous"))).toBeTruthy();
  expect(screen.getByText(t("workbench.memory.shared"))).toBeTruthy();
  if (!row) return;
  await act(async () => {
    fireEvent.click(row);
  });
  expect(read).toHaveBeenCalledWith("harbour", "studio", "memory-notes.md");
  const pre = document.querySelector("pre.memory-text");
  expect(pre?.getAttribute("dir")).toBe("auto");
  expect(pre?.textContent).toBe("مرحبا\n# Notes");
  expect(screen.getByText(t("workbench.memory.truncated", { shown: sizeText(256 * 1024, "en"), size: sizeText(300 * 1024, "en") }), { exact: false })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: t("workbench.memory.back") }));
  expect(await screen.findByText("CLAUDE.md")).toBeTruthy();
});

test(
  "Memory lists a file it will not show with why, and nothing to open; a credentials refusal on open says so",
  async () => {
    vi.spyOn(api, "memberMemory").mockResolvedValue({
      files: [
        ...MEMORY,
        { id: "memory-linked.md", label: "linked.md", kind: "memory", size: 10, mtime: "2026-10-20T09:00:00Z", stale: false, refused: "linked" },
        { id: "memory-keys.md", label: "keys.md", kind: "memory", size: 10, mtime: "2026-10-20T09:00:00Z", stale: false, refused: "credentials" },
      ],
      memory_ambiguous: false,
    });
    const read = vi.spyOn(api, "memberMemoryFile").mockRejectedValue(new ApiError(409, "looks_like_credentials"));
    render(
      <LiveContext.Provider value={live()}>
        <MemoryPane tool={{ tool: "memory", project: "harbour", thread: "studio" }} variant="pane" />
      </LiveContext.Provider>,
    );
    for (const [label, why] of [
      ["linked.md", "linked"],
      ["keys.md", "credentials"],
    ] as const) {
      const name = await screen.findByText(label);
      expect(name.closest("button")).toBeNull(); // no open action
      expect(name.closest(".files-row")?.textContent).toContain(t(`workbench.memory.refused.${why}`));
    }
    const row = screen.getByText("CLAUDE.md").closest("button");
    if (!row) throw new Error("CLAUDE.md should open");
    await act(async () => {
      fireEvent.click(row);
    });
    expect(read).toHaveBeenCalledTimes(1);
    expect((await screen.findByRole("alert")).textContent).toBe(t("workbench.memory.errors.looks_like_credentials"));
  },
);

test("Partner opens the owner's shell only when asked, then its terminal by the card returned", async () => {
  const open = vi.spyOn(api, "openPartner").mockResolvedValueOnce({ card: "p9", reused: false }).mockRejectedValueOnce(new ApiError(409, "no_shell"));
  const { unmount } = render(
    <LiveContext.Provider value={live()}>
      <PartnerPane tool={{ tool: "partner", project: "harbour", thread: "studio" }} variant="pane" />
    </LiveContext.Provider>,
  );
  expect(screen.getByRole("heading", { name: t("workbench.partner.title") })).toBeTruthy();
  expect(open).not.toHaveBeenCalled();
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: t("workbench.partner.open") }));
  });
  expect(open).toHaveBeenCalledWith("harbour", "studio");
  const frame = await screen.findByRole("group", { name: t("workbench.partner.frame_title", { name: "studio" }) });
  expect(frame.getAttribute("data-terminal")).toBe("card:p9");
  expect(frame.querySelector(".terminal-host")?.getAttribute("dir")).toBe("ltr");
  unmount();
  render(
    <LiveContext.Provider value={live()}>
      <PartnerPane tool={{ tool: "partner", project: "harbour", thread: "studio" }} variant="sheet" />
    </LiveContext.Provider>,
  );
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: t("workbench.partner.open") }));
  });
  expect((await screen.findByRole("alert")).textContent).toBe(
    i18next.t("workbench.partner.errors.no_shell", { name: "studio", defaultValue: i18next.t("errors.no_shell", { defaultValue: t("errors.unknown_error") }) }),
  );
});

// --- review fixes (006) ------------------------------------------------------------------------

const reply = (id: string) => ({
  id, author: "agent" as const, user: null, user_removed: false, mine: false, mentions: [], text: id,
  truncated: false, missed: false, origin: null, created_at: "2026-10-21T09:00:00Z", attachments: [],
});

test("the Files pane reads again when a new reply arrives, also once the thread's window is full (same count)", async () => {
  const spy = vi.spyOn(api, "workbenchFiles").mockResolvedValue({ files: FILES, more: false });
  const at = (ids: string[]) => (
    <LiveContext.Provider value={live({ threads: { studio: ids.map(reply) } })}>
      <FilesPane tool={{ tool: "files", project: "harbour", thread: "studio" }} variant="pane" />
    </LiveContext.Provider>
  );
  const { rerender } = render(at(["m1", "m2"]));
  await waitFor(() => expect(spy).toHaveBeenCalledTimes(1));
  // The window slid on: the oldest left as the newest came, so the count is the same.
  rerender(at(["m2", "m3"]));
  await waitFor(() => expect(spy).toHaveBeenCalledTimes(2));
  rerender(at(["m2", "m3"])); // nothing new: not read again
  await act(async () => undefined);
  expect(spy).toHaveBeenCalledTimes(2);
});

const PDF = { path: "out/brief.pdf", rel: "out/brief.pdf", size: 2048, kind: "pdf" as const };

test("Open on this computer names the version shown; a file changed since says so, as the viewer does", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("x", { status: 200 }));
  const opened = vi.spyOn(api, "fileOpen").mockRejectedValueOnce(new ApiError(409, "stale_version"));
  render(
    <FileViewer
      open={{ conversation: "c1", file: PDF, version: { id: "v2", v: "2000-2048", n: 2, of: 2, mark: null } }}
      local
    />,
  );
  fireEvent.click(await screen.findByRole("button", { name: t("file.open_local") }));
  expect(opened).toHaveBeenCalledWith("c1", "out/brief.pdf", "2000-2048");
  expect((await screen.findByRole("alert")).textContent).toBe(t("workbench.files.stale"));
});

test("Open on this computer without a version sends none", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("x", { status: 200 }));
  const opened = vi.spyOn(api, "fileOpen").mockResolvedValueOnce({ outcome: "opened" });
  render(<FileViewer open={{ conversation: "c1", file: PDF }} local />);
  fireEvent.click(await screen.findByRole("button", { name: t("file.open_local") }));
  expect(opened).toHaveBeenCalledWith("c1", "out/brief.pdf", null);
  expect(await screen.findByText(t("file.opened_local"))).toBeTruthy();
});

const VIDEO = { path: "out/promo.mp4", rel: "out/promo.mp4", size: 4096, kind: "video" as const };

test("a video expands over the whole window inside the app, and Escape or Close puts it back", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("x", { status: 200 }));
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) {
    this.open = true;
  };
  render(<FileViewer open={{ conversation: "c1", file: VIDEO }} local={false} />);
  fireEvent.click(await screen.findByRole("button", { name: t("file.expand") }));
  const overlay = await screen.findByRole("dialog", { name: "promo.mp4" });
  expect(overlay.querySelector("video.file-expanded-media")?.getAttribute("src")).toContain("promo.mp4");
  fireEvent.keyDown(overlay, { key: "Escape" });
  expect(screen.queryByRole("dialog", { name: "promo.mp4" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: t("file.expand") }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "promo.mp4" })).getByRole("button", { name: t("context.close") }));
  expect(screen.queryByRole("dialog", { name: "promo.mp4" })).toBeNull();
});

test("inside a desktop app's window there is no new tab to open (the browser holds no sign-in)", () => {
  const safari = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15";
  const chrome = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36";
  const firefox = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:140.0) Gecko/20100101 Firefox/140.0";
  const appWindow = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko)";
  expect([safari, chrome, firefox].map((ua) => inAppWindow(ua, {}))).toEqual([false, false, false]);
  expect(inAppWindow(appWindow, {})).toBe(true);
  expect(inAppWindow(safari, { pywebview: {} })).toBe(true); // pywebview on Linux says Safari
});

test("a PR's number is data: only the number is an LTR island, the catalogue's words around it are not", async () => {
  vi.spyOn(api, "memberPrs").mockResolvedValue({ prs: [PR()], repo: null, at: "2026-10-21T09:05:00Z" });
  render(prsAt());
  await screen.findAllByText("Add promo cut");
  const number = document.querySelector(".pr-number");
  const island = number?.querySelector("bdi[dir='ltr']");
  expect(island?.textContent).toBe("42");
  // The catalogue's sentence, whole; its isolate marks are replaced by the island itself.
  expect(number?.textContent).toBe(t("workbench.prs.number", { number: "42" }).replace(/[\u2068\u2069]/g, ""));
  expect(number?.querySelectorAll("bdi")).toHaveLength(1); // no island around the translated text itself
});

test("a member folder gone is one shared sentence for PRs & CI and Partner", async () => {
  vi.spyOn(api, "memberPrs").mockResolvedValue({ error: "missing_path", at: "2026-10-21T09:05:00Z" });
  render(prsAt());
  expect((await screen.findByRole("alert")).textContent).toBe(t("workbench.errors.missing_path", { name: "studio" }));
});

test("a Memory file too large to show says so in words", async () => {
  vi.spyOn(api, "memberMemory").mockResolvedValue({ files: MEMORY, memory_ambiguous: false });
  vi.spyOn(api, "memberMemoryFile").mockRejectedValue(new ApiError(413, "too_large"));
  render(
    <LiveContext.Provider value={live()}>
      <MemoryPane tool={{ tool: "memory", project: "harbour", thread: "studio" }} variant="pane" />
    </LiveContext.Provider>,
  );
  const row = (await screen.findByText("CLAUDE.md")).closest("button");
  if (row) fireEvent.click(row);
  expect((await screen.findByRole("alert")).textContent).toBe(t("workbench.memory.errors.too_large"));
});

test("Memory lists a file too large to show with why, and nothing to open", async () => {
  vi.spyOn(api, "memberMemory").mockResolvedValue({
    files: [{ id: "memory-big.md", label: "memory/big.md", kind: "memory", size: 9 * 1024 * 1024, mtime: "2026-10-20T09:00:00Z", stale: false, refused: "too_large" }],
    memory_ambiguous: false,
  });
  render(
    <LiveContext.Provider value={live()}>
      <MemoryPane tool={{ tool: "memory", project: "harbour", thread: "studio" }} variant="pane" />
    </LiveContext.Provider>,
  );
  const row = (await screen.findByText("memory/big.md")).closest(".files-row");
  expect(row?.textContent).toContain(t("workbench.memory.refused.too_large"));
  expect(row?.closest("button")).toBeNull();
});

test("Lock refused while the session is being started says what Restart says (launch_busy)", async () => {
  vi.spyOn(api, "lock").mockRejectedValue(new ApiError(409, "launch_busy"));
  const said = vi.fn();
  render(<LockToggle card={card()} name="studio" onNotice={said} />);
  fireEvent.click(screen.getByRole("button", { name: t("lock.lock") }));
  await waitFor(() => expect(said).toHaveBeenCalled());
  // Restart says a refusal it has no words of its own for through refusalText: the same sentence.
  expect(said).toHaveBeenCalledWith(refusalText(t, new ApiError(409, "launch_busy")));
  expect(said).toHaveBeenCalledWith(t("errors.launch_busy"));
});

// 009: the rub console's sheet. It opens this sign-in's console for the project being viewed,
// shows the service's own state (never a guess), and is offered to the owner only.

function ConsoleProbe() {
  return <span data-testid="console-open">{String(useConsoleOpen())}</span>;
}

// The project comes from the address (App's ``wanted``), never the feed's last viewed one.
const consoleAt = (project: string | null = live().project) =>
  render(
    <LiveContext.Provider value={live()}>
      <ConsoleHost project={project} />
      <ConsoleProbe />
    </LiveContext.Provider>,
  );

// No xterm in jsdom: the console's terminal is a place on the page here, never started.
beforeEach(() => setEngineLoader(() => new Promise(() => undefined)));

afterEach(() => {
  setEngineLoader(null);
  closeAllTerminals();
  act(() => dropConsole()); // synchronous: no history step left to land in the next test
  setConsoleSwitch(null);
});

test("it opens with the project it is given, none included, not the feed's (FR-005; App gives none on Home: e2e)", async () => {
  const opened = vi.spyOn(api, "openConsole").mockResolvedValue({ state: "running", reason: null, project: null });
  setConsoleSwitch("on");
  consoleAt(null);
  act(() => openConsole());
  await waitFor(() => expect(opened).toHaveBeenCalledWith(null));
  expect(live().project).not.toBeNull(); // the feed still names one
});

test("a reason the board does not know is a failure (review 3)", async () => {
  vi.spyOn(api, "openConsole").mockResolvedValue({ state: "unavailable", reason: "something_new" as never, project: null });
  setConsoleSwitch("on");
  consoleAt();
  act(() => openConsole());
  await screen.findByText(t("console.failed"));
});

test("an answer to an old check never ends the console opened since (review 4)", async () => {
  vi.useFakeTimers();
  try {
    vi.spyOn(api, "openConsole").mockResolvedValue({ state: "running", reason: null, project: null });
    vi.spyOn(api, "endConsole").mockResolvedValue({ ok: true });
    let answer: (s: { state: "none"; reason: null; project: null }) => void = () => undefined;
    vi.spyOn(api, "console").mockImplementationOnce(() => new Promise((ok) => (answer = ok)));
    setConsoleSwitch("on");
    const { container } = consoleAt(null);
    act(() => openConsole());
    const frame = () => container.querySelector(".terminal-frame")?.getAttribute("data-terminal");
    await act(() => vi.advanceTimersByTimeAsync(10));
    expect(frame()).toBe("console:0");
    await act(() => vi.advanceTimersByTimeAsync(3000)); // a check goes out; its answer waits
    fireEvent.click(screen.getByRole("button", { name: t("console.end") }));
    await act(() => vi.advanceTimersByTimeAsync(10));
    fireEvent.click(screen.getByRole("button", { name: t("console.open_again") }));
    await act(() => vi.advanceTimersByTimeAsync(10));
    expect(frame()).toBe("console:1");
    await act(async () => answer({ state: "none", reason: null, project: null })); // the old one: gone
    expect(frame()).toBe("console:1");
  } finally {
    vi.useRealTimers();
  }
});

test("the console opens only where it is offered: never off, never for a non-owner (FR-003)", () => {
  consoleAt();
  for (const offered of [null, "off"] as const) {
    setConsoleSwitch(offered);
    act(() => openConsole());
    expect(screen.getByTestId("console-open").textContent).toBe("false");
  }
});

test("open: the project being viewed, then the console's frame; End says it ended and offers Open again", async () => {
  const opened = vi.spyOn(api, "openConsole").mockResolvedValue({ state: "running", reason: null, project: "harbour" });
  const ended = vi.spyOn(api, "endConsole").mockResolvedValue({ ok: true });
  setConsoleSwitch("on");
  const { container } = consoleAt();
  act(() => openConsole());
  await waitFor(() => expect(container.querySelector(".terminal-frame")?.getAttribute("data-terminal")).toBe("console:0"));
  expect(opened).toHaveBeenCalledWith(live().project);
  fireEvent.click(screen.getByRole("button", { name: t("console.end") }));
  await screen.findByText(t("console.ended"));
  expect(ended).toHaveBeenCalledTimes(1);
  expect(container.querySelector(".terminal-frame")).toBeNull();
  expect(screen.queryByRole("group", { name: t("terminal.size") })).toBeNull(); // no frame: no size
  fireEvent.click(screen.getByRole("button", { name: t("console.open_again") }));
  await waitFor(() => expect(container.querySelector(".terminal-frame")?.getAttribute("data-terminal")).toBe("console:1"));
  expect(opened).toHaveBeenCalledTimes(2);
});

test("the sheet says why it cannot open: tmux missing, the host failing, or Rubban out of reach (FR-012)", async () => {
  setConsoleSwitch("unavailable");
  const open = vi.spyOn(api, "openConsole");
  // The service's own answer to an open it cannot do (contracts/console-api.md): 503 with the reason.
  const cases: [() => Promise<unknown>, string][] = [
    [() => Promise.reject(new ApiError(503, "console_unavailable", { reason: "tmux_missing" })), "console.unavailable_tmux"],
    [() => Promise.reject(new ApiError(503, "console_unavailable", { reason: "other" })), "console.failed"],
    [() => Promise.reject(new ApiError(503, "terminal_unavailable")), "console.failed"],
    [() => Promise.reject(new ApiError(0, "network")), "console.unreachable"],
  ];
  for (const [answer, key] of cases) {
    open.mockImplementationOnce(answer as () => ReturnType<typeof api.openConsole>);
    consoleAt();
    act(() => openConsole());
    expect(await screen.findByText(t(key))).toBeTruthy();
    act(() => closeConsole());
    cleanup();
  }
});

test("Back and Forward follow the console's history entry: never a Back that does nothing (review W4)", async () => {
  vi.spyOn(api, "openConsole").mockResolvedValue({ state: "running", reason: null, project: "harbour" });
  setConsoleSwitch("on");
  consoleAt();
  act(() => openConsole());
  expect(screen.getByTestId("console-open").textContent).toBe("true");
  const consoleEntry = window.history.state as object;
  // Somewhere else (a rail link): the sheet closes; Back onto the console's entry opens it again.
  act(() => {
    window.history.pushState(null, "", "#/elsewhere");
    window.dispatchEvent(new PopStateEvent("popstate", { state: null }));
  });
  expect(screen.getByTestId("console-open").textContent).toBe("false");
  act(() => {
    window.history.replaceState(consoleEntry, "", "#/");
    window.dispatchEvent(new PopStateEvent("popstate", { state: consoleEntry }));
  });
  expect(screen.getByTestId("console-open").textContent).toBe("true");
  await screen.findByRole("button", { name: t("console.end") });
});

test("only the service's 'no console' ends it on the sheet: a refused End leaves it running (Codex review)", async () => {
  vi.spyOn(api, "openConsole").mockResolvedValue({ state: "running", reason: null, project: "harbour" });
  vi.spyOn(api, "endConsole").mockRejectedValue(new ApiError(403, "csrf"));
  setConsoleSwitch("on");
  const { container } = consoleAt();
  act(() => openConsole());
  await waitFor(() => expect(container.querySelector(".terminal-frame")).not.toBeNull());
  fireEvent.click(screen.getByRole("button", { name: t("console.end") }));
  await waitFor(() => expect(api.endConsole).toHaveBeenCalled());
  await act(async () => undefined);
  expect(screen.queryByText(t("console.ended"))).toBeNull();
  expect(container.querySelector(".terminal-frame")).not.toBeNull();
});

// 019 FR-010, R6: the one resize handle (the sidebar's edge, Both, 016's terminal borders): a
// separator with its value, moved by the arrows (Shift for more), Home and End to the limits, Enter
// back to its reset; each move reported once.
test("a divider moves by keys within its limits and says its value", () => {
  const onChange = vi.fn();
  render(
    <Divider
      axis="inline"
      value={50}
      min={20}
      max={80}
      step={5}
      bigStep={15}
      reset={50}
      label="Resize"
      valueText={(v) => `${v}%`}
      fromPointer={() => 50}
      onChange={onChange}
    />,
  );
  const handle = screen.getByRole("separator", { name: "Resize" });
  expect(handle.getAttribute("aria-orientation")).toBe("vertical");
  expect(handle.getAttribute("aria-valuetext")).toBe("50%");
  fireEvent.keyDown(handle, { key: "ArrowRight" });
  fireEvent.keyDown(handle, { key: "ArrowLeft", shiftKey: true });
  fireEvent.keyDown(handle, { key: "Home" });
  fireEvent.keyDown(handle, { key: "End" });
  fireEvent.keyDown(handle, { key: "Enter" });
  expect(onChange.mock.calls.map(([v]) => v as number)).toEqual([55, 35, 20, 80, 50]);
});
