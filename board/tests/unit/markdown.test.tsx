/// <reference types="node" />
import { readFileSync } from "node:fs";
import { join } from "node:path";

import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import i18next from "i18next";
import { initReactI18next } from "react-i18next";
import { afterEach, beforeAll, expect, test, vi } from "vitest";

import type { CardProgress, FileRef, RoomMessage, UsageReport } from "../../src/api";
import { FileViewer } from "../../src/app/FileViewer";
import { LiveContext, type Live } from "../../src/app/live";
import type { Shown } from "../../src/components/displayState";
import { ProgressLine } from "../../src/components/ProgressLine";
import { Messages, titleProposal } from "../../src/app/Messages";
import { Report } from "../../src/app/Usage";
import { Markdown, replyDirection, safeUrl } from "../../src/components/Markdown";
import { ReleaseNotes } from "../../src/app/ReleaseNotes";
import { INTERPOLATION } from "../../src/i18n";

// 004: agent replies read as written (US5; research P2, P5.6, P5.9), progress while an agent
// works (US3, P5.5) and the files a reply names (US4, P3, P5).
const catalogue = JSON.parse(readFileSync(join(process.cwd(), "..", "i18n", "en", "board.json"), "utf-8")) as Record<string, unknown>;
const en = catalogue; // no fallback: a key missing from the catalogue fails its test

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
  vi.unstubAllGlobals();
});

const message = (over: Partial<RoomMessage>): RoomMessage => ({
  id: "m1",
  author: "agent",
  user: null,
  user_removed: false,
  mine: false,
  mentions: [],
  text: "",
  truncated: false,
  missed: false,
  origin: null,
  created_at: "2026-10-21T10:00:00Z",
  attachments: [],
  kind: null,
  ...over,
});

test("raw HTML, block and inline, shows as literal text and creates no element", () => {
  const text = '<script>alert(1)</script>\n\nSome <b>bold</b> and <img src="x" onerror="alert(2)"> here.\n\n<div onclick="x()">block</div>';
  const { container } = render(<Markdown text={text} />);
  expect(container.querySelector("script, b, img, div[onclick]")).toBeNull();
  expect(container.textContent).toContain("<script>alert(1)</script>");
  expect(container.textContent).toContain("<b>bold</b>");
  expect(container.textContent).toContain('<img src="x" onerror="alert(2)">');
  expect(container.textContent).toContain('<div onclick="x()">block</div>');
});

/** The catalogue's own text for a key, failing when the key is missing (t() would give the key). */
const text = (key: string, options?: Record<string, unknown>): string => {
  expect(i18next.exists(key), key).toBe(true);
  return i18next.t(key, options);
};

test("footnotes: the heading and the way back come from the catalogue, and their anchors work", () => {
  const { container } = render(
    <>
      <Markdown text={"One[^a] and again[^a].\n\n[^a]: The note."} />
      <Markdown text={"Two[^a].\n\n[^a]: Other."} />
    </>,
  );
  const [first, second] = [...container.querySelectorAll(".markdown")];
  const heading = first?.querySelector(".footnotes > :first-child");
  expect(heading?.textContent).toBe(text("markdown.footnotes"));
  expect(heading?.className).toBe("visually-hidden");
  // The reference points at its note, the note back at the reference: same document, same tab.
  const ref = first?.querySelector("a[data-footnote-ref]");
  const note = first?.querySelector(".footnotes li");
  expect(ref?.getAttribute("href")).toBe(`#${note?.id}`);
  expect(ref?.getAttribute("target")).toBeNull();
  expect(ref?.getAttribute("aria-describedby")).toBe(heading?.id);
  const backs = [...(first?.querySelectorAll("a[data-footnote-backref]") ?? [])];
  expect(backs).toHaveLength(2);
  expect(backs[0]?.getAttribute("href")).toBe(`#${ref?.id}`);
  expect(backs[0]?.getAttribute("aria-label")).toBe(text("markdown.back_to_reference", { n: "1" }));
  expect(backs[1]?.getAttribute("aria-label")).toBe(text("markdown.back_to_reference", { n: "1-2" }));
  for (const a of backs) expect(document.getElementById((a.getAttribute("href") ?? "").slice(1))).not.toBeNull();
  // Two replies never share an id.
  const ids = [...container.querySelectorAll("[id]")].map((e) => e.id);
  expect(new Set(ids).size).toBe(ids.length);
  expect(second?.querySelector(".footnotes li")?.id).not.toBe(note?.id);
});

