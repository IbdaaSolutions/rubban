// History end to end (002 US1, T039; FR-004, FR-005, FR-080): date groups in English and Arabic,
// at phone, foldable and desktop widths, axe AA clean. The demo seeds past conversations on
// earlier days (tests/fixtures/board_demo.py): app 1, 3 and 40 days ago; site (Arabic text)
// 2 days ago; infra 75 days ago (shortened by retention); the lead 6 days ago; "retired", a
// member no longer configured, 20 days ago; 55 for docs from 9 days ago (more than one page).
// Each running session is its member's current conversation. Seeded conversations carry the
// lifecycle events `rub up` would record; "Header colours" (site, never bound) has none, so its
// state reads "source unknown" (Constitution V).
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { iso } from "./demo";

const PASSWORD = "demo-password-123"; // test-only, from tests/fixtures/board_demo.py

async function signIn(page: Page, path = "/#/p/harbour") {
  await page.goto(path);
  await page.getByLabel("Username").fill("owner");
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.locator("header.header")).toBeVisible();
}

/** Start in this language (preferences persist per user). */
async function prefer(page: Page, locale: string) {
  await page.goto("/");
  const r = await page.request.post("/api/v1/auth/login", { data: { username: "owner", password: PASSWORD } });
  const { csrf } = (await r.json()) as { csrf: string };
  await page.request.patch("/api/v1/me", { data: { locale, theme: "system" }, headers: { "x-rubban-csrf": csrf } });
  await page.request.post("/api/v1/auth/logout", { headers: { "x-rubban-csrf": csrf } });
}

test.beforeEach(async ({ page }) => {
  await prefer(page, "en");
});

const group = (page: Page, label: string) =>
  page.locator("section.date-group", { has: page.getByRole("heading", { level: 2, name: label, exact: true }) });
const row = (page: Page, title: string) => page.locator("a.conv-row", { hasText: title });

/** The month group a seeded conversation belongs in, named by the browser's own locale data,
 * from the conversation's own last activity as the service reports it. */
async function monthOf(page: Page, query: string, title: string): Promise<string> {
  const r = await page.request.get(`/api/v1/projects/harbour/conversations?${query}`);
  const { items } = (await r.json()) as { items: { title: string; last_activity_at: string }[] };
  const at = items.find((i) => i.title === title)?.last_activity_at;
  expect(at, title).toBeTruthy();
  return page.evaluate((stamp) => {
    const when = new Date(stamp);
    const sameYear = when.getFullYear() === new Date().getFullYear();
    return new Intl.DateTimeFormat(document.documentElement.lang, {
      calendar: "gregory",
      timeZone: "UTC",
      month: "long",
      ...(sameYear ? {} : { year: "numeric" }),
    }).format(new Date(Date.UTC(when.getFullYear(), when.getMonth(), 15, 12)));
  }, at as string);
}

async function noOverflow(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
}

async function axeClean(page: Page) {
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
  expect(results.violations, JSON.stringify(results.violations.map((v) => [v.id, v.nodes[0]?.target]))).toEqual([]);
}

test("a member's history: running first, then date groups and months (FR-004)", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await signIn(page, "/#/p/harbour/t/app");
  await page.getByRole("link", { name: "History", exact: true }).click();
  await expect(page).toHaveURL(/#\/p\/harbour\/history\/app$/);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(`Conversations with ${iso("app")}`);
  const groups = page.locator("section.date-group h2");
  await expect(groups.first()).toHaveText("Running now"); // the running one is listed first
  const running = group(page, "Running now").locator("a.conv-row");
  await expect(running).toHaveCount(1);
  await expect(running).toContainText("Running"); // the word, not only a colour or a shape
  await expect(running.locator(".status svg")).toBeAttached();
  await expect(group(page, "Previous 7 days")).toContainText("Fix the flaky login test");
  const month = await monthOf(page, "member=app", "Upgrade the database driver");
  await expect(group(page, month).locator("a.conv-row")).toHaveText([/Upgrade the database driver/]);
  await expect(row(page, "Upgrade the database driver")).toContainText("Stopped");
  await noOverflow(page);
  await axeClean(page);
});

