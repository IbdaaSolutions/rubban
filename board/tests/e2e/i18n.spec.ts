// Multilingual and RTL end to end (T076; FR-052, FR-070 to FR-073, SC-010; quickstart V10, V14).
import { spawn, type ChildProcess } from "node:child_process";
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { expect, test, type Page } from "@playwright/test";

import { axeClean, compose, iso, layoutOf, noOverflow, paneText, prefer, PYTHON, say, settled, signIn } from "./demo";

const REPO = fileURLToPath(new URL("../../..", import.meta.url));

async function useLanguage(page: Page, code: string) {
  await page.getByRole("button", { name: /Account and settings|الحساب والإعدادات/ }).click();
  await page.locator("#lang").selectOption(code);
  await page.keyboard.press("Escape");
  await expect(page.locator("html")).toHaveAttribute("lang", code);
}

test.beforeEach(async ({ page }) => {
  await prefer(page, "en");
});

test("Arabic mirrors the layout; English does not", async ({ page }) => {
  await signIn(page);
  const box = async (sel: string) => {
    const b = await page.locator(sel).first().boundingBox();
    if (!b) throw new Error(`not laid out: ${sel}`);
    return b;
  };
  // On a tile's state line the glyph comes first in reading order: left in LTR, right in RTL.
  const glyphLeftOfName = async () => (await box("li.tile .tile-state .state svg")).x < (await box("li.tile .tile-state .state-word")).x;
  await expect(page.locator("li.tile").first()).toBeVisible();
  expect(await glyphLeftOfName()).toBe(true);
  const rail = layoutOf(page) !== "phone"; // below 768, one screen at a time
  // 011: your own messages sit at the reading end, as in a chat (005 FR-005 had them at the
  // start): the right edge in English, the left in Arabic, inside the log's own padding.
  const atEnd = async (rtl: boolean) => {
    const log = await box("[role=log]");
    const mine = await box("[role=log] .message-mine .message-body");
    const fromEnd = rtl ? mine.x - log.x : log.x + log.width - (mine.x + mine.width);
    return fromEnd <= 32; // the log's padding and its scroll bar
  };
  if (rail) {
    await page.goto("/harbour/agents/lead?pane=agents"); // the Agents tab's list beside the Lead
    expect((await box("nav.threads")).x).toBeLessThan((await box("main.main")).x);
    expect(await atEnd(false)).toBe(true);
  }
  await useLanguage(page, "ar");
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  if (rail) {
    expect((await box("nav.threads")).x).toBeGreaterThan((await box("main.main")).x); // the rail at the start edge
    expect(await atEnd(true)).toBe(true);
    await expect(page.locator("a.agent-row bdi[dir='ltr']").first()).toBeVisible();
  }
  await page.goto("/#/p/harbour");
  await expect(page.locator("li.tile").first()).toBeVisible();
  expect(await glyphLeftOfName()).toBe(false);
  // Names stay left-to-right islands inside the Arabic layout.
  await expect(page.locator(".tile-name bdi[dir='ltr']").first()).toBeVisible();
  await noOverflow(page);
});

test("Arabic typed in a conversation reaches the session unchanged (V10)", async ({ page }, info) => {
  await signIn(page, "/#/p/harbour/t/studio");
  await useLanguage(page, "ar");
  // While a session waits on a permission answer, nothing can be sent to it.
  await page.goto("/#/p/harbour/t/site");
  await expect(page.getByRole("button", { name: "أرسل", exact: true })).toBeDisabled();
  await page.goto("/#/p/harbour/t/studio");
  const tag = `${info.project.name}-${Date.now()}`;
  // Each line carries this run's tag: the pane keeps earlier runs' text, which must not count.
  const lines = [`رتّب ملفات الإعداد ${tag}-1`, `ثم أخبرني بما تغيّر ${tag}-2`];
  await page.getByLabel(`رسالة إلى ${iso("studio")}`).fill(lines.join("\n"));
  await page.getByRole("button", { name: "أرسل", exact: true }).click();
  // What the real tmux session received, read back from its pane: both lines, in order, intact.
  await expect.poll(() => paneText("studio")).toContain(lines[1]);
  const pane = paneText("studio");
  const first = pane.indexOf(lines[0]);
  expect(first).toBeGreaterThanOrEqual(0);
  expect(pane.indexOf(lines[1])).toBeGreaterThan(first);
});