test("safeUrl keeps only a footnote's own same-document anchors", () => {
  for (const ok of ["#user-content-fn-1", "#user-content-fnref-1", "#user-content-fnref-1-2", "#user-content-r1-fn-a"])
    expect(safeUrl(ok), ok).toBe(ok);
  for (const bad of ["#user-content-x", "#fn-1", "#user-content-fn-", "#user-content-fn-1<x", "#user-content-fn-1#y", "user-content-fn-1"])
    expect(safeUrl(bad), bad).toBeNull();
});

test("task lists: a glyph that says done or not done, never an unlabeled checkbox", () => {
  const { container } = render(<Markdown text={"- [ ] write it\n- [x] test it"} />);
  expect(container.querySelector("input")).toBeNull();
  // Like axe's "label" rule: no form control without an accessible name.
  for (const el of container.querySelectorAll("input, select, textarea, [role=checkbox]"))
    expect(el.getAttribute("aria-label") ?? el.getAttribute("aria-labelledby")).toBeTruthy();
  const boxes = [...container.querySelectorAll('.md-task[role="img"]')];
  expect(boxes.map((b) => b.getAttribute("aria-label"))).toEqual([text("markdown.task_open"), text("markdown.task_done")]);
  for (const b of boxes) expect(b.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true");
  expect(container.querySelectorAll("li")[0]?.textContent?.trim()).toBe("write it");
});

test("safeUrl allows only absolute http, https and mailto", () => {
  expect(safeUrl("https://example.com/a?b=1")).toBe("https://example.com/a?b=1");
  expect(safeUrl("HTTP://example.com")).toBe("HTTP://example.com");
  expect(safeUrl("mailto:someone@example.com")).toBe("mailto:someone@example.com");
  expect(safeUrl("  https://example.com  ")).toBe("https://example.com");
  for (const bad of [
    "javascript:alert(1)",
    "JaVaScript:alert(1)",
    "&#106;avascript:alert(1)",
    "&#x6A;avascript:alert(1)",
    "%6aavascript:alert(1)",
    "java\tscript:alert(1)",
    "java\nscript:alert(1)",
    "\u0001javascript:alert(1)",
    "java\u200bscript:alert(1)",
    "//evil.example/x",
    "/relative/path",
    "relative/path",
    "#top",
    "?q=1",
    "data:text/html;base64,PHNjcmlwdD4=",
    "data:image/svg+xml,<svg onload=alert(1)>",
    "vbscript:msgbox(1)",
    "file:///etc/hosts",
    "",
  ]) {
    expect(safeUrl(bad), bad).toBeNull();
  }
  // Stripping happens before the scheme is read: an http link with a tab is still http.
  expect(safeUrl("ht\ttps://example.com")).toBe("https://example.com");
});

test("refused links render as plain text, allowed ones open in a new tab", () => {
  const text = [
    "[ok](https://example.com)",
    "[js](JaVaScript:alert(1))",
    "[ent](&#106;avascript:alert(1))",
    "[pct](%6aavascript:alert(1))",
    "[proto](//evil.example)",
    "[rel](./x.md)",
    "[data](data:text/html,x)",
    "[vb](vbscript:x)",
    "<javascript:alert(1)>",
  ].join("\n\n");
  const { container } = render(<Markdown text={text} />);
  const anchors = [...container.querySelectorAll("a")];
  expect(anchors).toHaveLength(1);
  expect(anchors[0]?.getAttribute("href")).toBe("https://example.com");
  expect(anchors[0]?.getAttribute("target")).toBe("_blank");
  expect(anchors[0]?.getAttribute("rel")).toBe("noopener noreferrer");
  for (const word of ["js", "ent", "pct", "proto", "rel", "data", "vb", "javascript:alert(1)"]) {
    expect(container.textContent).toContain(word);
  }
});

test("images are never loaded: alt text, linked only when safe", () => {
  const text = [
    "![a chart](https://example.com/c.png)",
    "![svg payload](data:image/svg+xml,%3Csvg%20onload%3Dalert(1)%3E)",
    "![local](./pic.png)",
    "![js](javascript:alert(1))",
  ].join("\n\n");
  const { container } = render(<Markdown text={text} />);
  expect(container.querySelector("img, svg, image")).toBeNull();
  const anchors = [...container.querySelectorAll("a")];
  expect(anchors).toHaveLength(1);
  expect(anchors[0]?.textContent).toBe("a chart");
  expect(anchors[0]?.getAttribute("href")).toBe("https://example.com/c.png");
  for (const alt of ["svg payload", "local", "js"]) expect(screen.getByText(alt).tagName).toBe("SPAN");
});

test("code is left-to-right, each block takes its own direction, headings sit under the thread", () => {
  const text = "# عنوان\n\nهذه فقرة فيها `npm run build` داخلها.\n\n```\nuv run pytest\n```\n\n- بند\n\n> اقتباس\n\n| a | b |\n|---|---|\n| 1 | 2 |";
  const { container } = render(<Markdown text={text} />);
  for (const el of container.querySelectorAll("code, pre")) expect(el.getAttribute("dir")).toBe("ltr");
  expect(container.querySelectorAll("code")).toHaveLength(2);
  for (const el of container.querySelectorAll("p, li, blockquote, h4")) expect(el.getAttribute("dir")).toBe("auto");
  expect(container.querySelector("h1, h2, h3")).toBeNull();
  expect(container.querySelector("h4")?.textContent).toBe("عنوان");
  expect(container.querySelector(".md-table > table")).not.toBeNull();
  // Rendering changes no characters: the paragraph's text is the source's, in order.
  expect(container.querySelector("p")?.textContent).toBe("هذه فقرة فيها npm run build داخلها.");
});

test("Copy copies exactly the stored reply text", async () => {
  const stored = "# Title\n\n**bold** `code` <script>x</script>\n\nعربي  \n";
  const writeText = vi.fn(() => Promise.resolve());
  vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
  render(<Messages thread="app" messages={[message({ text: stored })]} />);
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: i18next.t("message.copy") }));
    await Promise.resolve();
  });
  expect(writeText).toHaveBeenCalledWith(stored);
  expect(screen.getByRole("status").textContent).toBe(i18next.t("message.copied"));
});

