// Find and organise (002 US4, T070; FR-030 to FR-037): search in English and Arabic, rename,
// pin (per user: a second user does not see it), archive, clear, the timeline and the command
// palette, at every width, axe AA. Every run restores what it renames, pins or archives; each
// width clears a different seeded docs conversation, so runs never disturb one another.
import { expect, test, type Browser, type Page } from "@playwright/test";

import { axeClean, freshProject, iso, layoutOf, noOverflow, prefer, say, signIn } from "./demo";

async function asBrother(browser: Browser, path: string): Promise<Page> {
  const other = await browser.newPage({ viewport: { width: 1280, height: 800 } });
  await prefer(other, "en", "brother");
  await signIn(other, path, "brother");
  return other;
}

const item = (page: Page, title: string) =>
  page.locator("li.conv-item", { has: page.locator(".conv-row-title", { hasText: new RegExp(`^${title}$`) }) });
const menuOf = (page: Page, title: string) => item(page, title).getByRole("button", { name: /^Organise / });
/** Bring a seeded docs conversation into the list: earlier widths' edits can move it past page one. */
async function reveal(page: Page, title: string) {
  await expect(page.locator("a.conv-row").first()).toBeVisible();
  const older = page.getByRole("button", { name: "Show older conversations" });
  while ((await item(page, title).count()) === 0 && (await older.isVisible())) await older.click();
  await expect(item(page, title)).toHaveCount(1);
}

test.beforeEach(async ({ page }) => {
  await prefer(page, "en");
});

test("search finds a reply, marks the match and says what it covers (FR-030, FR-031)", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  // Search is in the rail beside a thread from 768px (and the icon navigation from 1280px), and
  // in More on a phone.
  await signIn(page, layoutOf(page) === "phone" ? "/#/more" : "/#/p/harbour/t/room");
  await page.getByRole("link", { name: "Search", exact: true }).first().click();
  await expect(page).toHaveURL(/\/-\/search$/);
  await page.getByRole("searchbox", { name: "Search conversations" }).fill("deprecated call");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(page).toHaveURL(/\/-\/search\?q=deprecated\+call$/);
  const hit = page.locator("a.search-hit", { hasText: "Upgrade the database driver" });
  await expect(hit).toBeVisible();
  await expect(hit.locator("mark").first()).toHaveText(/deprecated/i);
  await expect(hit.locator("bdi[dir='ltr']").first()).toHaveText("harbour"); // names stay LTR islands
  await expect(page.getByText(/not what was typed in a terminal/)).toBeVisible();
  await noOverflow(page);
  await axeClean(page);
  // Filtered to the other project: nothing, said plainly. The filters stay in the address.
  await page.getByRole("combobox", { name: "Project", exact: true }).selectOption("atlas");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(page).toHaveURL(/project=atlas/);
  await expect(page.getByRole("status").filter({ hasText: "Nothing found." })).toBeVisible();
  await page.reload();
  await expect(page.getByRole("combobox", { name: "Project", exact: true })).toHaveValue("atlas");
  // A hit opens its conversation.
  await page.goto("/#/search?q=deprecated+call");
  await page.locator("a.search-hit", { hasText: "Upgrade the database driver" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Upgrade the database driver" })).toBeVisible();
});

test("Arabic: search an Arabic phrase, right to left, axe clean", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await prefer(page, "ar");
  await signIn(page, "/#/search?q=" + encodeURIComponent("صفحة الأسعار"));
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  await expect(page.getByRole("heading", { level: 1, name: "البحث" })).toBeVisible();
  const hit = page.locator("a.search-hit", { hasText: "Pricing page copy in Arabic" });
  await expect(hit).toBeVisible();
  await expect(hit.locator("mark").first()).toHaveText(/صفحة|الأسعار/);
  // The excerpt is the message as written: whole, unchanged.
  await expect(hit.locator(".search-excerpt")).toContainText("راجع نص صفحة الأسعار باللغة العربية.");
  await expect(page.getByText(/لا فيما كُتب في الطرفية/)).toBeVisible();
  await noOverflow(page);
  await axeClean(page);
});

