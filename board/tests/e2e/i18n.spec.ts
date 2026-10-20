// Multilingual and RTL end to end (T076; FR-052, FR-070 to FR-073, SC-010; quickstart V10, V14).
import { spawn, type ChildProcess } from "node:child_process";
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import { expect, test, type Page } from "@playwright/test";

import { iso, paneText, PYTHON } from "./demo";

const PASSWORD = "demo-password-123"; // test-only, from tests/fixtures/board_demo.py
const REPO = fileURLToPath(new URL("../../..", import.meta.url));

async function signIn(page: Page, base = "", path = "/#/p/harbour") {
  await page.goto(`${base}${path}`);
  await page.getByLabel("Username").fill("owner");
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.locator("header.header")).toBeVisible();
}

async function useLanguage(page: Page, code: string) {
  await page.getByRole("button", { name: /Account and settings|الحساب والإعدادات/ }).click();
  await page.locator("#lang").selectOption(code);
  await page.keyboard.press("Escape");
  await expect(page.locator("html")).toHaveAttribute("lang", code);
}

test.beforeEach(async ({ page }) => {
  await page.goto("/");
  const r = await page.request.post("/api/v1/auth/login", { data: { username: "owner", password: PASSWORD } });
  const { csrf } = (await r.json()) as { csrf: string };
  await page.request.patch("/api/v1/me", { data: { locale: "en", theme: "system" }, headers: { "x-rubban-csrf": csrf } });
  await page.request.post("/api/v1/auth/logout", { headers: { "x-rubban-csrf": csrf } });
});

test("Arabic mirrors the layout; English does not", async ({ page }) => {
  await signIn(page);
  const box = async (sel: string) => {
    const b = await page.locator(sel).first().boundingBox();
    if (!b) throw new Error(`not laid out: ${sel}`);
    return b;
  };
  // In a list row the state glyph comes first in reading order: left in LTR, right in RTL.
  const glyphLeftOfName = async () => (await box("a.thread-row .status svg")).x < (await box("a.thread-row .thread-row-name")).x;
  expect(await glyphLeftOfName()).toBe(true);
  const listFirst = (page.viewportSize()?.width ?? 0) >= 640; // below that, one screen at a time
  if (listFirst) expect((await box("nav.threads")).x).toBeLessThan((await box("main.main")).x);
  await useLanguage(page, "ar");
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  expect(await glyphLeftOfName()).toBe(false);
  if (listFirst) expect((await box("nav.threads")).x).toBeGreaterThan((await box("main.main")).x); // list at the start edge
  // Names stay left-to-right islands inside the Arabic layout.
  await expect(page.locator("a.thread-row bdi[dir='ltr']").first()).toBeVisible();
  // Your own messages sit at the reading end: the left edge in Arabic.
  if (listFirst) {
    await page.goto("/#/p/harbour/t/room");
    const log = await box("[role=log]");
    const mine = await box(".message-mine");
    expect(mine.x - log.x).toBeLessThan(log.x + log.width - (mine.x + mine.width));
  }
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
});

test("Arabic typed in a conversation reaches the session unchanged (V10)", async ({ page }, info) => {
  await signIn(page, "", "/#/p/harbour/t/studio");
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
    await signIn(page, base);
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
  await signIn(page, "", "/#/p/harbour/t/site");
  await useLanguage(page, "ar");
  // The action card's one sentence: session and tool names each in their own isolate.
  const title = page.locator("#action-title");
  await expect(title).toContainText(iso("site"));
  await expect(title).toContainText(iso("Bash"));
  await page.goto("/#/p/harbour/t/app");
  await expect(page.locator("textarea.message-box")).toHaveAttribute("placeholder", new RegExp(iso("app")));
});

test("the back arrow is mirrored once, by the text itself (akhiq T090 cycle 5)", async ({ page }) => {
  await signIn(page, "", "/#/users"); // the Users page shows its Back link at every width
  await useLanguage(page, "ar");
  // "‹" is bidi-mirrored: right-to-left text already turns it around, so CSS must not flip it
  // a second time; the "opens elsewhere" arrow is not mirrored, so CSS does flip that one.
  const arrow = page.locator("main .back-link span[aria-hidden]").first();
  await expect(arrow).toBeVisible();
  await expect(arrow).toHaveCSS("transform", "none");
  await expect(arrow).toHaveText("\u2039");
});
