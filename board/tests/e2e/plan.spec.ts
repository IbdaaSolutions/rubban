// Plan first, then build, end to end (002 US5, T078; FR-040 to FR-045). The demo
// (tests/fixtures/board_demo.py, "002 US5" block) seeds: billing's running session reported plan
// mode 45 s ago (docs' until 005 stopped docs); the lead's stopped plan conversation "Checkout
// redesign plan" with a plan reply and a captured plan document "checkout-redesign.md"; app's plan
// conversation "Checkout redesign: app", linked to it, whose plan is in its reply only. Arabic at
// every width, axe AA clean. Marking reviewed and starting implementation change shared state, so
// they run once, last, in zz-actions.spec.ts.
/// <reference types="node" />
import { readFileSync } from "node:fs";

import { expect, test, type Page } from "@playwright/test";

import { axeClean, noOverflow, prefer, signIn } from "./demo";

const catalogue = (code: string) =>
  JSON.parse(readFileSync(new URL(`../../../i18n/${code}/board.json`, import.meta.url), "utf-8")) as {
    plan: { title: string; document: { label: string; none_member: string }; implement: { open: string } };
    new: { open: string; mode_plan: string; with_legend: string };
  };

type Item = { id: string; title: string; running: boolean };
async function conversationId(page: Page, query: string, pick: (i: Item) => boolean): Promise<string> {
  const r = await page.request.get(`/api/v1/projects/harbour/conversations?${query}`);
  const { items } = (await r.json()) as { items: Item[] };
  const found = items.find(pick);
  expect(found, query).toBeTruthy();
  return (found as Item).id;
}

test.beforeEach(async ({ page }) => {
  await prefer(page, "en");
});

test("the mode badge shows the mode the session reported, with source and age (FR-040)", async ({ page }) => {
  await signIn(page, "/#/p/harbour");
  const billing = await conversationId(page, "member=billing", (i) => i.running);
  await page.goto(`/#/c/${billing}`);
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
  await page.getByRole("main").getByRole("button", { name: ar.new.open, exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("radio", { name: new RegExp(ar.new.mode_plan) }).check();
  const picker = dialog.getByRole("group", { name: ar.new.with_legend });
  await expect(picker.getByRole("checkbox")).toHaveCount(6);
  await noOverflow(page);
  await axeClean(page);
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
});

// Marking reviewed and starting implementation change shared state for good: they run once, last,
// in zz-actions.spec.ts (after the failed-turn resend there, which needs billing as seeded).
