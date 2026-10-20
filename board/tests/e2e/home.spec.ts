// Several projects, one board (002 US3, T059; FR-020 to FR-024). The demo runs two projects:
// "harbour" (six members and the lead) and "atlas" (mobile, waiting on you; backend, idle).
// Counts can move during a run (opening a finished turn reviews it), so the board is compared with
// the service's own summary, never with a number written here. Starting and stopping a project
// changes it for good: that runs once, last, in zz-actions.spec.ts.
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { iso } from "./demo";

const PASSWORD = "demo-password-123"; // test-only, from tests/fixtures/board_demo.py

async function prefer(page: Page, locale: string) {
  await page.goto("/");
  const r = await page.request.post("/api/v1/auth/login", { data: { username: "owner", password: PASSWORD } });
  const { csrf } = (await r.json()) as { csrf: string };
  await page.request.patch("/api/v1/me", { data: { locale, theme: "system" }, headers: { "x-rubban-csrf": csrf } });
  await page.request.post("/api/v1/auth/logout", { headers: { "x-rubban-csrf": csrf } });
}

async function signIn(page: Page, path = "/") {
  await page.goto(path);
  await page.getByLabel("Username").fill("owner");
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.locator("header.header")).toBeVisible();
}

type Summary = { project: string; state: string; needs_you: number; needs_you_items: { name: string }[] };
async function summaries(page: Page): Promise<Summary[]> {
  const r = await page.request.get("/api/v1/projects");
  return ((await r.json()) as { projects: Summary[] }).projects;
}

async function noOverflow(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
}

async function axeClean(page: Page) {
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
  expect(results.violations, JSON.stringify(results.violations.map((v) => [v.id, v.nodes[0]?.target]))).toEqual([]);
}

const card = (page: Page, project: string) => page.locator("li.project-card", { has: page.locator(`#project-${project}`) });
const agentNames = (page: Page) =>
  page.getByRole("navigation").locator("section", { has: page.locator("#agents-heading") }).locator(".thread-row-name");

test.beforeEach(async ({ page }) => {
  await prefer(page, "en");
});

for (const [locale, w] of [
  ["en", { home: "Projects", running: "Running", needs: "Needs you", stop: "Stop project", cancel: "Cancel",
    confirmStop: `Stop every session of ${iso("atlas")}? Their records stay.`, waiting: "Waiting on me", one: `${iso("1")} needs you` }],
  ["ar", { home: "المشاريع", running: "يعمل", needs: "بانتظارك", stop: "أوقف المشروع", cancel: "إلغاء",
    confirmStop: `أتريد إيقاف كل جلسات ${iso("atlas")}؟ تبقى سجلّاتها.`, waiting: "بانتظاري", one: "جلسة واحدة بانتظارك" }],
] as const) {
  test(`${locale}: Home shows every project and what needs you across them (FR-020, FR-022)`, async ({ page }) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    await prefer(page, locale);
    await signIn(page);
    await expect(page.getByRole("heading", { level: 1, name: w.home })).toBeVisible();
    const truth = await summaries(page);
    expect(truth.map((s) => s.project).sort()).toEqual(["atlas", "harbour"]);
    for (const s of truth) {
      const c = card(page, s.project);
      await expect(c.locator(".status")).toContainText(w.running); // the word, with its shape
      await expect(c.locator(".status svg")).toBeAttached();
      await expect(c.locator(".pill-attention")).toHaveCount(s.needs_you > 0 ? 1 : 0);
    }
    await expect(card(page, "atlas").locator(".pill-attention")).toHaveText(w.one);
    // The combined list: atlas's mobile is there while the feed shows harbour.
    const needs = page.locator("section.home-needs");
    await expect(needs.locator("h2")).toHaveText(w.needs);
    const mobile = needs.locator("a.thread-row", { has: page.locator("bdi", { hasText: /^mobile$/ }) });
    await expect(mobile).toContainText(w.waiting);
    await expect(mobile).toContainText("atlas");
    await expect(needs.locator("a.thread-row")).toHaveCount(truth.reduce((n, s) => n + s.needs_you_items.length, 0));
    // Stopping asks first; declining changes nothing.
    await card(page, "atlas").getByRole("button", { name: w.stop }).click();
    await expect(card(page, "atlas").getByText(w.confirmStop)).toBeVisible();
    await noOverflow(page);
    await axeClean(page);
    await card(page, "atlas").getByRole("button", { name: w.cancel }).click();
    expect((await summaries(page)).find((s) => s.project === "atlas")?.state).toBe("running");
    // A needs-you item opens its thread in its own project.
    await mobile.click();
    await expect(page).toHaveURL(/#\/p\/atlas\/t\/mobile$/);
    await expect(page.getByRole("heading", { level: 1, name: "mobile" })).toBeVisible();
    await noOverflow(page);
    await axeClean(page);
  });
}