test("the lead's history and the whole project's (FR-004, FR-005)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/history/room");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Conversations with the lead");
  await expect(group(page, "Previous 7 days")).toContainText("Release plan for version 2");
  await page.goto("/#/p/harbour/history");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("All conversations");
  await showAll(page, "Show older conversations"); // older than the first page of 50
  const infra = await monthOf(page, "member=infra", "Staging certificate renewal");
  const old = row(page, "Staging certificate renewal");
  await expect(group(page, infra).locator("a.conv-row", { hasText: "Staging certificate renewal" })).toHaveCount(1);
  await expect(old.locator("bdi[dir='ltr']")).toHaveText("infra"); // who it was with: an LTR island
  await noOverflow(page);
});

/** Page in older conversations until there are none left. */
async function showAll(page: Page, label: string) {
  await expect(page.locator("a.conv-row").first()).toBeVisible(); // the first page is in
  await expect(page.getByRole("button", { name: label })).toBeVisible(); // the demo has more than one
  const more = page.getByRole("button", { name: label });
  while (await more.isVisible()) {
    const before = await page.locator("a.conv-row").count();
    await more.click();
    await expect.poll(() => page.locator("a.conv-row").count()).toBeGreaterThan(before);
  }
}

for (const [locale, words] of [
  ["en", { older: "Show older conversations", former: "Former members", tag: "Former member", unknown: "source unknown", cli: "rub command",
    pruned: "Older messages were removed by the retention setting." }],
  ["ar", { older: "اعرض محادثات أقدم", former: "أعضاء سابقون", tag: "عضو سابق", unknown: "المصدر غير معروف", cli: "أمر rub",
    pruned: "حُذفت الرسائل الأقدم بحسب إعداد مدة الاحتفاظ." }],
] as const) {
  test(`${locale}: paging, former members, the retention notice and the state's source`, async ({ page }) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    await prefer(page, locale);
    // Paging (FR-004): docs has 55 past conversations and a running one; pages hold 50.
    await signIn(page, "/#/p/harbour/history/docs");
    await expect(page.locator("a.conv-row")).toHaveCount(50);
    await page.getByRole("button", { name: words.older }).click();
    await expect(page.locator("a.conv-row")).toHaveCount(56);
    await expect(page.getByRole("button", { name: words.older })).toHaveCount(0);
    await expect(row(page, "Docs fix 55")).toHaveCount(1);
    // Every state says where it came from; nothing observed reads as unknown, never as a guess.
    await expect(page.locator(".conv-row-observed").first()).toContainText(words.cli);
    await page.goto("/#/p/harbour/history/site");
    await expect(row(page, "Header colours").locator(".conv-row-observed")).toHaveText(words.unknown);
    await noOverflow(page);
    await axeClean(page);
    // A removed member's conversations stay listed, apart (FR-005).
    await page.goto("/#/p/harbour/history");
    await showAll(page, words.older);
    const former = page.locator("section.date-group", { has: page.locator("#history-former") });
    await expect(former.locator("h2")).toHaveText(words.former);
    await expect(former.locator("a.conv-row")).toHaveCount(1);
    await expect(former.locator("a.conv-row")).toContainText("Old export tool");
    await expect(former.locator(".conv-tag")).toHaveText(words.tag);
    await expect(former.locator("bdi[dir='ltr']")).toHaveText("retired");
    await noOverflow(page);
    await axeClean(page);
    await page.goto("/#/p/harbour/history/retired");
    await expect(page.locator(".history-note")).toContainText("retired");
    await expect(row(page, "Old export tool").locator(".conv-tag")).toHaveText(words.tag);
    // A record shortened by retention says so (FR-006).
    await page.goto("/#/p/harbour/history/infra");
    await row(page, "Staging certificate renewal").click();
    await expect(page.locator(".thread-notice")).toHaveText(words.pruned);
    await expect(page.locator(".conversation-observed")).toContainText(words.cli);
    await noOverflow(page);
    await axeClean(page);
  });
}

