// Several projects, one board (002 US3, T059; FR-020 to FR-024). The demo runs two projects:
// "harbour" (six members and the lead) and "atlas" (mobile, waiting on you; backend, idle).
// Counts can move during a run (opening a finished turn reviews it), so the board is compared with
// the service's own summary, never with a number written here. Starting and stopping a project
// changes it for good: that runs once, last, in zz-actions.spec.ts.
import { expect, test, type Page } from "@playwright/test";

import { axeClean, EMPTY_URL, freshProject, HAS_TMUX, iso, layoutOf, noOverflow, PASSWORD, prefer, say, sayCount, signIn } from "./demo";

type Item = { name: string; card: string; lane: string; observed_at: string | null };
type Summary = { project: string; state: string; needs_you: number; needs_you_items: Item[] };
async function summaries(page: Page): Promise<Summary[]> {
  const r = await page.request.get("/api/v1/projects");
  return ((await r.json()) as { projects: Summary[] }).projects;
}

const card = (page: Page, project: string) => page.locator("li.project-card", { has: page.locator(`#project-${project}`) });
const agentNames = (page: Page) => page.locator(".deck-grid .tile-name"); // the project's deck
// Home's queue (005 US1): its Needs you section, and one item's link.
const queueNeeds = (page: Page) => page.locator(".queue section", { has: page.locator("#queue-needs") });
const queueItem = (page: Page, project: string, thread: string) =>
  queueNeeds(page).locator(`a.queue-link[data-project="${project}"][data-thread="${thread}"]`);
/** The whole queue row: its link and, beside it, its session control. */
const queueRow = (page: Page, project: string, thread: string) =>
  queueNeeds(page).locator("li.queue-item", { has: page.locator(`a.queue-link[data-project="${project}"][data-thread="${thread}"]`) });

test.beforeEach(async ({ page }) => {
  await prefer(page, "en");
});

for (const [locale, w] of [
  ["en", { home: "Projects", stop: "Stop project", cancel: "Cancel",
    confirmStop: `Stop every session of ${iso("atlas")}? Their records stay.` }],
  ["ar", { home: "المشاريع", stop: "أوقف المشروع", cancel: "إلغاء",
    confirmStop: `أتريد إيقاف كل جلسات ${iso("atlas")}؟ تبقى سجلّاتها.` }],
] as const) {
  test(`${locale}: Home shows every project and what needs you across them (FR-020, FR-022)`, async ({ page }) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    await prefer(page, locale);
    await signIn(page, "/");
    await expect(page.getByRole("heading", { level: 1, name: w.home })).toBeVisible();
    const truth = await summaries(page);
    expect(truth.map((s) => s.project).sort()).toEqual(["atlas", "harbour"]);
    for (const s of truth) {
      const c = card(page, s.project);
      await expect(c.locator(".status")).toContainText(say(locale, `home.state.${s.state}`)); // the word, with its shape
      await expect(c.locator(".status svg")).toBeAttached();
      await expect(c.locator(".pill-attention")).toHaveCount(s.needs_you > 0 ? 1 : 0);
    }
    const atlas = truth.find((s) => s.project === "atlas");
    await expect(card(page, "atlas").locator(".pill-attention")).toHaveText(sayCount(locale, "header.needs_you", atlas?.needs_you ?? 0));
    // The queue across projects (005 US1): atlas's mobile is there while the feed shows harbour.
    const needs = queueNeeds(page);
    await expect(page.locator("#queue-needs > span").first()).toHaveText(say(locale, "nav.needs_you"));
    const mobile = needs.locator("a.queue-link[data-project=atlas][data-thread=mobile]");
    await expect(mobile.locator(".queue-kind")).toHaveText(say(locale, "queue.kind.permission"));
    await expect(mobile.locator(".queue-project")).toHaveText("atlas");
    await expect(needs.locator("a.queue-link")).toHaveCount(truth.reduce((n, s) => n + s.needs_you_items.length, 0));
    // Stopping asks first; declining changes nothing.
    await card(page, "atlas").getByRole("button", { name: w.stop }).click();
    await expect(card(page, "atlas").getByText(w.confirmStop)).toBeVisible();
    await noOverflow(page);
    await axeClean(page);
    await card(page, "atlas").getByRole("button", { name: w.cancel }).click();
    expect((await summaries(page)).find((s) => s.project === "atlas")?.state).toBe("running");
    // A queue item opens in full, then its thread in its own project.
    const id = await mobile.getAttribute("data-card");
    await mobile.click();
    await expect(page).toHaveURL(new RegExp(`/-/queue/atlas/${id}$`));
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(say(locale, "action_card.wants", { name: "mobile", tool: "Bash" }));
    await expect(page.locator(".queue-detail .perm .action-command")).toHaveText('echo "demo command" > demo.txt');
    await noOverflow(page);
    await axeClean(page);
    await page.locator(".queue-detail").getByRole("link", { name: say(locale, "deck.open_thread") }).click();
    await expect(page).toHaveURL(/\/atlas\/agents\/mobile$/);
    await expect(page.getByRole("heading", { level: 1, name: "mobile" })).toBeVisible();
    await noOverflow(page);
    await axeClean(page);
  });
}