test("rename shows on another board at once; the timeline records it, never content (FR-033, FR-036)", async ({ page, browser }, info) => {
  // Each width renames its own seeded conversation, so one run's timeline never carries another's.
  const title = `Docs fix ${{ phone: 40, foldable: 41, "phone-390": 42, tablet: 43, desktop: 44, wide: 45 }[info.project.name] ?? 46}`;
  await signIn(page, "/#/p/harbour/history/docs");
  const other = await asBrother(browser, "/#/p/harbour/history/docs");
  const renamed = `${title} renamed on ${info.project.name}`;
  await reveal(page, title);
  await reveal(other, title);
  await menuOf(page, title).click();
  await page.getByRole("button", { name: "Rename", exact: true }).click();
  await page.getByRole("textbox", { name: "Title" }).fill(renamed);
  await page.getByRole("button", { name: "Save" }).click();
  await expect(item(page, renamed)).toHaveCount(1);
  await expect(item(other, renamed)).toHaveCount(1, { timeout: 5_000 }); // the live feed, no reload
  await other.close();
  await item(page, renamed).locator("a.conv-row").click();
  await page.getByText("Activity", { exact: true }).click();
  const timeline = page.locator(".timeline-list");
  await expect(timeline.locator(".timeline-event", { hasText: "Renamed" }).last()).toContainText("board action");
  await expect(timeline).not.toContainText(renamed); // never content
  await axeClean(page);
  // Back to its seeded title.
  await page.getByRole("button", { name: /^Organise / }).click();
  await page.getByRole("button", { name: "Rename", exact: true }).click();
  await page.getByRole("textbox", { name: "Title" }).fill(title);
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible();
});

// A timeline long enough to scroll is still reachable by keyboard (axe scrollable-region-focusable).
test("a long timeline scrolls by keyboard too, axe clean (FR-036)", async ({ page }, info) => {
  const title = `Docs fix ${{ phone: 47, foldable: 48, "phone-390": 49, tablet: 50, desktop: 51, wide: 52 }[info.project.name] ?? 53}`;
  await signIn(page, "/#/p/harbour/history/docs");
  await reveal(page, title);
  const id = (await item(page, title).locator("a.conv-row").getAttribute("href"))?.replace("/-/record/", "");
  expect(id, title).toBeTruthy();
  const { csrf } = (await (await page.request.get("/api/v1/me")).json()) as { csrf: string };
  for (let n = 0; n < 14; n++) {
    const res = await page.request.patch(`/api/v1/conversations/${id}`, {
      data: { title: n % 2 ? title : `${title} (${n})` },
      headers: { "x-rubban-csrf": csrf },
    });
    expect(res.ok()).toBe(true);
  }
  await page.goto(`/#/c/${id}`);
  await page.getByText("Activity", { exact: true }).click();
  const timeline = page.locator(".timeline-list");
  await expect(timeline.locator(".timeline-event", { hasText: "Renamed" })).toHaveCount(14);
  expect(await timeline.evaluate((el) => el.scrollHeight > el.clientHeight)).toBe(true); // it scrolls
  await expect(timeline).toHaveAttribute("tabindex", "0");
  await axeClean(page);
});

test("a pin is yours: another user does not see it (FR-033)", async ({ page, browser }) => {
  await signIn(page, "/#/p/harbour/history/app");
  await menuOf(page, "Fix the flaky login test").click();
  await page.getByRole("button", { name: "Pin", exact: true }).click();
  const pinned = page.locator("section.date-group", { has: page.getByRole("heading", { level: 2, name: "Pinned", exact: true }) });
  await expect(pinned.locator(".conv-row-title")).toHaveText(["Fix the flaky login test"]);
  await noOverflow(page);
  await axeClean(page);
  const other = await asBrother(browser, "/#/p/harbour/history/app");
  await expect(item(other, "Fix the flaky login test")).toHaveCount(1);
  await expect(other.getByRole("heading", { level: 2, name: "Pinned", exact: true })).toHaveCount(0);
  await other.close();
  await menuOf(page, "Fix the flaky login test").click();
  await page.getByRole("button", { name: "Unpin" }).click();
  await expect(page.getByRole("heading", { level: 2, name: "Pinned", exact: true })).toHaveCount(0);
});