test("a locale folder added at runtime appears after a restart, with no rebuild (V14)", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "one run is enough: it starts its own service");
  const root = mkdtempSync(join(tmpdir(), "rubban-i18n-"));
  cpSync(join(REPO, "i18n"), root, { recursive: true });
  cpSync(join(root, "en"), join(root, "xx"), { recursive: true });
  writeFileSync(join(root, "xx", "_meta.json"), JSON.stringify({ dir: "ltr", native_name: "Test locale", plurals: ["one", "other"] }));
  const board = JSON.parse(readFileSync(join(root, "xx", "board.json"), "utf-8")) as { app: { name: string } };
  board.app.name = "Rubban XX";
  writeFileSync(join(root, "xx", "board.json"), JSON.stringify(board));
  const port = 8442;
  const [cmd, ...pre] = PYTHON.split(" ");
  let service: ChildProcess | null = null;
  try {
    service = spawn(cmd, [...pre, "tests/fixtures/board_demo.py", "--port", String(port)], {
      cwd: REPO,
      env: { ...process.env, RUBBAN_I18N_DIR: root },
      stdio: "ignore",
    });
    const base = `http://127.0.0.1:${port}`;
    await expect
      .poll(async () => (await fetch(`${base}/api/v1/auth/methods`).then((r) => r.status).catch(() => 0)), { timeout: 20_000 })
      .toBe(200);
    await signIn(page, `${base}/#/p/harbour`);
    await page.getByRole("button", { name: "Account and settings" }).click();
    await expect(page.locator("#lang option", { hasText: "Test locale" })).toHaveCount(1);
    await page.locator("#lang").selectOption("xx");
    await expect(page.locator("html")).toHaveAttribute("lang", "xx");
    await expect(page.locator(".wordmark")).toHaveText("Rubban XX"); // the new catalogue is used
  } finally {
    service?.kill("SIGTERM");
    rmSync(root, { recursive: true, force: true });
  }
});

test("names inside Arabic sentences are isolated, so they never reorder (Constitution XI)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/site");
  await useLanguage(page, "ar");
  // The action card's one sentence: session and tool names each in their own isolate.
  const title = page.locator("main .perm[data-form=full] .perm-title");
  await expect(title).toContainText(iso("site"));
  await expect(title).toContainText(iso("Bash"));
  await page.goto("/#/p/harbour/t/app");
  await expect(page.locator("textarea.message-box")).toHaveAttribute("placeholder", new RegExp(iso("app")));
});

test("the back arrow is mirrored once, by the text itself (akhiq T090 cycle 5)", async ({ page }) => {
  await signIn(page, "/#/users"); // the Users page shows its Back link at every width
  await useLanguage(page, "ar");
  // "‹" is bidi-mirrored: right-to-left text already turns it around, so CSS must not flip it
  // a second time; the "opens elsewhere" arrow is not mirrored, so CSS does flip that one.
  const arrow = page.locator("main .back-link span[aria-hidden]").first();
  await expect(arrow).toBeVisible();
  await expect(arrow).toHaveCSS("transform", "none");
  await expect(arrow).toHaveText("\u2039");
});

// The rail's key hints ("Alt+1", "⌥1") are a key name and a digit: they stay left to right in
// Arabic, never "1+Alt" (XI). The row's link names its shortcut for assistive technology.
test("Arabic: the rail's key hints stay left to right (XI)", async ({ page }, info) => {
  test.skip(info.project.name !== "wide", "the hints show in the wide layout");
  await prefer(page, "ar");
  await signIn(page, "/harbour/agents/studio?pane=agents"); // the Agents tab's list (FR-011b)
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  const hints = page.locator(".threads kbd.key-hint");
  await expect(hints.first()).toBeVisible();
  for (const hint of await hints.all()) {
    await expect(hint).toHaveCSS("direction", "ltr");
    await expect(hint).toHaveCSS("unicode-bidi", "isolate");
  }
  await expect(page.locator(".threads-lead a.agent-row")).toHaveAttribute("aria-keyshortcuts", "Alt+0");
});