// Over plain http from another device there is no clipboard API: Copy selects the stored text
// in an off-screen box and copies that, and says so only when that fails too.
test("Copy works without the clipboard API, and says so when it cannot copy", async () => {
  vi.stubGlobal("navigator", { ...navigator, clipboard: undefined });
  const stored = "line one\n**two**";
  let selected = "";
  const execCommand = vi.fn(() => {
    selected = document.querySelector<HTMLTextAreaElement>(".copy-scratch")?.value ?? "";
    return true;
  });
  Object.defineProperty(document, "execCommand", { value: execCommand, configurable: true });
  render(<Messages thread="app" messages={[message({ text: stored })]} />);
  const button = screen.getByRole("button", { name: i18next.t("message.copy") });
  await act(async () => {
    fireEvent.click(button);
    await Promise.resolve();
  });
  expect(execCommand).toHaveBeenCalledWith("copy");
  expect(selected).toBe(stored);
  expect(screen.getByRole("status").textContent).toBe(i18next.t("message.copied"));
  expect(document.querySelector(".copy-scratch")).toBeNull(); // the box is gone again
  expect(document.activeElement).toBe(button); // focus goes back to Copy
  execCommand.mockReturnValue(false);
  await act(async () => {
    fireEvent.click(button);
    await Promise.resolve();
  });
  expect(screen.getByRole("status").textContent).toBe(i18next.t("message.copy_failed"));
});

