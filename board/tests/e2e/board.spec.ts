import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { hook } from "./demo";

const PASSWORD = "demo-password-123"; // test-only, from tests/fixtures/board_demo.py

async function signIn(page: Page, user = "owner") {
  await page.goto("/");
  await page.getByLabel("Username").fill(user);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Rubban", level: 1 })).toBeVisible();
}

async function useLanguage(page: Page, code: string) {
  await page.locator("#lang").selectOption(code);
  await expect(page.locator("html")).toHaveAttribute("lang", code);
}

test.beforeEach(async ({ page }) => {
  await page.goto("/");
  // Start every test in English for the owner (preferences persist between tests).
  const r = await page.request.post("/api/v1/auth/login", { data: { username: "owner", password: PASSWORD } });
  const { csrf } = (await r.json()) as { csrf: string };
  await page.request.patch("/api/v1/me", { data: { locale: "en", theme: "system" }, headers: { "x-rubban-csrf": csrf } });
  await page.request.post("/api/v1/auth/logout", { headers: { "x-rubban-csrf": csrf } });
});

test("signed out: every lane hidden behind sign-in", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
  const r = await page.request.get("/api/v1/cards");
  expect(r.status()).toBe(401);
});

test("six lanes, each state as text and icon, with source and age", async ({ page }) => {
  await signIn(page);
  for (const lane of ["Waiting on me", "Ready to review", "Working", "Idle", "Unknown", "Offline"]) {
    await expect(page.getByRole("heading", { name: new RegExp(`^${lane}`), level: 2 })).toBeVisible();
  }
  const site = page.locator("li.card", { hasText: "site" });
  await expect(site).toHaveAttribute("data-lane", "waiting_on_me");
  await expect(site.locator(".badge")).toContainText("Waiting on me"); // text, not colour alone
  await expect(site.locator(".badge svg")).toBeVisible();
  const observed = site.locator(".card-observed");
  await expect(observed).toBeVisible(); // shown, not just present in the DOM
  await expect(observed).toContainText(/Claude Code \(\w+\)/); // where the state came from
  await expect(observed).toContainText(/ago/); // and how old it is
  await expect(page.locator("li.card", { hasText: "infra" })).toContainText("Started by a message");
  await expect(site).toContainText("Messages from other sessions: not known"); // never guessed (FR-031)
  await expect(page.getByText("No lead session is running")).toHaveCount(0); // the demo has a lead
});

test("ready to review clears only for the user who marked it seen", async ({ page, browser }, info) => {
  // Two fresh viewers per run (the owner adds them through the API), so runs never share state.
  const a = `viewer-a-${info.project.name}`;
  const b = `viewer-b-${info.project.name}`;
  const r = await page.request.post("/api/v1/auth/login", { data: { username: "owner", password: PASSWORD } });
  const { csrf } = (await r.json()) as { csrf: string };
  for (const u of [a, b]) {
    await page.request.post("/api/v1/users", { data: { username: u, password: PASSWORD }, headers: { "x-rubban-csrf": csrf } });
  }
  await page.request.post("/api/v1/auth/logout", { headers: { "x-rubban-csrf": csrf } });

  await signIn(page, a);
  const infra = () => page.locator("li.card", { hasText: "infra" });
  await expect(infra()).toHaveAttribute("data-lane", "ready_to_review");
  await infra().getByRole("button", { name: "Mark as seen" }).click();
  await expect(infra()).toHaveAttribute("data-lane", "idle"); // pushed live over WebSocket

  const other = await browser.newPage();
  await signIn(other, b);
  await expect(other.locator("li.card", { hasText: "infra" })).toHaveAttribute("data-lane", "ready_to_review");
  await other.close();
});

test("no accessibility violations (WCAG 2.1 AA), light and dark", async ({ page }) => {
  await signIn(page);
  for (const theme of ["light", "dark"]) {
    await page.locator("#theme").selectOption(theme);
    const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
    expect(results.violations, JSON.stringify(results.violations.map((v) => v.id))).toEqual([]);
  }
});

test("no horizontal scroll at this width", async ({ page }) => {
  await signIn(page);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
});

test("Arabic: right-to-left, no English UI text, names stay left-to-right", async ({ page }) => {
  await signIn(page);
  await useLanguage(page, "ar");
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  await expect(page.getByRole("heading", { name: "ربّان", level: 1 })).toBeVisible();
  // Every visible English UI phrase from the English catalogue is gone.
  const en = (await (await page.request.get("/i18n/en/board.json")).json()) as Record<string, unknown>;
  const phrases: string[] = [];
  const walk = (o: unknown) => {
    if (typeof o === "string") {
      if (/[A-Za-z]{4,}/.test(o) && !o.includes("{{") && !/Claude|Rubban/.test(o)) phrases.push(o);
    } else if (o && typeof o === "object") Object.values(o).forEach(walk);
  };
  walk(en);
  const text = await page.locator("body").innerText();
  for (const p of phrases) expect(text, p).not.toContain(p);
  // Session names are isolated left-to-right islands.
  await expect(page.locator("li.card bdi[dir='ltr']").first()).toBeVisible();
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
  expect(results.violations.map((v) => v.id)).toEqual([]);
});