// 005 T054: the queue, the deck, a thread and the bottom tabs, right to left at 390.
test("Arabic at 390: queue, deck, thread and bottom tabs right to left, with no sideways scroll (T054)", async ({ page }, info) => {
  test.skip(info.project.name !== "phone-390", "the 390 phone");
  await page.emulateMedia({ reducedMotion: "reduce" });
  await prefer(page, "ar");
  await signIn(page, "/");
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  const box = async (sel: string) => {
    const b = await page.locator(sel).first().boundingBox();
    if (!b) throw new Error(`not laid out: ${sel}`);
    return b;
  };
  // The queue: its heading in Arabic, each item's glyph at the start (right) edge.
  await expect(page.locator("#queue-needs > span").first()).toHaveText(say("ar", "nav.needs_you"));
  expect((await box("a.queue-link .queue-glyph")).x).toBeGreaterThan((await box("a.queue-link .queue-title")).x);
  await expect(page.locator("a.queue-link .queue-project bdi[dir=ltr]").first()).toBeVisible();
  await noOverflow(page);
  await axeClean(page);
  // The bottom tabs run from the right: Needs you first.
  const tabs = page.getByRole("navigation", { name: say("ar", "bottom.label") }).getByRole("link");
  await expect(tabs.first()).toContainText(say("ar", "nav.needs_you"));
  expect((await tabs.first().boundingBox())?.x ?? 0).toBeGreaterThan((await tabs.last().boundingBox())?.x ?? 0);
  // The deck.
  await tabs.nth(1).click();
  await expect(page).toHaveURL(/\/harbour$/);
  await expect(page.locator(".deck-grid li.tile")).toHaveCount(6);
  expect((await box("li.tile .tile-state .state svg")).x).toBeGreaterThan((await box("li.tile .tile-state .state-word")).x);
  await noOverflow(page);
  await axeClean(page);
  // A thread: the back arrow and "open in the app" mirror; the terminal glyph and the command stay
  // left to right.
  await page.goto("/#/p/harbour/t/site");
  const command = page.locator(".perm pre.action-command");
  await expect(command).toHaveAttribute("dir", "ltr");
  await expect(command).toHaveCSS("direction", "ltr");
  await expect(page.locator(".thread-head .thread-back svg.icon")).toHaveCSS("transform", "matrix(-1, 0, 0, 1, 0, 0)");
  const control = page.locator(".thread-head .session-control");
  await expect(control.locator(".session-part").first().locator("svg")).toHaveCSS("transform", "none"); // the terminal
  await expect(control.locator(".session-part").nth(1).locator("svg")).toHaveCSS("transform", "matrix(-1, 0, 0, 1, 0, 0)");
  await noOverflow(page);
  await axeClean(page);
  // The Lead's thread, with the team above it.
  await tabs.nth(2).click();
  await expect(page).toHaveURL(/\/harbour\/agents\/lead$/);
  await expect(page.locator(".team-strip")).toBeVisible();
  await noOverflow(page);
});