test("your own messages stay plain text, with no Copy button", () => {
  const text = "# not a heading\n\n**not bold** <b>x</b>";
  const { container } = render(<Messages thread="app" messages={[message({ author: "user", mine: true, text })]} />);
  expect(container.querySelector(".markdown, h4, strong, b")).toBeNull();
  expect(container.querySelector(".message-text")?.textContent).toBe(text);
  expect(screen.queryByRole("button", { name: i18next.t("message.copy") })).toBeNull();
});

// 011 FR-031: a reply's title proposal is drawn as a tag; the reply itself is never changed.
test("a reply's last-line title proposal shows as a tag, kept as received; Copy copies it exactly", async () => {
  const stored = "Done: the prices endpoint works.\n\n[[title: Prices endpoint, v2]]\n";
  expect(titleProposal(stored)).toEqual({ before: "Done: the prices endpoint works.\n", line: "[[title: Prices endpoint, v2]]", title: "Prices endpoint, v2" });
  expect(titleProposal("[[title: x]] and more")).toBeNull(); // only a line that is exactly the marker
  expect(titleProposal("text\n[[title: x]]\nafter")).toBeNull(); // only the last line
  const writeText = vi.fn(() => Promise.resolve());
  vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
  const { container } = render(<Messages thread="app" messages={[message({ text: stored })]} />);
  const tag = container.querySelector(".message-title-tag");
  expect(tag?.textContent).toContain(i18next.t("message.title_proposed", { title: "Prices endpoint, v2" }));
  expect(tag?.textContent).toContain("[[title: Prices endpoint, v2]]"); // the characters stay in the page
  expect(container.querySelector(".markdown")?.textContent).not.toContain("[[title:");
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: i18next.t("message.copy") }));
    await Promise.resolve();
  });
  expect(writeText).toHaveBeenCalledWith(stored);
});

// 008: a cost Claude Code did not report is null and shows as "—", never $0.
test("usage: unreported costs show as unknown, never $0", () => {
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q, addEventListener: () => undefined, removeEventListener: () => undefined }));
  const data: UsageReport = {
    range: "30d",
    from: "2026-09-22",
    to: "2026-10-21",
    cost_shown: true,
    source: "s",
    turns_source: "t",
    headline: {
      cost: null,
      last7: null,
      prev7: 0,
      change_pct: null,
      lines: 3,
      lines_last7: 3,
      lines_prev7: 0,
      lines_change_pct: null,
      cache_ratio: null,
    },
    days: [{ day: "2026-10-20", cost: null, lines_added: 2, lines_removed: 1, active_ms: 1000 }],
    models: [{ model: "m", cost: null, active_ms: 1000, conversations: 1 }],
    projects: [{ project: "p", cost: null, lines_added: 2, conversations: 1 }],
    members: [{ project: "p", member: "app", cost: null, lines_added: 2, conversations: 1 }],
    conversations: [
      {
        id: "c1",
        title: "T",
        project: "p",
        member: "app",
        model: null,
        cost: null,
        lines_added: 2,
        lines_removed: 1,
        context_tokens: null,
        turns: null,
        last_day: "2026-10-20",
      },
    ],
    without_usage: 0,
  };
  const { container } = render(<Report data={data} />);
  expect(container.textContent).not.toMatch(/\$\s?0/);
  expect(container.textContent).toContain(i18next.t("usage.headline.change_unreported"));
  expect(container.querySelector("rect title")?.textContent).toContain(i18next.t("context.unknown"));
});

// --- 004 US3: progress ----------------------------------------------------------------------