test("a past conversation opens as a record of replies (US1 scenario 2)", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await signIn(page, "/#/p/harbour/history/app");
  await row(page, "Upgrade the database driver").click();
  await expect(page).toHaveURL(/#\/c\/[^/]+$/);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Upgrade the database driver");
  await expect(page.locator(".thread-record-note", { hasText: "A record of replies" })).toBeVisible();
  await expect(page.locator(".conversation-state-note")).toHaveText(/stopped/);
  await expect(page.getByRole("log")).toContainText("Upgrade the database driver to the latest release.");
  await expect(page.getByRole("log")).toContainText("one deprecated call replaced");
  await expect(page.getByRole("link", { name: "Go to the live conversation" })).toHaveCount(0);
  await noOverflow(page);
  await axeClean(page);
  // Back leads to the history it came from.
  await page.getByRole("link", { name: "History" }).click();
  await expect(page).toHaveURL(/#\/p\/harbour\/history\/app$/);
  // The running conversation has its live thread one action away.
  await group(page, "Running now").locator("a.conv-row").click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Add a GET /prices endpoint with tests.");
  await page.getByRole("link", { name: "Go to the live conversation" }).click();
  await expect(page).toHaveURL(/#\/p\/harbour\/t\/app$/);
  await expect(page.getByRole("heading", { level: 1, name: "app" })).toBeVisible();
});

test("Arabic: groups and months from locale data, right to left, axe clean", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await prefer(page, "ar");
  await signIn(page, "/#/p/harbour/history/site");
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(`المحادثات مع ${iso("site")}`);
  await expect(page.locator("section.date-group h2").first()).toHaveText("تعمل الآن");
  await expect(group(page, "الأيام السبعة الماضية")).toContainText("Pricing page copy in Arabic");
  // Rows mirror: the state shape sits at the reading start, on the right in Arabic.
  const first = page.locator("a.conv-row").first();
  const icon = await first.locator(".conv-row-icon").boundingBox();
  const title = await first.locator(".conv-row-title").boundingBox();
  expect(icon && title && icon.x > title.x).toBe(true);
  await noOverflow(page);
  await axeClean(page);
  await page.goto("/#/p/harbour/history/app");
  const month = await monthOf(page, "member=app", "Upgrade the database driver");
  await expect(group(page, month)).toContainText("Upgrade the database driver");
  await expect(row(page, "Upgrade the database driver")).toContainText("متوقفة");
  await row(page, "Upgrade the database driver").click();
  await expect(page.locator(".thread-record-note", { hasText: "سجلّ الردود" })).toBeVisible();
  await noOverflow(page);
  await axeClean(page);
});

/** Write to studio (idle) through the board's API, as the composer would, and wait until it has
 * answered, so later specs find it idle again. */
async function writeToStudio(page: Page, text: string) {
  const me = (await (await page.request.get("/api/v1/me")).json()) as { csrf: string };
  const cards = (await (await page.request.get("/api/v1/cards")).json()) as { cards: { id: string; name: string; lane: string }[] };
  const studio = cards.cards.find((c) => c.name === "studio");
  expect(studio).toBeTruthy();
  const r = await page.request.post(`/api/v1/cards/${studio?.id}/compose`, {
    data: { text },
    headers: { "x-rubban-csrf": me.csrf },
  });
  expect(r.status()).toBeLessThan(300);
}

async function studioSettled(page: Page) {
  await expect
    .poll(async () => {
      const cards = (await (await page.request.get("/api/v1/cards")).json()) as { cards: { name: string; lane: string }[] };
      return cards.cards.find((c) => c.name === "studio")?.lane;
    }, { timeout: 15_000 })
    .not.toBe("working");
}

test("an open record follows the live session, with no reload (G003, Constitution V)", async ({ page }, info) => {
  await signIn(page, "/#/p/harbour/history/studio");
  await group(page, "Running now").locator("a.conv-row").click();
  await expect(page).toHaveURL(/#\/c\/[^/]+$/);
  const text = `History follows ${info.project.name} ${Date.now()}`;
  await writeToStudio(page, text);
  await expect(page.getByRole("log")).toContainText(text, { timeout: 10_000 });
  await expect(page.locator(".thread-notice", { hasText: "Couldn't refresh" })).toHaveCount(0);
  await studioSettled(page);
});

test("a failed refresh keeps the list but says it is not current (G003)", async ({ page }, info) => {
  await signIn(page, "/#/p/harbour/history/app");
  await expect(row(page, "Fix the flaky login test")).toBeVisible();
  await page.route("**/api/v1/projects/*/conversations*", (route) => route.fulfill({ status: 500, body: "{}" }));
  await writeToStudio(page, `Refresh probe ${info.project.name} ${Date.now()}`);
  const note = page.locator(".thread-notice", { hasText: "Couldn't refresh: what is shown was last updated" });
  await expect(note).toBeVisible({ timeout: 10_000 });
  await expect(row(page, "Fix the flaky login test")).toBeVisible(); // the last data stays, labelled
  await page.unroute("**/api/v1/projects/*/conversations*");
  await studioSettled(page);
  await expect(note).toHaveCount(0, { timeout: 10_000 }); // the next change refreshes it again
});

// The demo's running app conversation, titled by the first thing the user sent it (FR-032).
const HOLDER = "Add a GET /prices endpoint with tests.";

// 002 US2 (T051), the parts that change nothing: every demo session holds its folder, so a start
// or a related conversation is refused there before anything launches. The flows that do start
// and stop sessions run once, last, in zz-actions.spec.ts.
for (const [locale, w] of [
  ["en", { open: "New conversation", title: `New conversation with ${iso("app")}`, plan: "Plan first", start: "Start",
    held: "is running in this folder", openHolder: "Open that conversation",
    stopFirst: "Stop it first", stopAgain: "Stop it and try again", cancel: "Cancel",
    expired: "Can't be resumed: Claude Code no longer keeps this conversation.",
    related: "Start a related conversation", resume: "Resume", stop: "Stop the conversation",
    confirmStop: "Stop this conversation?", branch: "Branch into a new conversation",
    available: "Can probably be resumed: Claude Code still keeps this conversation.",
    neverBound: "Can't be resumed: Rubban never learned which Claude Code session it was." }],
  ["ar", { open: "محادثة جديدة", title: `محادثة جديدة مع ${iso("app")}`, plan: "التخطيط أولًا", start: "ابدأ",
    held: "في هذا المجلد", openHolder: "افتح تلك المحادثة",
    stopFirst: "أوقفها أولًا", stopAgain: "أوقفها وحاول مجددًا", cancel: "إلغاء",
    expired: "لا يمكن استئنافها: لم يعد Claude Code يحتفظ بهذه المحادثة.",
    related: "ابدأ محادثة مرتبطة بها", resume: "استأنف", stop: "أوقف المحادثة",
    confirmStop: "أتريد إيقاف هذه المحادثة؟", branch: "تفرّع إلى محادثة جديدة",
    available: "يُرجَّح أنه يمكن استئنافها: ما زال Claude Code يحتفظ بهذه المحادثة.",
    neverBound: "لا يمكن استئنافها: لم يعرف ربّان قطّ أيّ جلسة Claude Code كانت." }],
] as const) {
  test(`${locale}: a new conversation in a held folder is refused, with its ways out (US2)`, async ({ page }) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    await prefer(page, locale);
    await signIn(page, "/#/p/harbour/t/app");
    const opener = page.getByRole("button", { name: w.open, exact: true });
    await opener.click();
    const dialog = page.getByRole("dialog", { name: w.title });
    await expect(dialog).toBeVisible();
    await dialog.getByRole("radio", { name: new RegExp(w.plan) }).check();
    await noOverflow(page);
    await axeClean(page);
    await dialog.getByRole("button", { name: w.start, exact: true }).click();
    const refusal = dialog.getByRole("alert");
    await expect(refusal).toContainText(w.held, { timeout: 10_000 });
    await expect(refusal).toContainText(iso(HOLDER)); // which conversation holds it, by its title
    await expect(refusal.getByRole("link", { name: w.openHolder })).toHaveAttribute("href", /^#\/c\/.+/);
    // The notice is the one way on: no Start that would be refused again, one Cancel.
    await expect(dialog.getByRole("button", { name: w.start, exact: true })).toHaveCount(0);
    await expect(dialog.getByRole("button", { name: w.cancel, exact: true })).toHaveCount(1);
    await refusal.getByRole("button", { name: w.stopFirst }).click();
    await expect(refusal.getByRole("button", { name: w.stopAgain })).toBeFocused(); // asks first
    await expect(dialog.getByRole("button", { name: w.start, exact: true })).toHaveCount(0);
    await expect(dialog.getByRole("button", { name: w.cancel, exact: true })).toHaveCount(1);
    await noOverflow(page);
    await axeClean(page);
    await refusal.getByRole("button", { name: w.cancel }).click(); // nothing was stopped
    await page.keyboard.press("Escape");
    await expect(dialog).toHaveCount(0);
    await expect(opener).toBeFocused();
    // The holder is still running: the service says so, not the board.
    const r = await page.request.get("/api/v1/projects/harbour/conversations?member=app");
    const { items } = (await r.json()) as { items: { running: boolean }[] };
    expect(items.filter((i) => i.running)).toHaveLength(1);
  });

  test(`${locale}: why a conversation can't be resumed, and stopping asks first (US2)`, async ({ page }) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    await prefer(page, locale);
    await signIn(page, "/#/p/harbour/history/app");
    await row(page, "Upgrade the database driver").click();
    // The demo's sessions leave nothing Claude Code could resume: said, with the way forward.
    await expect(page.locator(".conversation-resumable")).toHaveText(w.expired);
    await expect(page.getByRole("button", { name: w.resume, exact: true })).toHaveCount(0);
    await page.getByRole("button", { name: w.related }).click();
    await expect(page.locator(".conversation-actions").getByRole("alert")).toContainText(w.held, { timeout: 10_000 });
    await noOverflow(page);
    await axeClean(page);
    // A running conversation: Stop, after a confirmation that can be declined.
    await page.goto("/#/p/harbour/history/app");
    await page.locator("section.date-group").first().locator("a.conv-row").click();
    await page.getByRole("button", { name: w.stop, exact: true }).click();
    await expect(page.getByText(w.confirmStop)).toBeVisible();
    await axeClean(page);
    await page.getByRole("button", { name: w.cancel, exact: true }).click();
    await expect(page.getByRole("button", { name: w.stop, exact: true })).toBeVisible();
  });

  test(`${locale}: resumable is a probability; never bound says why (US2)`, async ({ page }) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    await prefer(page, locale);
    // Seeded with a transcript where Claude Code keeps it: probably resumable, both ways offered.
    await signIn(page, "/#/p/harbour/history/app");
    await row(page, "Rate limiting for the public API").click();
    await expect(page.locator(".conversation-resumable")).toHaveText(w.available);
    await expect(page.getByRole("button", { name: w.resume, exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: w.branch, exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: w.related })).toHaveCount(0);
    await noOverflow(page);
    await axeClean(page);
    // Never bound to a Claude Code session: nothing to resume, and the way forward instead.
    await page.goto("/#/p/harbour/history/site");
    await row(page, "Header colours").click();
    await expect(page.locator(".conversation-resumable")).toHaveText(w.neverBound);
    await expect(page.getByRole("button", { name: w.resume, exact: true })).toHaveCount(0);
    await expect(page.getByRole("button", { name: w.branch, exact: true })).toHaveCount(0);
    await expect(page.getByRole("button", { name: w.related })).toBeVisible();
    await noOverflow(page);
    await axeClean(page);
  });
}