// 006 A9 (T032): the saved prompts and a locked conversation's lock line, right to left at 390,
// each control a 44px target, axe AA in light and dark.
test("Arabic at 390: saved prompts and the lock line, right to left, 44px, axe clean light and dark (006 A9)", async ({ page }, info) => {
  test.skip(info.project.name !== "phone-390", "the 390 phone");
  await page.emulateMedia({ reducedMotion: "reduce", colorScheme: "light" });
  await prefer(page, "ar");
  await signIn(page, "/#/p/harbour/t/studio");
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  // 010 FR-008: on a phone the prompts are behind one button in the box's row, as a bottom sheet.
  const fold = page.getByRole("button", { name: say("ar", "prompts.title") });
  await expect(fold).toBeVisible(); // a reload (a clean address) draws the page anew
  expect((await fold.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(44);
  await fold.click();
  const sheet = page.locator("dialog.saved-prompts-sheet");
  const use = sheet.getByRole("button", { name: /^Run the tests/ });
  await expect(use).toBeVisible();
  // The label is the owner's own text, as saved: an isolate in the Arabic sheet.
  await expect(use.locator("bdi")).toHaveText("Run the tests");
  for (const b of await sheet.getByRole("button").all()) {
    expect((await b.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(44);
  }
  // The sheet reads from the right: its title right of its Close button.
  const title = await sheet.locator(".bottom-sheet-title").boundingBox();
  const close = await sheet.getByRole("button", { name: say("ar", "context.close") }).boundingBox();
  expect((title?.x ?? 0) > (close?.x ?? 0)).toBe(true);
  await noOverflow(page);
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    await axeClean(page);
  }
  await page.keyboard.press("Escape");
  // infra is locked: the box is off and the lock line says who and when, the name an LTR island.
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/#/p/harbour/t/infra");
  const line = page.locator("form.composer .lock-line");
  await expect(line).toBeVisible();
  await expect(line.locator("bdi[dir=ltr]")).toHaveText("owner");
  await expect(page.getByLabel(say("ar", "composer.label_agent", { name: "infra" }))).toBeDisabled();
  const unlock = line.getByRole("button", { name: say("ar", "lock.unlock") });
  expect((await unlock.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(44);
  await noOverflow(page);
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    await axeClean(page);
  }
});

test("Arabic: the usage page right to left at 1440 and 390, figures as LTR islands, axe clean light and dark (008 T117)", async ({ page }, info) => {
  test.skip(!["desktop", "phone-390"].includes(info.project.name), "1440 and the 390 phone");
  await page.emulateMedia({ reducedMotion: "reduce", colorScheme: "light" });
  await prefer(page, "ar");
  await signIn(page, "/#/usage");
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  await expect(page.getByRole("heading", { level: 1, name: say("ar", "usage.title") })).toBeVisible();
  const cards = page.locator(".usage-card");
  await expect(cards).toHaveCount(3);
  await expect(cards.nth(0).locator(".usage-card-label")).toHaveText(say("ar", "usage.headline.cost"));
  await expect(cards.nth(0).locator(".usage-card-note")).toHaveText(say("ar", "usage.estimate"));
  await expect(cards.nth(0).locator(".usage-card-value bdi[dir=ltr]").first()).toBeVisible(); // money stays LTR
  const chart = page.locator(".usage-chart").first();
  await chart.getByRole("button", { name: say("ar", "usage.show_table") }).click();
  await expect(chart.locator("table")).toBeVisible();
  if (layoutOf(page) === "phone") {
    expect(await page.locator("ul.usage-conv-list > li").count()).toBeGreaterThan(1);
  }
  await noOverflow(page);
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    await axeClean(page);
  }
  // studio's status bar in Arabic: the cost fact keeps its label, the figure an LTR island in the
  // locale's own digits.
  await page.goto("/#/p/harbour/t/studio");
  // The facts unfold under the session strip, or on a phone open as its sheet (010 FR-006).
  const phone = info.project.name === "phone-390";
  await page.locator(".statusbar-fold > .status-fold").click();
  const bar = page.locator(phone ? "dialog.statusbar-sheet" : ".session-panel");
  const cost = bar.locator(".statusbar-facts > div", { has: page.locator("dt", { hasText: say("ar", "usage.estimate") }) });
  await expect(cost.locator("dd bdi[dir=ltr]").first()).toHaveText(/\S/);
  await expect(bar.getByRole("meter", { name: say("ar", "usage.context") })).toHaveAttribute("aria-valuenow", "61");
  await noOverflow(page);
});

// 004 F5 (T212): an Arabic sentence in a reply reads right to left in its own paragraph, its
// command a left-to-right island; the thread with Markdown, chips and an open viewer is axe AA
// clean in Arabic at 390, 1024 and 1440, light and dark.
test("004 F5: Arabic in a reply reads right to left with its code left to right; axe clean in Arabic", async ({ page }, info) => {
  await prefer(page, "ar");
  await signIn(page, "/#/p/harbour/t/studio");
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  const asked = `F5 ${info.project.name} ${Date.now()}`;
  await compose(page, "studio", asked);
  const reply = page.locator("[role=log] .message-agent").last();
  await expect(reply).toContainText(asked, { timeout: 15_000 });
  await settled(page, "studio");
  const para = reply.locator(".markdown p", { hasText: "هذه جملة تجريبية" });
  await expect(para).toHaveAttribute("dir", "auto");
  expect(await para.evaluate((el) => getComputedStyle(el).direction)).toBe("rtl");
  const code = para.locator("code");
  await expect(code).toHaveText("uv run pytest");
  expect(await code.evaluate((el) => getComputedStyle(el).direction)).toBe("ltr");
  // The English opening line keeps its own direction inside the Arabic page.
  const opening = reply.locator(".markdown p").first();
  expect(await opening.evaluate((el) => getComputedStyle(el).direction)).toBe("ltr");
  await expect(reply.locator("ul.file-chips bdi[dir=ltr]").first()).toHaveText("promo.png");
  await noOverflow(page);
  if (!["phone-390", "tablet", "desktop"].includes(info.project.name)) return;
  await reply.locator("button.file-chip").first().click();
  await expect(page.locator(".file-viewer img.file-media")).toBeVisible();
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ reducedMotion: "reduce", colorScheme: scheme });
    await axeClean(page);
  }
});