test("live: a session's lane follows its hooks (permission, approve, working)", async ({ page }) => {
  await signIn(page);
  const site = () => page.locator("li.card", { hasText: "site" });
  await expect(site()).toHaveAttribute("data-lane", "waiting_on_me");
  // Approving the dialog makes Claude Code run the tool: PreToolUse arrives through rub-hook.
  hook("site", { hook_event_name: "PreToolUse", prompt_id: "p2", tool_name: "Bash" });
  // SC-005: the board reflects a hook-reported change within 2 seconds.
  await expect(site()).toHaveAttribute("data-lane", "working", { timeout: 2000 }); // live feed
  hook("site", { hook_event_name: "PermissionRequest", prompt_id: "p2", tool_name: "Bash" });
  await expect(site()).toHaveAttribute("data-lane", "waiting_on_me"); // back for the next run
});

test("sign out from the board closes the live view", async ({ page }) => {
  await signIn(page);
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
  expect((await page.request.get("/api/v1/me")).status()).toBe(401);
});

test("system theme follows the device setting", async ({ page }) => {
  await signIn(page); // beforeEach left the owner on theme "system"
  const bg = () => page.evaluate(() => getComputedStyle(document.body).backgroundColor);
  await page.emulateMedia({ colorScheme: "dark" });
  await expect.poll(bg).toBe("rgb(14, 26, 36)"); // --bg, dark
  await page.emulateMedia({ colorScheme: "light" });
  await expect.poll(bg).toBe("rgb(238, 243, 244)"); // --bg, light
});

test("composer: offered only when the session can take text; sends and confirms", async ({ page }) => {
  await signIn(page);
  const write = { name: "Write to this session" };
  await expect(page.locator("li.card", { hasText: "site" }).getByRole("button", write)).toHaveCount(0); // waiting on me
  await expect(page.locator("li.card", { hasText: "app" }).getByRole("button", write)).toHaveCount(0); // working
  const studio = page.locator("li.card", { hasText: "studio" });
  await studio.getByRole("button", write).click();
  await studio.getByLabel("Write to this session").fill("hello from the e2e test");
  await studio.getByRole("button", { name: "Send" }).click();
  await expect(studio.getByRole("status")).toHaveText("Sent to the session.");
  await expect(studio.getByRole("button", write)).toBeVisible(); // closed again, ready for more
});

test("removing a user asks first", async ({ page }, info) => {
  const name = `remove-me-${info.project.name}`;
  const r = await page.request.post("/api/v1/auth/login", { data: { username: "owner", password: PASSWORD } });
  const { csrf } = (await r.json()) as { csrf: string };
  await page.request.post("/api/v1/users", { data: { username: name, password: PASSWORD }, headers: { "x-rubban-csrf": csrf } });
  await page.request.post("/api/v1/auth/logout", { headers: { "x-rubban-csrf": csrf } });
  await signIn(page);
  await page.getByRole("button", { name: "Users" }).click();
  const row = page.getByRole("row", { name: new RegExp(name) });
  await row.getByRole("button", { name: "Remove" }).click();
  await expect(row).toContainText(`Remove ${name}?`); // nothing removed yet
  await row.getByRole("button", { name: "Cancel" }).click();
  await row.getByRole("button", { name: "Remove" }).click();
  await row.getByRole("button", { name: "Remove" }).click(); // confirm
  await expect(page.getByRole("status")).toHaveText(`${name} was removed.`);
  await expect(page.getByRole("row", { name: new RegExp(name) })).toHaveCount(0);
});

test("room: chat with the lead, mentions, and the lead's reply in the thread", async ({ page }) => {
  await signIn(page);
  const room = page.getByRole("region", { name: "Room" });
  await expect(room).toBeVisible();
  await expect(room).toContainText("Lead:");
  await expect(page.locator("li.card", { hasText: /^lead/ })).toHaveCount(0); // not a lane card
  await room.getByRole("button", { name: "@app" }).click();
  await room.getByRole("button", { name: "@site" }).click();
  await expect(room.getByRole("button", { name: "@app" })).toHaveAttribute("aria-pressed", "true");
  await room.getByRole("button", { name: "Everyone" }).click(); // everyone replaces single mentions
  await expect(room.getByRole("button", { name: "@app" })).toHaveAttribute("aria-pressed", "false");
  await room.getByRole("button", { name: "Everyone" }).click();
  await room.getByRole("button", { name: "@infra" }).click();
  const question = `what changes for the pricing page? (${Date.now()})`;
  await room.getByLabel("Message to the lead").fill(question);
  await room.getByRole("button", { name: "Send to the lead" }).click();
  const thread = room.getByRole("list", { name: "Conversation with the lead" });
  const mine = thread.locator(".room-user", { hasText: question });
  await expect(mine).toHaveCount(1); // shown once
  await expect(mine).toContainText("@infra");
  // The demo lead answers through the real rub-hook path (UserPromptSubmit, then Stop).
  await expect(thread.locator(".room-lead").last()).toContainText("would now ask infra", { timeout: 10_000 });
  await expect(room.getByRole("button", { name: "@infra" })).toHaveAttribute("aria-pressed", "false"); // reset
});