const NOW = new Date("2026-10-21T10:03:00Z");
const liveAt = (now: () => Date = () => NOW): Live => ({
  cards: [],
  workspace: null,
  threads: {},
  online: true,
  elapsed: () => 0,
  summaryAge: () => 0,
  drafts: new Map(),
  setDraft: () => undefined,
  threadMeta: {},
  revision: 0,
  serviceNow: now,
  projects: null,
  spacesRevision: null,
  project: "harbour",
  view: () => undefined,
  changed: null,
  summaryRevision: 0,
  plan: null,
  ticket: null,
});
const working: Shown = { state: "working", source: "hook:PreToolUse", ageSeconds: 5, at: null, reason: null };
const stale: Shown = { state: "stale", source: "hook:PreToolUse", ageSeconds: 2460, at: null, reason: "stale" };
const plain = (el: Element) => (el.textContent ?? "").replace(/[⁨⁩]/g, "");
const progressAt = (progress: CardProgress | null, shown: Shown, now?: () => Date) =>
  render(
    <LiveContext.Provider value={liveAt(now)}>
      <p data-testid="line">
        <ProgressLine progress={progress} shown={shown} />
      </p>
    </LiveContext.Provider>,
  );

test("progress says the last tool, the count and the time since the turn was asked", () => {
  progressAt({ tool: "mcp__github__create_pr", count: 7, since: "2026-10-21T10:00:00Z" }, working);
  const line = screen.getByTestId("line");
  expect(plain(line)).toBe("Last: mcp__github__create_pr · 7 tools · 3 minutes");
  // The tool as reported: a left-to-right island, never translated.
  const island = line.querySelector('bdi[dir="ltr"]');
  expect(island?.textContent).toBe("mcp__github__create_pr");
});

test("progress with no tool seen yet says the count and time only", () => {
  progressAt({ tool: null, count: 1, since: "2026-10-21T10:02:30Z" }, working);
  expect(plain(screen.getByTestId("line"))).toBe("1 tool · 30 seconds");
});

test("a stale card shows its stale text instead of the progress", () => {
  progressAt({ tool: "Bash", count: 3, since: "2026-10-21T10:00:00Z" }, stale);
  const text = plain(screen.getByTestId("line"));
  expect(text).not.toContain("Bash");
  expect(text).toBe(i18next.t("display.stale_since", { age: "41 minutes" }).replace(/[⁨⁩]/g, ""));
});

test("no open turn: no progress line", () => {
  progressAt(null, working);
  expect(screen.getByTestId("line").textContent).toBe("");
});

test("the elapsed time moves on with no new card", () => {
  vi.useFakeTimers();
  vi.setSystemTime(NOW);
  try {
    progressAt({ tool: "Bash", count: 2, since: "2026-10-21T10:00:00Z" }, working, () => new Date());
    act(() => {
      vi.advanceTimersByTime(120_000);
    });
    expect(plain(screen.getByTestId("line"))).toBe("Last: Bash · 2 tools · 5 minutes");
  } finally {
    vi.useRealTimers();
  }
});

// --- 004 US4: files named in replies --------------------------------------------------------

const video: FileRef = { path: "content/reel/final.mp4", rel: "content/reel/final.mp4", size: 2_400_000, kind: "video" };

test("file chips come only from a reply's own files, and only with its conversation", () => {
  const { rerender } = render(
    <Messages thread="app" conversation="c1" messages={[message({ text: "Done: content/reel/final.mp4", files: [video] })]} />,
  );
  const chips = screen.getByRole("list", { name: "Files in this reply" });
  const chip = chips.querySelector("button.file-chip");
  expect(chip?.querySelector('bdi[dir="ltr"]')?.textContent).toBe("final.mp4");
  expect(chip?.textContent).toContain("Video"); // the kind in words, not by its icon alone
  // A path in the text that the service did not list stays text.
  rerender(<Messages thread="app" conversation="c1" messages={[message({ text: "Done: content/reel/final.mp4" })]} />);
  expect(screen.queryByRole("list", { name: "Files in this reply" })).toBeNull();
  // No conversation to serve it from: no chip.
  rerender(<Messages thread="app" messages={[message({ text: "x", files: [video] })]} />);
  expect(screen.queryByRole("list", { name: "Files in this reply" })).toBeNull();
  // Your own messages never get chips.
  rerender(<Messages thread="app" conversation="c1" messages={[message({ author: "user", mine: true, text: "x", files: [video] })]} />);
  expect(screen.queryByRole("list", { name: "Files in this reply" })).toBeNull();
});