/** Where the sidebar is a drawer, open it. */
async function sidebar(page: Page): Promise<void> {
  if (layoutOf(page) === "phone") await page.locator(".sidebar-open").click();
  await expect(page.locator(".sidebar")).toBeVisible();
}

test("the sidebar lists the projects with what needs you in each; choosing one shows only that project (FR-021, FR-025)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/app");
  const atlas = (await summaries(page)).find((s) => s.project === "atlas");
  const elsewhere = atlas?.needs_you ?? 0;
  expect(elsewhere).toBeGreaterThan(0);
  await sidebar(page);
  const row = page.locator(".side-project", { hasText: "atlas" });
  await expect(row.locator(".count")).toHaveText(String(elsewhere));
  await expect(page.locator(".side-project", { hasText: "harbour" }).locator("a")).toHaveAttribute("aria-current", "page");
  await row.locator("a").click();
  await expect(page).toHaveURL(/\/atlas$/);
  await expect(page.locator(".deck-lead")).toHaveCount(0); // no lead: the agents take the page
  await expect(agentNames(page)).toHaveText(["mobile", "backend", "legacy"]); // atlas's (legacy is archived), and nothing of harbour's
  await page.goto("/#/p/harbour");
  // 010 FR-018: the deck orders by need, so compare the team, not its order.
  await expect.poll(async () => (await agentNames(page).allTextContents()).sort()).toEqual(["app", "billing", "docs", "infra", "site", "studio"]);
  // Home and the sidebar count by one rule: what Home's queue lists, every project's (010 FR-014);
  // the project card, its own.
  await page.goto("/#/");
  const total = (await summaries(page)).reduce((n, s) => n + s.needs_you, 0);
  await sidebar(page);
  await expect(page.locator("#needs-you .count")).toHaveText(String(total));
  if (layoutOf(page) === "phone") await page.keyboard.press("Escape");
  await expect(page.locator("#queue-needs .count")).toHaveText(String(total));
  const harbour = (await summaries(page)).find((s) => s.project === "harbour")?.needs_you ?? 0;
  await expect(page.locator("li.project-card", { has: page.locator("#project-harbour") }).locator(".pill-attention")).toHaveText(
    sayCount("en", "header.needs_you", harbour),
  );
});

test("addresses from before projects land in the project being viewed (T058)", async ({ page }) => {
  await signIn(page, "/#/t/app");
  await expect(page).toHaveURL(/\/harbour\/agents\/app$/);
  await expect(page.getByRole("heading", { level: 1, name: "app" })).toBeVisible();
  await page.goto("/#/history/app");
  await expect(page).toHaveURL(/\/harbour\/history\/app$/);
  await page.goto("/#/p/nowhere");
  await expect(page.getByText("There is no project with this name.")).toBeVisible();
});

