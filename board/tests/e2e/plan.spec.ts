// Plan first, then build, end to end (002 US5, T078; FR-040 to FR-045). The demo
// (tests/fixtures/board_demo.py, "002 US5" block) seeds: docs' running session reported plan mode
// 45 s ago; the lead's stopped plan conversation "Checkout redesign plan" with a plan reply and a
// captured plan document "checkout-redesign.md"; app's plan conversation "Checkout redesign: app",
// linked to it, whose plan is in its reply only. Arabic at every width, axe AA clean. Marking
// reviewed and starting implementation change shared state, so they run once (desktop), last.
/// <reference types="node" />
import { readFileSync } from "node:fs";

import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { iso, paneText } from "./demo";

const PASSWORD = "demo-password-123"; // test-only, from tests/fixtures/board_demo.py
const catalogue = (code: string) =>
  JSON.parse(readFileSync(new URL(`../../../i18n/${code}/board.json`, import.meta.url), "utf-8")) as {
    plan: { title: string; document: { label: string; none_member: string }; implement: { open: string } };
    new: { open: string; mode_plan: string; with_legend: string };
  };

async function prefer(page: Page, locale: string) {
  await page.goto("/");
  const r = await page.request.post("/api/v1/auth/login", { data: { username: "owner", password: PASSWORD } });
  const { csrf } = (await r.json()) as { csrf: string };
  await page.request.patch("/api/v1/me", { data: { locale, theme: "system" }, headers: { "x-rubban-csrf": csrf } });
  await page.request.post("/api/v1/auth/logout", { headers: { "x-rubban-csrf": csrf } });
}

async function signIn(page: Page, path: string) {
  await page.goto(path);
  await page.getByLabel(/Username|اسم المستخدم/).fill("owner");
  await page.getByLabel(/Password|كلمة المرور/).fill(PASSWORD);
  await page.locator("form button[type=submit]").click();
  await expect(page.locator("header.header")).toBeVisible();
}

type Item = { id: string; title: string; running: boolean };
async function conversationId(page: Page, query: string, pick: (i: Item) => boolean): Promise<string> {
  const r = await page.request.get(`/api/v1/projects/harbour/conversations?${query}`);
  const { items } = (await r.json()) as { items: Item[] };
  const found = items.find(pick);
  expect(found, query).toBeTruthy();
  return (found as Item).id;
}

async function noOverflow(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
}

async function axeClean(page: Page) {
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
  expect(results.violations, JSON.stringify(results.violations.map((v) => [v.id, v.nodes[0]?.target]))).toEqual([]);
}

test.beforeEach(async ({ page }) => {
  await prefer(page, "en");
});

test("the mode badge shows the mode the session reported, with source and age (FR-040)", async ({ page }) => {
  await signIn(page, "/#/p/harbour");
  const docs = await conversationId(page, "member=docs", (i) => i.running);
  await page.goto(`/#/c/${docs}`);
  const badge = page.locator(".conversation-sub .mode-badge");
  await expect(badge).toContainText("Plan mode"); // a word, beside its shape
  await expect(badge.locator("svg")).toHaveCount(1);
  await expect(badge).toContainText(/Claude Code\u2069, \u2068\d+ (second|minute)s? ago/); // where and how old
  // A running session that reported no mode says so; nothing is assumed from how it started.
  const studio = await conversationId(page, "member=studio", (i) => i.running);
  await page.goto(`/#/c/${studio}`);
  await expect(page.locator(".conversation-sub .mode-badge")).toHaveText("Mode not reported");
  await expect(page.locator(".plan-panel")).toHaveCount(0); // not a plan conversation
  await axeClean(page);
});

test("a lead plan shows its plan document, labelled; a member's plan is in its replies (FR-045)", async ({ page }) => {
  await signIn(page, "/#/p/harbour");
  const lead = await conversationId(page, "lead=1", (i) => i.title === "Checkout redesign plan");
  await page.goto(`/#/c/${lead}`);
  const panel = page.getByRole("region", { name: "Plan", exact: true });
  await expect(panel).toContainText("This conversation started in plan mode");
  await expect(panel).toContainText("Rubban never does either"); // approval stays in the session
  const doc = panel.getByRole("article", { name: "Plan document" });
  await expect(doc).toContainText("checkout-redesign.md");
  await expect(doc.getByRole("region", { name: "Plan text" })).toContainText("new_checkout");
  await expect(doc.locator(".plan-doc-meta bdi")).toHaveAttribute("dir", "ltr"); // a file name
  // The lead's plan reply carries the Plan label in the record.
  await expect(page.locator(".message-lead .plan-label")).toHaveText("Plan");
  await noOverflow(page);
  await axeClean(page);

  const app = await conversationId(page, "member=app", (i) => i.title === "Checkout redesign: app");
  await page.goto(`/#/c/${app}`);
  const memberPanel = page.getByRole("region", { name: "Plan", exact: true });
  await expect(memberPanel).toContainText("A member's plan is in its replies below"); // normal, no error
  await expect(memberPanel.getByRole("article")).toHaveCount(0);
  await expect(page.locator(".message-agent .plan-label")).toHaveText("Plan");
  await expect(page.locator('[role="alert"]')).toHaveCount(0);
  await axeClean(page);
});