test("the switcher names the project and counts what needs you elsewhere; switching shows only that project (FR-021)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/app");
  const atlas = (await summaries(page)).find((s) => s.project === "atlas");
  expect(atlas?.needs_you).toBe(1);
  const switcher = page.getByRole("button", { name: /^Project: ⁨harbour⁩\. / });
  await expect(switcher).toHaveAccessibleName(
    `Project: ${iso("harbour")}. ${iso("1")} session needs you outside this project. Switch project`,
  );
  await expect(switcher.locator(".switcher-badge")).toHaveText("1");
  await switcher.click();
  await page.getByRole("link", { name: /atlas/ }).click();
  await expect(page).toHaveURL(/#\/p\/atlas$/);
  if ((page.viewportSize()?.width ?? 0) >= 640) await expect(page.locator(".thread-title")).toBeVisible(); // the room beside it
  await expect(agentNames(page)).toHaveText(["mobile", "backend"]); // atlas's, and nothing of harbour's
  await expect(page.getByRole("button", { name: /^Project: ⁨atlas⁩\. / })).toBeVisible();
  await page.goto("/#/p/harbour");
  await expect(agentNames(page)).toHaveText(["app", "site", "infra", "studio", "docs", "billing"]);
  // Home and the header count by one rule: they say the same for the project being viewed.
  const header = page.locator("header .pill-attention .pill-text");
  await page.goto("/#/");
  await expect(page.locator("li.project-card", { has: page.locator("#project-harbour") }).locator(".pill-attention")).toHaveText(
    (await header.textContent()) ?? "",
  );
});