test("archive hides a conversation unless Archived is shown; unarchive brings it back (FR-033, FR-034)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/history/docs");
  await reveal(page, "Docs fix 21");
  await menuOf(page, "Docs fix 21").click();
  await page.getByRole("button", { name: "Archive", exact: true }).click();
  await expect(item(page, "Docs fix 21")).toHaveCount(0);
  await page.getByLabel("Show archived").check();
  await expect(item(page, "Docs fix 21")).toContainText("Archived");
  await menuOf(page, "Docs fix 21").click();
  await page.getByRole("button", { name: "Unarchive" }).click();
  await expect(item(page, "Docs fix 21")).toContainText("Stopped");
  await page.getByLabel("Show archived").uncheck();
  await expect(item(page, "Docs fix 21")).toHaveCount(1);
  // A running conversation is stopped first, and only after asking (declined here).
  await page.goto("/#/p/harbour/history/app");
  const running = page.locator("section.date-group").first().locator("li.conv-item");
  await running.getByRole("button", { name: /^Organise / }).click();
  await page.getByRole("button", { name: "Archive", exact: true }).click();
  await expect(page.getByText("This conversation is running. Stop its session and archive it?")).toBeVisible();
  await page.getByRole("button", { name: "Cancel", exact: true }).click();
  await expect(running).toContainText("Running");
});

test("clear empties the record and search, and says Claude Code's history is untouched (FR-035)", async ({ page }, info) => {
  const n = { phone: 31, foldable: 32, desktop: 33, "phone-390": 35, tablet: 36, wide: 37 }[info.project.name] ?? 34;
  await signIn(page, "/#/p/harbour/history/docs");
  await reveal(page, `Docs fix ${n}`);
  await item(page, `Docs fix ${n}`).locator("a.conv-row").click();
  await expect(page.getByRole("log")).toContainText(`Fix typo number ${n}.`);
  await page.getByRole("button", { name: /^Organise / }).click();
  await page.getByRole("button", { name: "Clear the record" }).click();
  await expect(page.getByText(/Claude Code's own history of the session is not affected/)).toBeVisible();
  await axeClean(page);
  await page.getByRole("button", { name: "Clear the record" }).click(); // the confirmation's
  await expect(page.getByText("No messages yet: nobody has written to this conversation.")).toBeVisible();
  await expect(page.getByRole("heading", { level: 1, name: `Docs fix ${n}` })).toBeVisible(); // the entry stays
  await page.goto(`/#/search?q=${encodeURIComponent(`typo number ${n}`)}`);
  await expect(page.getByRole("status").filter({ hasText: "Nothing found." })).toBeVisible();
});

test("the command palette: keyboard, screen-reader roles, and a touch button (FR-037)", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await signIn(page, "/#/p/harbour/t/app");
  // Keyboard: Ctrl+K, type, arrows, Enter.
  await page.keyboard.press("Control+k");
  const box = page.getByRole("combobox", { name: "Type a command or a search" });
  await expect(box).toBeFocused();
  await box.fill("atlas");
  const options = page.getByRole("listbox").getByRole("option");
  // First the search for what was typed, then the matching commands.
  await expect(options.first()).toHaveText(/^Search for “⁨atlas⁩”/);
  await expect(options.first()).toHaveAttribute("aria-selected", "true");
  await expect(options.nth(1)).toHaveText(/^Project ⁨atlas⁩/); // once the projects are known
  await page.keyboard.press("ArrowDown");
  await expect(options.nth(1)).toHaveAttribute("aria-selected", "true");
  await expect(box).toHaveAttribute("aria-activedescendant", (await options.nth(1).getAttribute("id")) ?? "");
  await axeClean(page);
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/atlas$/);
  // Touch: the header's button; a search and a new conversation are one choice away.
  await page.goto("/#/p/harbour");
  await page.getByRole("button", { name: "Search and commands (Ctrl+K)" }).click();
  await box.fill("upgrade");
  await expect(options.first()).toHaveText(/^Search for “\u2068upgrade\u2069”/);
  await expect(options).toHaveCount(1); // nothing else matches "upgrade"
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/-\/search\?q=upgrade$/);
  await page.getByRole("button", { name: "Search and commands (Ctrl+K)" }).click();
  await box.fill("new conversation with the lead");
  await page.getByRole("option", { name: /^New conversation with the lead/ }).click(); // by touch
  await expect(page.getByRole("dialog", { name: "New conversation with the lead" })).toBeVisible();
  await page.keyboard.press("Escape");
  await noOverflow(page);
});