test("Arabic at every width: the plan panel in catalogue words, nothing overflows, axe clean", async ({ page }) => {
  const ar = catalogue("ar");
  await prefer(page, "ar");
  await signIn(page, "/#/p/harbour");
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  const lead = await conversationId(page, "lead=1", (i) => i.title === "Checkout redesign plan");
  await page.goto(`/#/c/${lead}`);
  const panel = page.getByRole("region", { name: ar.plan.title, exact: true });
  await expect(panel.getByRole("article", { name: ar.plan.document.label })).toContainText("checkout-redesign.md");
  await expect(panel.getByRole("button", { name: ar.plan.implement.open })).toBeVisible();
  await noOverflow(page);
  await axeClean(page);
  const app = await conversationId(page, "member=app", (i) => i.title === "Checkout redesign: app");
  await page.goto(`/#/c/${app}`);
  await expect(page.getByRole("region", { name: ar.plan.title, exact: true })).toContainText(ar.plan.document.none_member);
  await noOverflow(page);
  await axeClean(page);
  // Starting a lead plan offers the members to plan with (FR-041); looked at, never started here.
  await page.goto("/#/p/harbour/history/room");
  await page.getByRole("button", { name: ar.new.open, exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("radio", { name: new RegExp(ar.new.mode_plan) }).check();
  const picker = dialog.getByRole("group", { name: ar.new.with_legend });
  await expect(picker.getByRole("checkbox")).toHaveCount(6);
  await noOverflow(page);
  await axeClean(page);
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
});

test("review the exact plan, then start implementation: the plan fills the box, unsent (FR-042, FR-044)", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "changes shared state: runs once");
  await signIn(page, "/#/p/harbour");
  const lead = await conversationId(page, "lead=1", (i) => i.title === "Checkout redesign plan");
  await page.goto(`/#/c/${lead}`);
  const panel = page.getByRole("region", { name: "Plan", exact: true });
  const start = panel.getByRole("button", { name: "Start implementation" });
  await expect(start).toBeDisabled(); // nothing reviewed yet
  await expect(panel).toContainText("Mark the plan reviewed to start implementing it.");

  // The reply: marked with who and when.
  const reply = page.locator(".message-lead");
  await reply.getByRole("button", { name: "Mark reviewed" }).click();
  await expect(reply.locator(".plan-reviewed")).toContainText(`Reviewed by ${iso("owner")}`);
  // The document version: its own mark.
  const doc = panel.getByRole("article", { name: "Plan document" });
  await expect(doc).toContainText("Not reviewed yet");
  await doc.getByRole("button", { name: "Mark reviewed" }).click();
  await expect(doc.locator(".plan-reviewed")).toContainText(`Reviewed by ${iso("owner")}`);
  await expect(start).toBeEnabled();

  // Start implementation for docs and studio. docs' plan conversation holds its folder: listed,
  // then stopped after one confirmation. studio's normal one is never stopped here: its start is
  // refused, reported on its own, without affecting docs.
  await start.click();
  const dialog = page.getByRole("dialog", { name: "Start implementation" });
  await dialog.getByRole("checkbox", { name: "docs" }).check();
  await dialog.getByRole("checkbox", { name: "studio" }).check();
  await dialog.getByRole("button", { name: "Continue" }).click();
  const docsRow = dialog.locator("li.plan-result", { hasText: "docs" });
  await expect(docsRow).toContainText("Its plan conversation is running in its folder");
  await expect(dialog.locator("li.plan-result", { hasText: "studio" })).toContainText("Only plan conversations are stopped here");
  await axeClean(page);
  const implemented = page.waitForResponse((r) => r.url().endsWith("/implement") && r.request().method() === "POST" && r.status() === 202);
  await dialog.getByRole("button", { name: "Stop them and start" }).click();
  const { draft, results } = (await (await implemented).json()) as { draft: string; results: { member: string; outcome: string }[] };
  expect(results).toEqual([
    expect.objectContaining({ member: "docs", outcome: "started" }),
    expect.objectContaining({ member: "studio", outcome: "start_failed", code: "folder_held" }),
  ]);
  await expect(docsRow).toContainText("Started. Its message box holds the plan, not sent.");
  const studioRow = dialog.locator("li.plan-result", { hasText: "studio" });
  await expect(studioRow).toContainText("Not started: the new conversation couldn't be started.");
  await expect(studioRow).toContainText("Another conversation is running in this folder");
  await expect(studioRow.getByRole("link", { name: "Open that conversation" })).toBeVisible();
  await expect(dialog).toContainText("Nothing was sent.");

  // The box holds the plan as the service gave it; nothing reached the session.
  await docsRow.getByRole("link", { name: "Open its message box" }).click();
  await expect(page).toHaveURL(/#\/p\/harbour\/t\/docs$/);
  const box = page.getByLabel(`Message to ${iso("docs")}`);
  await expect(box).toHaveValue(draft);
  expect(draft).toContain("checkout");
  expect(paneText("docs")).not.toContain("new_checkout");
  await expect(page.getByRole("log").getByText("new_checkout")).toHaveCount(0);
});

test("a lead plan with two members: each starts its own linked plan conversation (FR-041)", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "changes shared state: runs once");
  await signIn(page, "/#/p/harbour/history/room");
  // docs and studio need free folders: stop what runs there now (as a user would, asked first
  // elsewhere; here through the service).
  const me = (await (await page.request.get("/api/v1/me")).json()) as { csrf: string };
  for (const member of ["docs", "studio"]) {
    const id = await conversationId(page, `member=${member}`, (i) => i.running);
    const r = await page.request.post(`/api/v1/conversations/${id}/stop`, { headers: { "x-rubban-csrf": me.csrf } });
    expect(r.status(), member).toBe(202);
  }
  await page.getByRole("button", { name: "New conversation", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "New conversation with the lead" });
  await expect(dialog.getByRole("checkbox")).toHaveCount(0); // Normal: no members to name
  await dialog.getByRole("radio", { name: /Plan first/ }).check();
  await dialog.getByRole("checkbox", { name: "docs" }).check();
  await dialog.getByRole("checkbox", { name: "studio" }).check();
  const started = page.waitForResponse(
    (r) => r.url().endsWith("/projects/harbour/conversations") && r.request().method() === "POST" && r.status() === 202,
  );
  await dialog.getByRole("button", { name: "Start", exact: true }).click();
  // The lead's own conversation holds its folder: stop it (asked first) and try again.
  await dialog.getByRole("button", { name: "Stop it first" }).click({ timeout: 10_000 });
  await dialog.getByRole("button", { name: "Stop it and try again" }).click();
  const body = (await (await started).json()) as {
    conversation: { id: string };
    members: { member: string; outcome: string; conversation: string }[];
  };
  expect(body.members).toEqual([
    expect.objectContaining({ member: "docs", outcome: "started" }),
    expect.objectContaining({ member: "studio", outcome: "started" }),
  ]);
  const results = dialog.getByRole("list", { name: "Members' plan conversations" });
  await expect(results.locator("li", { hasText: "Its plan conversation started." })).toHaveCount(2);
  await axeClean(page);
  const docsPlan = body.members[0]?.conversation ?? "";
  await expect(results.locator("li", { hasText: "docs" }).getByRole("link", { name: "Open its conversation" })).toHaveAttribute(
    "href",
    `#/c/${docsPlan}`,
  );
  // Each member's conversation is a plan conversation linked back to the lead's.
  await results.locator("li", { hasText: "docs" }).getByRole("link", { name: "Open its conversation" }).click();
  await expect(page).toHaveURL(new RegExp(`#/c/${docsPlan}$`));
  await expect(page.getByRole("region", { name: "Plan", exact: true })).toBeVisible();
  const back = page.getByRole("link", { name: "Part of the lead's plan conversation: open it" });
  await expect(back).toHaveAttribute("href", `#/c/${body.conversation.id}`);
  const r = await page.request.get(`/api/v1/conversations/${docsPlan}`);
  const { conversation } = (await r.json()) as { conversation: { origin: string; origin_id: string; start_mode: string } };
  expect(conversation).toMatchObject({ origin: "plan_member", origin_id: body.conversation.id, start_mode: "plan" });
});