const served = (answer: (url: string) => Response) => {
  const fetchMock = vi.fn(async (url: string) => answer(url));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
};
const viewer = (file: FileRef, local = false) =>
  render(<FileViewer open={{ conversation: "c1", file }} local={local} />);

test("the viewer shows video and audio with controls, from the files route", async () => {
  served(() => new Response("x", { status: 206 }));
  const { container, unmount } = viewer(video);
  await waitFor(() => expect(container.querySelector("video")).toBeTruthy());
  const v = container.querySelector("video");
  expect(v?.hasAttribute("controls")).toBe(true);
  expect(v?.getAttribute("src")).toBe("/api/v1/files?conversation=c1&path=content%2Freel%2Ffinal.mp4");
  unmount();
  const audio = viewer({ ...video, rel: "a/voice.mp3", path: "a/voice.mp3", kind: "audio" }).container;
  await waitFor(() => expect(audio.querySelector("audio[controls]")).toBeTruthy());
});

test("the viewer shows an image, and a text preview read-only in its own direction", async () => {
  served((url) =>
    url.includes("preview=1")
      ? new Response(JSON.stringify({ text: "line one\nline two", truncated: true }), { status: 200 })
      : new Response("x", { status: 206 }),
  );
  const img = viewer({ ...video, rel: "out/shot.png", kind: "image" });
  await waitFor(() => expect(img.container.querySelector("img.file-media")).toBeTruthy());
  img.unmount();
  const text = viewer({ ...video, rel: "notes/todo.md", kind: "text" });
  await waitFor(() => expect(text.container.querySelector("pre")).toBeTruthy());
  const pre = text.container.querySelector("pre");
  expect(pre?.getAttribute("dir")).toBe("auto");
  expect(pre?.textContent).toBe("line one\nline two");
  expect(screen.getByText("Only the start of this file is shown.")).toBeTruthy();
});

test("a PDF and other kinds offer a new tab and a download only", async () => {
  served(() => new Response("x", { status: 206 }));
  for (const kind of ["pdf", "other"] as const) {
    const { container, unmount } = viewer({ ...video, rel: `out/doc.${kind}`, kind });
    await waitFor(() => expect(container.querySelector(".file-body .context-note")?.textContent).not.toBe(i18next.t("board.loading")));
    expect(container.querySelector("video, audio, img, pre, iframe, embed, object")).toBeNull();
    expect(screen.getByRole("link", { name: "Open in new tab" }).getAttribute("target")).toBe("_blank");
    expect(screen.getByRole("link", { name: "Download" }).getAttribute("href")).toContain("download=1");
    unmount();
  }
});