test("project settings (owner): separate copies are said to write inside the member first (FR-006, FR-018)", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  // From the rail beside a thread (768px and up); on a phone, from More.
  if (layoutOf(page) === "phone") {
    await signIn(page, "/#/p/harbour"); // the project being viewed is the one More offers
    await page.getByRole("navigation", { name: "Sections" }).getByRole("link", { name: "More" }).click();
    await page.getByRole("main").getByRole("link", { name: "Project settings" }).click();
  } else {
    await signIn(page, "/#/p/harbour/t/room");
    await page.getByRole("navigation", { name: "Conversations", exact: true }).getByRole("link", { name: "Project settings" }).click();
  }
  await expect(page).toHaveURL(/\/harbour\/settings$/);
  await expect(page.getByLabel("Keep messages for (days, 1–3650)")).toHaveValue(/^\d+$/);
  await expect(page.getByLabel("Allow starting, resuming and branching conversations from the board")).toBeChecked();
  const docs = page.locator("li.preset-item", { has: page.locator("bdi", { hasText: /^docs$/ }) });
  // A click asks; the box shows only what the service saved, so it stays clear for now.
  await docs.getByLabel("Allow separate working copies").click();
  await expect(docs.getByText(/create folders inside this member's repository/)).toBeVisible();
  await noOverflow(page);
  await axeClean(page);
  await docs.getByRole("button", { name: "Cancel" }).click(); // declined: nothing changes
  await expect(docs.getByLabel("Allow separate working copies")).not.toBeChecked();
  // Remote Control (D-27): the project's switch, and docs' own choice (off) over it.
  await expect(page.getByLabel(/Start this project's sessions with Remote Control/)).toBeChecked();
  await expect(docs.getByLabel("Remote Control")).toHaveValue("off");
  // studio follows the project; an own choice, then back (its next session gets "on" either way,
  // so the other tests running at the same time see no change).
  const studio = page.locator("li.preset-item", { has: page.locator("bdi", { hasText: /^studio$/ }) });
  const rc = studio.getByLabel("Remote Control");
  await expect(rc).toHaveValue("project");
  await expect(rc.locator("option:checked")).toHaveText("As the project: on");
  await rc.selectOption("on");
  await expect(rc).toHaveValue("on");
  await rc.selectOption("project"); // put back as the demo had it
  await expect(rc).toHaveValue("project");
});

// 002 US6 (T084; FR-050 to FR-052). The demo (board_demo.py "002 US6" block) puts harbour's brief
// at revision 2, and infra's stopped "Brief walkthrough" started with revision 1. Saving the brief
// only adds revisions, so every width may save; the member tick is put back as it was.
const briefOf = (page: Page) => page.getByRole("region", { name: "Project brief" });

test("the project brief (owner): save, a reference document, a member's tick (FR-050, FR-051)", async ({ page }, info) => {
  await signIn(page, "/#/p/harbour/settings");
  const brief = briefOf(page);
  await expect(brief.getByText(/^Revision .*\d.*, saved .* by .*owner/)).toBeVisible();
  const box = brief.getByLabel("Instructions");
  await expect(box).toHaveValue(/ferry tickets/);
  await box.fill(`Harbour sells ferry tickets. Say 'crossing', never 'trip'. (${info.project.name})`);
  const before = (await (await page.request.get("/api/v1/projects/harbour/brief")).json()) as { revision: number };
  await brief.getByRole("button", { name: "Save the brief" }).click();
  await expect(brief.getByRole("status")).toHaveText("Saved.");
  await expect(brief.getByText(new RegExp(`^Revision \\u2068${before.revision + 1}\\u2069`))).toBeVisible();
  // A reference document: added with its size, then removed after asking.
  const name = `glossary-${info.project.name}.md`;
  await brief.getByLabel("Add a reference document").setInputFiles({ name, mimeType: "text/markdown", buffer: Buffer.from("crossing: one ferry ride\n") });
  const doc = brief.locator("li.brief-doc", { hasText: name });
  await expect(doc).toContainText(/\d+\s*(B|byte)/);
  await expect(doc.locator("bdi")).toHaveAttribute("dir", "ltr");
  await doc.getByRole("button", { name: `Remove ${iso(name)}` }).click();
  await doc.getByRole("button", { name: "Remove", exact: true }).click(); // the confirmation's
  await expect(doc).toHaveCount(0);
  // The tick is what the service saved; put back as it was.
  const infra = page.locator("li.preset-item", { has: page.locator("bdi", { hasText: /^infra$/ }) });
  const tick = infra.getByLabel("Give it the project brief");
  const was = await tick.isChecked();
  await tick.click();
  await expect(tick).toBeChecked({ checked: !was });
  const r = await page.request.get("/api/v1/projects/harbour");
  const { members } = (await r.json()) as { members: { name: string; brief: boolean }[] };
  expect(members.find((m) => m.name === "infra")?.brief).toBe(!was);
  await tick.click();
  await expect(tick).toBeChecked({ checked: was });
  await noOverflow(page);
  await axeClean(page);
});

test("a save over someone else's newer brief keeps both until you choose (FR-050)", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "one race is enough");
  await signIn(page, "/#/p/harbour/settings");
  const brief = briefOf(page);
  const box = brief.getByLabel("Instructions");
  await expect(box).toHaveValue(/ferry tickets/);
  // Another board saves first, through the service.
  const me = (await (await page.request.get("/api/v1/me")).json()) as { csrf: string };
  const now = (await (await page.request.get("/api/v1/projects/harbour/brief")).json()) as { revision: number };
  const put = await page.request.put("/api/v1/projects/harbour/brief", {
    data: { instructions: "Saved elsewhere.", base_revision: now.revision },
    headers: { "x-rubban-csrf": me.csrf },
  });
  expect(put.status()).toBe(200);
  await box.fill("Mine, typed here.");
  await brief.getByRole("button", { name: "Save the brief" }).click();
  await expect(brief.getByRole("alert")).toContainText("Someone saved the brief after you opened it");
  await expect(brief.getByRole("region", { name: "The brief as saved now" })).toHaveText("Saved elsewhere.");
  await expect(box).toHaveValue("Mine, typed here."); // nothing of yours is lost
  await axeClean(page);
  await brief.getByRole("button", { name: "Save mine over it" }).click();
  await expect(brief.getByRole("status")).toHaveText("Saved.");
  const saved = (await (await page.request.get("/api/v1/projects/harbour/brief")).json()) as { instructions: string };
  expect(saved.instructions).toBe("Mine, typed here.");
});

test("a conversation started with an older brief says so, and what resuming means (FR-052)", async ({ page }) => {
  await signIn(page, "/#/p/harbour");
  const r = await page.request.get("/api/v1/projects/harbour/conversations?member=infra");
  const { items } = (await r.json()) as { items: { id: string; title: string }[] };
  const id = items.find((i) => i.title === "Brief walkthrough")?.id;
  expect(id).toBeTruthy();
  await page.goto(`/#/c/${id}`);
  const notice = page.locator(".brief-outdated");
  await expect(notice).toContainText(/Started with an older brief: revision ⁨1⁩/);
  await expect(notice).toContainText("may keep following its first instructions until the session compacts its context");
  await axeClean(page);
});

test("Arabic: the brief editor and the older-brief notice, right to left, axe clean", async ({ page }) => {
  const ar = JSON.parse(
    (await import("node:fs")).readFileSync(new URL("../../../i18n/ar/board.json", import.meta.url), "utf-8"),
  ) as { brief: { title: string; instructions: string; add_doc: string } };
  await prefer(page, "ar");
  await signIn(page, "/#/p/harbour/settings"); // the sign-in page's language is the browser's
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  const brief = page.getByRole("region", { name: ar.brief.title });
  await expect(brief.getByLabel(ar.brief.instructions)).toBeVisible();
  await expect(brief.getByLabel(ar.brief.add_doc)).toBeVisible();
  await noOverflow(page);
  await axeClean(page);
  const r = await page.request.get("/api/v1/projects/harbour/conversations?member=infra");
  const { items } = (await r.json()) as { items: { id: string; title: string }[] };
  await page.goto(`/#/c/${items.find((i) => i.title === "Brief walkthrough")?.id}`);
  await expect(page.locator(".brief-outdated")).toBeVisible();
  await noOverflow(page);
  await axeClean(page);
});

// 002 US7 (T087, Codex G006-6): search's space filter sends `space=` and finds only that space's
// projects. The demo's "Client work" holds atlas, which has none of harbour's words.
test("search filtered by space finds only that space's projects (FR-061)", async ({ page }) => {
  await signIn(page, "/#/search?q=pricing");
  await expect(page.locator(".search-hit").first()).toBeVisible();
  await page.getByRole("combobox", { name: /^Space/ }).selectOption({ label: "Client work" });
  await expect(page.getByRole("combobox", { name: /^Project/ }).locator("option")).toHaveText(["All projects", "atlas"]);
  const asked = page.waitForRequest((r) => r.url().includes("/api/v1/search?") && r.url().includes("space=client-work"));
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await asked;
  await expect(page).toHaveURL(/space=client-work/);
  await expect(page.getByRole("main").getByRole("status")).toHaveText("Nothing found.");
  await expect(page.locator(".search-hit")).toHaveCount(0);
  await noOverflow(page);
  await axeClean(page);
});

// 002 US8 (T090; FR-070 to FR-072). The demo (board_demo.py "002 US8" block) allows studio's
// copies, and infra's stopped "Certificate check" ran in its own copy "cert-check".
test("a conversation in its own copy is labelled, and its record says the copy is yours (FR-072)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/history/infra");
  const row = item(page, "Certificate check");
  await expect(row.locator(".copy-tag")).toHaveText(`In its own copy: ${iso("cert-check")}`);
  await row.locator("a.conv-row").click();
  await expect(page.locator(".conversation-sub .copy-tag")).toHaveText(`In its own copy: ${iso("cert-check")}`);
  await expect(page.locator(".copy-yours")).toContainText("The copy is yours: Rubban never deletes, merges or cleans it.");
  await expect(page.locator(".copy-yours bdi")).toHaveText(/\/infra\/\.claude\/worktrees\/cert-check$/); // where it is
  await noOverflow(page);
  await axeClean(page);
});