test("phones stack Home → project → conversation, and back (T058)", async ({ page }) => {
  test.skip(layoutOf(page) !== "phone", "the stacked layout is the phone layout");
  await signIn(page, "/");
  await card(page, "atlas").getByRole("link", { name: "atlas" }).click();
  await expect(page).toHaveURL(/\/atlas$/);
  await expect(agentNames(page)).toHaveText(["mobile", "backend", "legacy"]); // the team stands alone
  await page.locator("li.tile", { has: page.locator("#tile-backend") }).getByRole("link", { name: "backend" }).first().click();
  await expect(page.getByRole("heading", { level: 1, name: "backend" })).toBeVisible();
  await expect(page.locator(".deck-grid")).toHaveCount(0);
  await page.goBack();
  await expect(page).toHaveURL(/\/atlas$/);
  await sidebar(page);
  await page.getByRole("link", { name: say("en", "sidebar.overview") }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Projects" })).toBeVisible();
  await noOverflow(page);
  await page.goBack();
  await sidebar(page);
  await page.locator(".sidebar-home").click(); // the brand name goes home too
  await expect(page.getByRole("heading", { level: 1, name: "Projects" })).toBeVisible();
});

// 002 US7 (T087; FR-060, FR-061). The demo (board_demo.py "002 US7" block) puts atlas in the
// space "Client work" and leaves harbour in none: shown last, as "No space", never hidden.
const group = (page: Page, name: string) =>
  page.locator("section.space-group", { has: page.getByRole("heading", { level: 2, name: new RegExp(`^${name}`) }) });

/** The project the sidebar marks as the one shown. */
async function current(page: Page, name: string): Promise<void> {
  if (layoutOf(page) === "phone") await page.locator(".sidebar-open").click();
  await expect(page.locator(".side-project", { hasText: name }).locator("a")).toHaveAttribute("aria-current", "page");
  if (layoutOf(page) === "phone") await page.keyboard.press("Escape");
}

test("the board's own pages show the project opened last on this device, even after a reload", async ({ page }) => {
  await signIn(page, "/atlas");
  await current(page, "atlas");
  await page.goto("/-/usage"); // a fresh load: not the project the service started first
  await current(page, "atlas");
  await page.goto("/harbour");
  await current(page, "harbour");
  await page.goto("/-/users");
  await current(page, "harbour");
});

test("Home groups projects by space, no space last; the filter narrows Home, Needs you and the sidebar (FR-061)", async ({ page }) => {
  await signIn(page, "/");
  const headings = page.locator("section.space-group > h2");
  await expect(headings).toHaveCount(2);
  await expect(headings.nth(0)).toContainText("Client work");
  await expect(headings.nth(1)).toContainText("No space");
  await expect(group(page, "Client work").locator("#project-atlas")).toBeVisible();
  await expect(group(page, "No space").locator("#project-harbour")).toBeVisible();
  await expect(group(page, "Client work").locator("h2 .pill-attention")).toContainText(/needs? you/); // atlas's own count
  await noOverflow(page);
  await axeClean(page);
  // One space: harbour leaves Home and Needs you; the sidebar says what it shows, with a way back.
  await page.getByRole("combobox", { name: /^Space/ }).selectOption({ label: "Client work" });
  await expect(page.locator("#project-harbour")).toHaveCount(0);
  // The queue's Needs you narrows with it: atlas's only.
  await expect(queueNeeds(page).locator("a.queue-link").first()).toBeVisible();
  const needs = await queueNeeds(page).locator("a.queue-link").evaluateAll((links) => links.map((l) => (l as HTMLElement).dataset.project));
  expect(new Set(needs)).toEqual(new Set(["atlas"]));
  await page.goto("/#/p/atlas");
  await sidebar(page);
  await expect(page.locator(".side-project", { hasText: "harbour" })).toHaveCount(0);
  await page.getByRole("button", { name: /Showing .*Client work.* only: show every space/ }).click();
  await expect(page.locator(".side-project", { hasText: "harbour" })).toBeVisible();
  await expect(page.locator(".side-space-title")).toHaveText(["Client work", "No space"]);
});

// What runs and what is quiet are Home too: one space shown, one space's sessions (FR-061).
test("the space filter narrows Running now and Quiet as well (FR-061)", async ({ page }) => {
  await signIn(page, "/");
  await expect(page.locator("#queue-running")).toBeVisible();
  await page.getByRole("combobox", { name: /^Space/ }).selectOption({ label: "Client work" });
  await expect(page.locator("#project-harbour")).toHaveCount(0);
  const rest = page.locator(".queue section:not(:has(#queue-needs)) a.queue-link");
  const shown = await rest.evaluateAll((links) => links.map((l) => (l as HTMLElement).dataset.project));
  expect(shown.filter((p) => p !== "atlas")).toEqual([]);
  await page.getByRole("combobox", { name: /^Space/ }).selectOption({ index: 0 }); // every space again
});

test("Arabic at every width: space groups and the filter, right to left, axe clean", async ({ page }) => {
  await prefer(page, "ar");
  await signIn(page, "/");
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  const headings = page.locator("section.space-group > h2");
  await expect(headings.nth(0)).toContainText("Client work"); // the space's own title, as written
  await expect(headings.nth(1)).toContainText("بلا مساحة");
  await expect(page.getByRole("combobox", { name: /^المساحة/ })).toBeVisible();
  await noOverflow(page);
  await axeClean(page);
});

test("the owner manages spaces: create, assign, rename, order, delete keeps the project (FR-060)", async ({ page }, info) => {
  await signIn(page, "/");
  await page.getByRole("link", { name: "Manage spaces" }).click();
  await expect(page).toHaveURL(/\/-\/spaces$/);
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

// --- 005 T027: see what needs me, across projects, first ---------------------------------------

test("the queue: permissions first, oldest first, each with its project; then running and quiet (T027)", async ({ page }) => {
  await signIn(page, "/");
  const truth = await summaries(page);
  const permissions = truth
    .flatMap((s) => s.needs_you_items.map((i) => ({ ...i, project: s.project })))
    .filter((i) => i.lane === "waiting_on_me")
    .sort((a, b) => Date.parse(a.observed_at ?? "") - Date.parse(b.observed_at ?? ""));
  expect(permissions.map((p) => p.name)).toEqual(["backend", "mobile", "site"]); // the demo's three
  const links = queueNeeds(page).locator("a.queue-link");
  await expect(links).toHaveCount(truth.reduce((n, s) => n + s.needs_you_items.length, 0));
  for (const [i, p] of permissions.entries()) {
    await expect(links.nth(i)).toHaveAttribute("data-thread", p.name);
    await expect(links.nth(i)).toHaveAttribute("data-card", p.card);
    await expect(links.nth(i).locator(".queue-kind")).toHaveText("Permission");
    await expect(links.nth(i).locator(".queue-project")).toHaveText(p.project); // two projects: labelled
    await expect(links.nth(i).locator(".queue-title")).toHaveText(`${iso(p.name)} wants permission to use ${iso("Bash")}`);
    await expect(links.nth(i).locator(".queue-age")).toHaveText(/ago$/);
  }
  // Stale is in Needs you, never hidden; what works is in Running now; Rubban's own stop is Quiet.
  await expect(queueItem(page, "harbour", "infra").locator(".queue-kind")).toHaveText("Stale");
  const running = page.locator(".queue section", { has: page.locator("#queue-running") });
  await expect(running.locator("a.queue-link[data-thread=app] .state[data-state=working]")).toBeVisible();
  // Each row reaches its real session (FR-020): app's Terminal, beside its link; on a phone the
  // row is text only and its session control is in the opened item (010 FR-013).
  const appRow = running.locator("li.queue-item", { has: page.locator("a.queue-link[data-thread=app]") });
  const appTerminal = appRow.getByRole("group", { name: `Session of ${iso("app")}` }).getByRole("button", { name: `Terminal of ${iso("app")}` });
  if (layoutOf(page) === "phone") await expect(appTerminal).toHaveCount(0);
  else {
    await expect(appTerminal).toBeVisible();
    await expect(appTerminal).not.toHaveAttribute("aria-disabled", "true");
  }
  const quiet = page.locator(".queue section", { has: page.locator("#queue-quiet") });
  const docs = quiet.locator("a.queue-link[data-thread=docs]");
  await expect(docs.locator(".state[data-state=stopped]")).toContainText("Stopped");
  // Where its state comes from, and how old (Constitution V), to screen readers, once.
  await expect(docs).not.toHaveAttribute("title", /./); // said once, not twice
  await expect(docs.locator(".queue-src")).toHaveText(/^\u2068rub command\u2069, \u2068\d+ minutes ago\u2069$/);
  // A stopped session's control says why each part cannot open.
  const docsRow = quiet.locator("li.queue-item", { has: page.locator("a.queue-link[data-thread=docs]") });
  // (A phone's row is text only: its control is in the thread it opens, 010 FR-013.)
  await expect(docsRow.locator(".session-control button")).toHaveCount(layoutOf(page) === "phone" ? 0 : 2);
  for (const part of await docsRow.locator(".session-control button").all()) {
    await expect(part).toHaveAttribute("aria-disabled", "true");
    await expect(part).toHaveAccessibleDescription("The session isn't running.");
  }
  await expect(appRow.locator("a.queue-link .queue-src")).toHaveText(/^\u2068Claude Code/);
  await noOverflow(page);
});

test("J and K move along the queue (T027)", async ({ page }) => {
  await signIn(page, "/");
  const links = queueNeeds(page).locator("a.queue-link");
  await expect(links.nth(2)).toBeVisible();
  await links.first().focus();
  await page.keyboard.press("j");
  await expect(links.nth(1)).toBeFocused();
  await page.keyboard.press("j");
  await expect(links.nth(2)).toBeFocused();
  await page.keyboard.press("k");
  await expect(links.nth(1)).toBeFocused();
  await page.keyboard.press("k");
  await page.keyboard.press("k"); // stops at the first
  await expect(links.first()).toBeFocused();
});

// FR-023: no key answers a permission. Every queue shortcut, Space and y/n are pressed with focus
// in the queue while a permission is open beside it; a route spy holds every answer request, so
// none reaches the session either way. A planted key handler that answers is caught first, so
// the spy is shown able to fail.
test("no key answers a permission: queue shortcuts, Alt+digits, Space, y/n send nothing (T027, FR-023)", async ({ page }) => {
  test.skip(layoutOf(page) === "phone", "the queue and the open item side by side");
  const answers: string[] = [];
  await page.route("**/api/v1/cards/*/permission", (r) => {
    answers.push(r.request().url());
    return r.fulfill({ status: 409, contentType: "application/json", body: '{"error":{"code":"not_waiting","params":{}}}' });
  });
  await signIn(page, "/");
  const site = queueItem(page, "harbour", "site");
  const card = await site.getAttribute("data-card");
  const open = async () => {
    await page.goto(`/#/q/harbour/${card}`);
    await expect(page.locator(".queue-detail .perm[data-form=full] .perm-allow")).toBeVisible();
    await expect(site).toHaveAttribute("aria-current", "true"); // the permission is the selection
    await site.focus();
  };
  // The canary: a handler that answers on "y".
  await open();
  await page.evaluate(() => {
    const plant = (e: KeyboardEvent) => {
      if (e.key === "y") document.querySelector<HTMLButtonElement>(".queue-detail .perm-allow")?.click();
    };
    (window as unknown as { plant: typeof plant }).plant = plant;
    document.addEventListener("keydown", plant);
  });
  await page.keyboard.press("y");
  await expect.poll(() => answers.length).toBe(1);
  await page.evaluate(() => document.removeEventListener("keydown", (window as unknown as { plant: (e: KeyboardEvent) => void }).plant));
  answers.length = 0;
  const keys = ["j", "k", "J", "K", "Enter", "t", "T", "Space", "y", "n", "Y", "N", ...[...Array(10).keys()].map((n) => `Alt+Digit${n}`)];
  for (const key of keys) {
    await open();
    await page.keyboard.press(key);
  }
  await page.waitForTimeout(500); // anything a key started has had time to go out
  expect(answers).toEqual([]);
});

test("a queue item from another project opens its own terminal, by its launch id (T027)", async ({ page }) => {
  test.skip(!HAS_TMUX, "tmux is not installed here");
  await signIn(page, "/#/p/harbour"); // the board is viewing harbour
  await page.goto("/#/");
  const mobile = queueItem(page, "atlas", "mobile");
  const card = await mobile.getAttribute("data-card");
  const atlas = ((await (await page.request.get("/api/v1/cards?project=atlas")).json()) as { cards: { id: string; name: string }[] }).cards;
  expect(card).toBe(atlas.find((c) => c.name === "mobile")?.id);
  const terminalAt = new RegExp(`/atlas/agents/mobile/terminal\\?card=${card}$`);
  // Its session control, beside the link; on a phone, in the item it opens (010 FR-013).
  if (layoutOf(page) === "phone") {
    await mobile.click();
    await page.locator(".queue-detail").getByRole("button", { name: /^Terminal/ }).first().click();
  } else await queueRow(page, "atlas", "mobile").getByRole("button", { name: `Terminal of ${iso("mobile")}` }).click();
  await expect(page).toHaveURL(terminalAt);
  await expect(page.locator(".terminal-frame")).toHaveAttribute("data-terminal", `card:${card}`);
  await page.getByRole("button", { name: say("en", "session.conversation"), exact: true }).click();
  // And T on the focused item.
  await page.goto("/#/");
  await mobile.focus();
  await page.keyboard.press("t");
  await expect(page).toHaveURL(terminalAt);
  await expect(page.locator(".terminal-frame")).toHaveAttribute("data-terminal", `card:${card}`);
});

test("390: a permission is answered in two taps from Home (T027, SC-001)", async ({ page }, info) => {
  test.skip(info.project.name !== "phone-390", "the 390 phone");
  // The answer is held here, so the seeded request stays for the other tests: the taps are counted.
  const answers: Record<string, unknown>[] = [];
  await page.route("**/api/v1/cards/*/permission", (r) => {
    answers.push(r.request().postDataJSON() as Record<string, unknown>);
    return r.fulfill({ status: 200, contentType: "application/json", body: '{"outcome":"sent"}' });
  });
  await signIn(page, "/");
  await queueItem(page, "harbour", "site").tap(); // 1
  const perm = page.locator(".queue-detail .perm[data-form=touch]");
  await expect(perm.locator(".action-command")).toHaveText('echo "demo command" > demo.txt');
  await expect(page.locator(".queue-position")).toHaveText(/^\u2068\d\u2069 of \u2068\d\u2069$/);
  await perm.getByRole("button", { name: "Allow once" }).tap(); // 2
  await expect.poll(() => answers.length).toBe(1);
  expect(answers[0]).toMatchObject({ decision: "allow" });
  await noOverflow(page);
});

test("the queue and an open item: no accessibility violations, light and dark, English and Arabic (T027)", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  for (const locale of ["en", "ar"]) {
    await prefer(page, locale);
    await signIn(page, "/");
    const card = await queueItem(page, "harbour", "site").getAttribute("data-card");
    for (const path of ["/#/", `/#/q/harbour/${card}`]) {
      await page.goto(path);
      await expect(page.locator(path === "/#/" ? "#queue-needs" : ".queue-detail .perm").first()).toBeVisible();
      for (const scheme of ["light", "dark"] as const) {
        await page.emulateMedia({ colorScheme: scheme, reducedMotion: "reduce" });
        await axeClean(page);
      }
    }
    await page.context().clearCookies();
  }
});

test("a reply opened from the queue stays open once it is seen and leaves Needs you (T025)", async ({ page }, info) => {
  // A user of their own, for whom studio's finished turn is still unread.
  const user = `queue-reader-${info.project.name}`;
  const r = await page.request.post("/api/v1/auth/login", { data: { username: "owner", password: PASSWORD } });
  const { csrf } = (await r.json()) as { csrf: string };
  await page.request.post("/api/v1/users", { data: { username: user, password: PASSWORD }, headers: { "x-rubban-csrf": csrf } });
  await page.request.post("/api/v1/auth/logout", { headers: { "x-rubban-csrf": csrf } });
  await signIn(page, "/", user);
  const studio = queueItem(page, "harbour", "studio");
  await expect(studio.locator(".queue-kind")).toHaveText("New reply");
  await studio.click();
  const title = page.getByRole("heading", { level: 1, name: `${iso("studio")} replied to you` });
  await expect(title).toBeVisible();
  await expect(page.locator(".queue-detail .message").last()).toContainText("(Demo studio)");
  // Read here = reviewed: it leaves Needs you, and what is read stays open.
  await expect
    .poll(async () => (await summaries(page)).find((s) => s.project === "harbour")?.needs_you_items.some((i) => i.name === "studio"), { timeout: 15_000 })
    .toBe(false);
  if (layoutOf(page) !== "phone") await expect(studio).toHaveCount(0, { timeout: 15_000 }); // the list beside it
  await expect(title).toBeVisible();
  await expect(page.getByText("This no longer needs you.")).toHaveCount(0);
});

// 012 US1 (T012; FR-002): the first start. A service with no project at all (scripts/e2e-empty.mjs,
// beside each run's demo): Home says what Rubban is waiting for, and the owner's way on is Add
// project, to the setup wizard. The board around it (header, navigation, palette, search)
// stands with nothing to show.
test.describe("no project yet (012 first start)", () => {
  test.use({ baseURL: EMPTY_URL });

  const firstStart = (page: Page) => page.locator("section.first-start");
  /** Whole within the screen's width: overflow kept inside a scrolling pane is still overflow. */
  const fits = async (page: Page, selector: string) => {
    const box = await page.locator(selector).boundingBox();
    const width = page.viewportSize()?.width ?? 0;
    expect(box, selector).not.toBeNull();
    expect(box?.x ?? -1, selector).toBeGreaterThanOrEqual(0);
    expect((box?.x ?? 0) + (box?.width ?? Infinity), selector).toBeLessThanOrEqual(width);
  };
  const crashes = (page: Page) => {
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    return errors;
  };

  for (const locale of ["en", "ar"] as const) {
    test(`${locale}: Home leads the owner to Add project (FR-002)`, async ({ page }) => {
      const errors = crashes(page);
      await page.emulateMedia({ reducedMotion: "reduce" });
      await prefer(page, locale);
      await signIn(page, "/");
      expect((await (await page.request.get("/api/v1/projects")).json()) as unknown).toEqual({ projects: [] });
      await expect(page.locator("html")).toHaveAttribute("lang", locale);
      await expect(page.getByRole("heading", { level: 1, name: say(locale, "home.title") })).toBeVisible();
      await expect(firstStart(page).getByRole("heading", { level: 2, name: say(locale, "home.first_title") })).toBeVisible();
      await expect(firstStart(page).getByText(say(locale, "home.first_body_owner"))).toBeVisible();
      // Nothing can need you yet: no queue beside it, no space filter.
      await expect(page.locator(".queue-pane")).toHaveCount(0);
      const add = firstStart(page).getByRole("link", { name: say(locale, "home.add_project") });
      await expect(add).toBeVisible();
      await expect(add).toHaveAttribute("href", "/-/new-project");
      const box = await add.boundingBox();
      expect(box?.height ?? 0).toBeGreaterThanOrEqual(44); // a touch target
      await noOverflow(page);
      await fits(page, "section.first-start");
      await axeClean(page);
      await add.click();
      await expect(page).toHaveURL(/\/-\/new-project$/);
      await expect(page.getByRole("heading", { level: 1, name: say(locale, "home.add_project") })).toBeVisible();
      // The setup wizard (012 US2, T019), at its first step; the whole wizard is setup.spec.ts.
      await expect(
        page.getByRole("heading", {
          level: 2,
          name: say(locale, "wizard.progress", { n: "1", count: "7", step: say(locale, "wizard.step.readiness") }),
        }),
      ).toBeVisible();
      await noOverflow(page);
      await fits(page, ".wizard-body");
      await axeClean(page);
      // The phone the first start is planned for (390 × 844), whatever this run's size.
      await page.setViewportSize({ width: 390, height: 844 });
      await page.goto("/");
      await expect(firstStart(page).getByRole("link", { name: say(locale, "home.add_project") })).toBeVisible();
      await noOverflow(page);
      await fits(page, "section.first-start");
      await axeClean(page);
      expect(errors).toEqual([]);
    });
  }

  test("someone else sees what Rubban is waiting for, without the action (FR-002)", async ({ page }) => {
    const errors = crashes(page);
    await signIn(page, "/", "brother");
    await expect(firstStart(page).getByRole("heading", { level: 2, name: say("en", "home.first_title") })).toBeVisible();
    await expect(firstStart(page).getByText(say("en", "home.first_body"))).toBeVisible();
    await expect(page.getByRole("link", { name: say("en", "home.add_project") })).toHaveCount(0);
    await axeClean(page);
    // The wizard's page is the owner's: anyone else is shown Home there.
    await page.goto("/-/new-project");
    await expect(page).toHaveURL(/\/$/); // taken to Home, the address replaced
    await expect(firstStart(page)).toBeVisible();
    await expect(page.getByRole("link", { name: say("en", "home.add_project") })).toHaveCount(0);
    await expect(page.locator(".wizard")).toHaveCount(0);
    expect(errors).toEqual([]);
  });

  test("offline, the first start says Rubban can't be reached, never that it is running (Principle V)", async ({ page }) => {
    let live = true;
    const feeds: { close: () => Promise<void> }[] = [];
    await page.routeWebSocket("**/api/v1/live", (ws) => {
      if (!live) return void ws.close();
      feeds.push(ws);
      ws.connectToServer();
    });
    for (const user of ["owner", "brother"]) {
      live = true;
      await signIn(page, "/", user);
      const body = say("en", user === "owner" ? "home.first_body_owner" : "home.first_body");
      await expect(firstStart(page).getByText(body)).toBeVisible();
      live = false;
      for (const ws of feeds.splice(0)) await ws.close();
      await expect(page.locator(".banners").getByText(say("en", "header.reconnecting"))).toBeVisible();
      await expect(firstStart(page).getByText(say("en", "home.first_body_offline"))).toBeVisible();
      await expect(firstStart(page).getByText(body)).toHaveCount(0);
      await axeClean(page);
      await page.context().clearCookies(); // the next user signs in afresh
    }
  });

  test("the board stands with no project: sidebar, palette and search (FR-002)", async ({ page }) => {
    const errors = crashes(page);
    await signIn(page, "/");
    await expect(firstStart(page)).toBeVisible();
    await expect(page.locator(".side-project")).toHaveCount(0); // nothing to switch
    await page.keyboard.press("ControlOrMeta+k");
    await expect(page.getByRole("option", { name: new RegExp(`^${say("en", "home.title")}`) }).first()).toBeVisible();
    await page.keyboard.press("Escape");
    await page.goto("/-/search?q=anything");
    await expect(page.locator(".sidebar, .sidebar-open").first()).toBeVisible();
    await page.goto("/-/usage");
    await expect(page.locator(".sidebar, .sidebar-open").first()).toBeVisible();
    await page.goto("/nowhere");
    await expect(page.getByText(say("en", "home.unknown_project"))).toBeVisible();
    await noOverflow(page);
    expect(errors).toEqual([]);
  });
});

// 012 T032 (US4; FR-020, FR-021): Add project from Home, and a project archived from its settings
// leaves Home for the Archived list, from where it is restored. On a service of its own.
test("012: Add project from Home; archive from settings, restore from Archived", async ({ page }) => {
  test.setTimeout(120_000);
  const svc = await freshProject(page, 3, "arch");
  try {
    await page.goto(`${svc.base}/`);
    const card = page.locator("li.project-card").filter({ has: page.getByRole("link", { name: "arch" }) });
    await expect(card).toBeVisible();
    await page.locator(".home-tools").getByRole("link", { name: say("en", "home.add_project") }).click();
    await expect(page).toHaveURL(`${svc.base}/-/new-project`);
    await expect(page.getByRole("heading", { level: 1, name: say("en", "home.add_project") })).toBeVisible();
    // Archive from the project's settings: back on Home, it is gone and under Archived.
    await page.goto(`${svc.base}/arch/settings`);
    await page.getByRole("button", { name: say("en", "project_life.archive") }).click();
    await page.locator(".settings-danger .confirm").getByRole("button", { name: say("en", "project_life.archive") }).click();
    await expect(page).toHaveURL(`${svc.base}/`);
    await expect(card).toHaveCount(0);
    await page.getByRole("button", { name: say("en", "home.archived") }).click();
    await page.getByRole("button", { name: say("en", "home.restore_named", { name: "arch" }) }).click();
    await expect(card).toBeVisible(); // back on Home
    await expect(page.getByRole("button", { name: say("en", "home.restore_named", { name: "arch" }) })).toHaveCount(0);
    await noOverflow(page);
    await axeClean(page);
  } finally {
    await svc.stop();
  }
});

// 012 US6 (T037, FR-025, FR-026): Settings → Readiness, from the account menu at every width: each
// check and each agent's and lead's folder, with where the answer came from and when; "seen
// before", never "trusted"; Check again asks the service again.
test("012: Settings → Readiness shows each check and folder with its source and age, and checks again", async ({ page }) => {
  await signIn(page, "/");
  await sidebar(page);
  await page.getByRole("button", { name: "Account and settings" }).click();
  await page.getByRole("link", { name: say("en", "readiness.title"), exact: true }).click();
  await expect(page).toHaveURL(/\/-\/readiness$/);
  const main = page.locator("main");
  await expect(main.getByRole("heading", { level: 1, name: say("en", "readiness.title") })).toBeVisible();
  await expect(main.getByRole("heading", { name: say("en", "wizard.readiness.group.agents") })).toBeVisible();
  const harbour = main.getByRole("region", { name: say("en", "readiness.folders_of", { project: "harbour" }) });
  const lines = harbour.locator("li.readiness-line");
  await expect(lines.first()).toBeVisible();
  await expect(lines.filter({ hasText: say("en", "room.lead") })).toHaveCount(1);
  // Every folder line says where each answer came from, and when it was checked.
  const n = await lines.count();
  for (let i = 0; i < n; i++) await expect(lines.nth(i)).toContainText(say("en", "readiness.from.filesystem"));
  await expect(main).not.toContainText(/trusted/i);
  await noOverflow(page);
  await axeClean(page);
  const asked = page.waitForRequest((r) => new URL(r.url()).pathname === "/api/v1/readiness");
  await main.getByRole("button", { name: say("en", "wizard.readiness.again") }).click();
  await asked;
  await expect(lines.first()).toBeVisible();
});