test("addresses from before projects land in the project being viewed (T058)", async ({ page }) => {
  await signIn(page, "/#/t/app");
  await expect(page).toHaveURL(/#\/p\/harbour\/t\/app$/);
  await expect(page.getByRole("heading", { level: 1, name: "app" })).toBeVisible();
  await page.goto("/#/history/app");
  await expect(page).toHaveURL(/#\/p\/harbour\/history\/app$/);
  await page.goto("/#/p/nowhere");
  await expect(page.getByText("There is no project with this name.")).toBeVisible();
});

test("phones stack Home → project → list → conversation, and back (T058)", async ({ page }) => {
  test.skip((page.viewportSize()?.width ?? 0) >= 640, "the stacked layout is the phone layout");
  await signIn(page);
  await card(page, "atlas").getByRole("link", { name: "atlas" }).click();
  await expect(page).toHaveURL(/#\/p\/atlas$/);
  await expect(page.getByRole("main")).toBeHidden(); // the list stands alone
  await page.getByRole("navigation").locator("a.thread-row", { hasText: "backend" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "backend" })).toBeVisible();
  await expect(page.getByRole("navigation")).toBeHidden();
  await page.locator("main .back-link").click();
  await expect(page).toHaveURL(/#\/p\/atlas$/);
  await page.getByRole("navigation").getByRole("link", { name: "Projects" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Projects" })).toBeVisible();
  await noOverflow(page);
});

// 002 US7 (T087; FR-060, FR-061). The demo (board_demo.py "002 US7" block) puts atlas in the
// space "Client work" and leaves harbour in none: shown last, as "No space", never hidden.
const group = (page: Page, name: string) =>
  page.locator("section.space-group", { has: page.getByRole("heading", { level: 2, name: new RegExp(`^${name}`) }) });

test("Home groups projects by space, no space last; the filter narrows Home, Needs you and the switcher (FR-061)", async ({ page }) => {
  await signIn(page);
  const headings = page.locator("section.space-group > h2");
  await expect(headings).toHaveCount(2);
  await expect(headings.nth(0)).toContainText("Client work");
  await expect(headings.nth(1)).toContainText("No space");
  await expect(group(page, "Client work").locator("#project-atlas")).toBeVisible();
  await expect(group(page, "No space").locator("#project-harbour")).toBeVisible();
  await expect(group(page, "Client work").locator("h2 .pill-attention")).toContainText("needs you"); // atlas's own count
  await noOverflow(page);
  await axeClean(page);
  // One space: harbour leaves Home and Needs you; the switcher says what it shows, with a way back.
  await page.getByRole("combobox", { name: /^Space/ }).selectOption({ label: "Client work" });
  await expect(page.locator("#project-harbour")).toHaveCount(0);
  await expect(page.locator(".home-needs .thread-row-age bdi")).toHaveText(Array(await page.locator(".home-needs .thread-row").count()).fill("atlas"));
  await page.goto("/#/p/atlas");
  await page.getByRole("button", { name: /^Project: / }).click();
  await expect(page.getByRole("link", { name: /harbour/ })).toHaveCount(0);
  await page.getByRole("button", { name: /Showing .*Client work.* only: show every space/ }).click(); // the list stays open
  await expect(page.getByRole("link", { name: /harbour/ })).toBeVisible();
  await expect(page.locator(".switcher-group-title")).toHaveText(["Client work", "No space"]);
});

test("Arabic at every width: space groups and the filter, right to left, axe clean", async ({ page }) => {
  await prefer(page, "ar");
  await page.goto("/");
  await page.getByLabel(/Username|اسم المستخدم/).fill("owner");
  await page.getByLabel(/Password|كلمة المرور/).fill(PASSWORD);
  await page.locator("form button[type=submit]").click();
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  const headings = page.locator("section.space-group > h2");
  await expect(headings.nth(0)).toContainText("Client work"); // the space's own title, as written
  await expect(headings.nth(1)).toContainText("بلا مساحة");
  await expect(page.getByRole("combobox", { name: /^المساحة/ })).toBeVisible();
  await noOverflow(page);
  await axeClean(page);
});

test("the owner manages spaces: create, assign, rename, order, delete keeps the project (FR-060)", async ({ page }, info) => {
  await signIn(page);
  await page.getByRole("link", { name: "Manage spaces" }).click();
  await expect(page).toHaveURL(/#\/spaces$/);
  await expect(page.getByRole("heading", { level: 1, name: "Spaces" })).toBeVisible();
  const slug = `personal-${info.project.name}`; // its own per width, so runs never collide
  const create = page.getByRole("form", { name: "New space" });
  await create.getByLabel("Title").fill("شخصي");
  await create.getByLabel("Short name").fill(slug);
  await create.getByRole("button", { name: "Create the space" }).click();
  const space = page.locator("section.space-item", { has: page.locator("bdi", { hasText: new RegExp(`^${slug}$`) }) });
  await expect(space.getByRole("heading", { level: 2 })).toHaveText("شخصي");
  // harbour into it: Home groups it there.
  await space.getByRole("checkbox", { name: "harbour" }).click(); // ticked once the service says so
  await expect(space.getByRole("checkbox", { name: "harbour" })).toBeChecked();
  await expect(page.getByRole("region", { name: "No space" }).getByText("harbour")).toHaveCount(0);
  // Renamed and moved up, each read back from the service.
  await space.getByLabel("Title").fill("Personal");
  await space.getByRole("button", { name: "Save the title" }).click();
  await expect(space.getByRole("heading", { level: 2 })).toHaveText("Personal");
  await space.getByRole("button", { name: `Move ${iso("Personal")} up` }).click();
  await expect(page.locator("section.space-item").first().getByRole("heading", { level: 2 })).toHaveText("Personal");
  await noOverflow(page);
  await axeClean(page);
  await page.goto("/#/");
  await expect(group(page, "Personal").locator("#project-harbour")).toBeVisible();
  // Deleted after asking, and saying the project stays: harbour is back in No space.
  await page.goto("/#/spaces");
  await space.getByRole("button", { name: "Delete the space" }).click();
  await expect(space).toContainText("Its projects are kept: they move to No space.");
  await space.getByRole("button", { name: "Delete the space" }).click();
  await expect(space).toHaveCount(0);
  await page.goto("/#/");
  await expect(group(page, "No space").locator("#project-harbour")).toBeVisible();
  expect((await summaries(page)).map((s) => s.project).sort()).toEqual(["atlas", "harbour"]);
});