test("own copy is offered only where allowed, with where Claude Code will create it (FR-070, FR-071)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/history/docs");
  await page.getByRole("button", { name: "New conversation", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("radio", { name: /Plan first/ })).toBeVisible();
  await expect(dialog.getByRole("radio", { name: /In its own copy/ })).toHaveCount(0); // docs: not allowed
  await page.keyboard.press("Escape");
  await page.goto("/#/p/harbour/history/studio");
  await page.getByRole("button", { name: "New conversation", exact: true }).click();
  await dialog.getByRole("radio", { name: /In its own copy/ }).check();
  await dialog.getByLabel("Copy name").fill("try-this");
  const where = dialog.locator(".copy-where");
  await expect(where.locator("bdi")).toHaveAttribute("dir", "ltr");
  await expect(where.locator("bdi")).toHaveText(/\/studio\/\.claude\/worktrees\/try-this$/);
  await expect(where).toContainText("Claude Code creates it, not Rubban.");
  await noOverflow(page);
  await axeClean(page);
  await page.keyboard.press("Escape"); // looked at, never started here
});

test("allowing separate copies: said first, confirmed, then turned off again (FR-070)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/settings");
  const billing = page.locator("li.preset-item", { has: page.locator("bdi", { hasText: /^billing$/ }) });
  const tick = billing.getByLabel("Allow separate working copies");
  await expect(tick).not.toBeChecked();
  await tick.click();
  await expect(billing.getByText(/create folders inside this member's repository/)).toBeVisible();
  await expect(tick).not.toBeChecked(); // nothing saved before the confirmation
  await billing.getByRole("button", { name: "Allow separate copies" }).click();
  await expect(tick).toBeChecked();
  const r = await page.request.get("/api/v1/projects/harbour");
  expect(((await r.json()) as { members: { name: string; worktrees: boolean }[] }).members.find((m) => m.name === "billing")?.worktrees).toBe(true);
  await tick.click(); // off needs no confirmation
  await expect(tick).not.toBeChecked();
});