test("a file that is gone says so, and nothing of it is offered", async () => {
  served(() => new Response(JSON.stringify({ error: { code: "not_found", params: {} } }), { status: 404 }));
  const { container } = viewer(video, true);
  await waitFor(() => expect(screen.getByText("This file is no longer there.")).toBeTruthy());
  expect(container.querySelector("video")).toBeNull();
  expect(screen.queryByRole("link", { name: "Download" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Open on this computer" })).toBeNull();
});

test("Open on this computer only when the service says this browser is local", async () => {
  served(() => new Response("x", { status: 206 }));
  const away = viewer(video, false);
  await waitFor(() => expect(away.container.querySelector("video")).toBeTruthy());
  expect(screen.queryByRole("button", { name: "Open on this computer" })).toBeNull();
  away.unmount();
  const fetchMock = served((url) =>
    url === "/api/v1/files/open" ? new Response(JSON.stringify({ outcome: "opened" }), { status: 202 }) : new Response("x", { status: 206 }),
  );
  const here = viewer(video, true);
  await waitFor(() => expect(here.container.querySelector("video")).toBeTruthy());
  fireEvent.click(screen.getByRole("button", { name: "Open on this computer" }));
  await waitFor(() => expect(screen.getByText("Opened on this computer.")).toBeTruthy());
  const open = (fetchMock.mock.calls as unknown as [string, RequestInit][]).find(([u]) => u === "/api/v1/files/open");
  expect(JSON.parse(String(open?.[1].body))).toEqual({ conversation: "c1", path: "content/reel/final.mp4" });
});

// 018 US2: an offered release's notes in the overlay, through the same renderer, with the link to
// its release page; none, and cut, say so.
test("release notes show rendered, with the release page link", () => {
  const page = "https://github.com/IbdaaSolutions/rubban/releases/tag/v0.1.7";
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.open = true; };
  const notes = "## Features\n\n* **Progress** <script>alert(1)</script> ![x](https://example.invalid/x.png)";
  const { unmount } = render(<ReleaseNotes offer={{ version: "0.1.7", notes_url: page, notes, notes_cut: true }} onClose={() => {}} />);
  const dialog = screen.getByRole("dialog", { name: "Release notes for Rubban 0.1.7" });
  expect(dialog.querySelector("h2.bottom-sheet-title")).not.toBeNull();
  expect(screen.getByRole("heading", { name: "Features" })).toBeTruthy();
  expect(dialog.querySelector("script, img")).toBeNull(); // HTML stays text, images never load
  expect(screen.getByText(en_("updates.notes_cut"))).toBeTruthy();
  expect(screen.getByRole("link", { name: en_("updates.notes_open_github") }).getAttribute("href")).toBe(page);
  unmount();
  render(<ReleaseNotes offer={{ version: "0.1.7", notes_url: "https://example.invalid/", notes: null }} onClose={() => {}} />);
  expect(screen.getByText(en_("updates.notes_none"))).toBeTruthy();
  expect(screen.queryByRole("link")).toBeNull(); // not the project's release page: no link out
});

function en_(key: string): string {
  return key.split(".").reduce<unknown>((o, k) => (o as Record<string, unknown>)[k], en) as string;
}

// 019: a reply reads in the direction of its own first letter outside code, so an English reply in
// an Arabic board lines up left to right (and the other way round); code alone leaves the board's.
test("a reply's direction comes from its own words, not its code", () => {
  expect(replyDirection("`كود` Run the tests first.\n\nهذا سطر")).toBe("ltr");
  expect(replyDirection("```python\n# Create it\n```\nسأشغّل الاختبارات")).toBe("rtl");
  expect(replyDirection("```\nuv sync\n```")).toBeUndefined();
  expect(replyDirection("<!-- note -->\nهذا سطر")).toBe("rtl");
  expect(replyDirection("`<!--` هذا سطر")).toBe("rtl");
});

// 019 (D-47): a named language is coloured as elements (no HTML parsed), Copy still takes the code
// as written, and a diff or an unknown language stays plain.
test("code is coloured by its fence's language and copied as written", async () => {
  const writeText = vi.fn(() => Promise.resolve());
  vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
  const src = 'def f(x):\n    # "<b>not html</b>"\n    return 1\n';
  const { container } = render(
    <Markdown text={"```py\n" + src + "```\n\n```diff\n+a\n```\n\n```klingon\nqapla'\n```"} />,
  );
  const [py, diff, odd] = [...container.querySelectorAll("pre code")];
  expect(py?.querySelector(".hljs-keyword")?.textContent).toBe("def");
  expect(py?.querySelector(".hljs-comment")?.textContent).toBe('# "<b>not html</b>"');
  expect(container.querySelector("b")).toBeNull();
  expect(diff?.querySelector(".hljs-addition")).toBeNull();
  expect(diff?.querySelector(".md-diff-add")).not.toBeNull();
  expect(odd?.querySelector("span")).toBeNull();
  const [copy] = screen.getAllByRole("button", { name: en_("markdown.copy_code") });
  if (copy) fireEvent.click(copy);
  await act(async () => Promise.resolve());
  expect(writeText).toHaveBeenCalledWith(src.replace(/\n$/, ""));
  vi.unstubAllGlobals();
});