test("Arabic at every width: the copy label, the copy is yours, and the copy option, axe clean", async ({ page }) => {
  const ar = JSON.parse(
    (await import("node:fs")).readFileSync(new URL("../../../i18n/ar/board.json", import.meta.url), "utf-8"),
  ) as { copy: { in_copy: string; slug: string }; new: { open: string } };
  await prefer(page, "ar");
  await signIn(page, "/#/p/harbour/history/infra");
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  await expect(item(page, "Certificate check").locator(".copy-tag")).toContainText(iso("cert-check"));
  await item(page, "Certificate check").locator("a.conv-row").click();
  await expect(page.locator(".copy-yours")).toBeVisible();
  await noOverflow(page);
  await axeClean(page);
  await page.goto("/#/p/harbour/history/studio");
  await page.getByRole("button", { name: ar.new.open, exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("radio", { name: new RegExp(ar.copy.in_copy) }).check();
  await dialog.getByLabel(ar.copy.slug).fill("try-this");
  await expect(dialog.locator(".copy-where bdi")).toHaveText(/try-this$/); // an LTR island in RTL text
  await noOverflow(page);
  await axeClean(page);
  await page.keyboard.press("Escape");
});

// 012 T029/T035 (US3, US5; SC-002): the Agents page at phone width, on a service of its own: add
// an agent through the folder picker (no path typed), edit it, archive it, remove it (records
// kept). Each step is the service's answer, read back from the page.
test("012: the owner adds, edits, archives and removes an agent from the Agents page at phone width", async ({ page }, info) => {
  test.skip(!info.project.name.startsWith("phone"), "the phone-width flow");
  test.setTimeout(120_000);
  const svc = await freshProject(page, 2, "org");
  try {
    await page.goto(`${svc.base}/org/settings/agents`);
    await expect(page.getByRole("heading", { level: 1, name: say("en", "agents.title") })).toBeVisible();
    const card = (name: string) => page.locator("li.agent-card", { has: page.getByRole("heading", { level: 3, name, exact: true }) });
    await expect(card("alpha")).toBeVisible();
    await expect(card("alpha").locator(".observation, .thread-record-note").first()).toBeVisible(); // observed, or said not yet
    // Add beta: picked, never typed.
    await page.getByRole("button", { name: say("en", "agents.add") }).click();
    const picker = page.locator(".agent-add li.scan-folder");
    await picker.getByRole("button", { name: say("en", "wizard.folders.browse") }).click();
    await picker.locator(".folder-picker").getByRole("button", { name: "beta" }).click();
    await picker.locator(".folder-picker").getByRole("button", { name: say("en", "agents.add_here") }).click();
    const editor = page.locator(".agent-add section.agent-editor");
    await expect(editor.getByLabel(say("en", "agent_editor.name"))).toHaveValue("beta");
    await editor.getByLabel(say("en", "agent_editor.role")).fill("Docs");
    await page.locator(".agent-add").getByRole("button", { name: say("en", "agents.add") }).click();
    await expect(card("beta")).toContainText("Docs");
    await noOverflow(page);
    await axeClean(page);
    // Edit its role.
    await card("beta").getByRole("button", { name: say("en", "presets.edit") }).click();
    await card("beta").getByLabel(say("en", "agent_editor.role")).fill("API docs");
    await card("beta").getByRole("button", { name: say("en", "organise.save") }).click();
    await expect(card("beta")).toContainText("API docs");
    // Archive it: listed under Archived agents.
    await card("beta").getByRole("button", { name: say("en", "agents.archive") }).click();
    await card("beta").locator(".confirm").getByRole("button", { name: say("en", "agents.archive") }).click();
    const archived = page.locator("section.settings-section", { has: page.getByRole("heading", { level: 2, name: say("en", "agents.archived") }) });
    await expect(archived.getByRole("heading", { level: 3, name: "beta" })).toBeVisible();
    // Remove it, its records kept (the default of the two choices).
    await archived.getByRole("button", { name: say("en", "agents.remove") }).click();
    await expect(archived.getByRole("radio", { name: say("en", "agents.records_keep") })).toBeChecked();
    await expect(archived.getByRole("radio", { name: say("en", "agents.records_clear") })).not.toBeChecked();
    await archived.locator(".confirm").getByRole("button", { name: say("en", "agents.remove") }).click();
    await expect(page.getByRole("heading", { level: 3, name: "beta" })).toHaveCount(0);
    await expect(card("alpha")).toBeVisible();
  } finally {
    await svc.stop();
  }
});
