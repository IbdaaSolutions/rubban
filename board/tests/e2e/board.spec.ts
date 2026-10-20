// The chat-first board end to end (spec US6, FR-088 to FR-099; earlier US4/US5 behaviour kept).
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { HAS_TTYD, hook, iso } from "./demo";

const PASSWORD = "demo-password-123"; // test-only, from tests/fixtures/board_demo.py

async function signIn(page: Page, user = "owner", path = "/#/p/harbour") {
  await page.goto(path);
  await page.getByLabel("Username").fill(user);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.locator("header.header")).toBeVisible();
}

const nav = (page: Page) => page.getByRole("navigation", { name: "Conversations" });
const needsYou = (page: Page) => nav(page).locator("section", { has: page.locator("#needs-you") });
const agents = (page: Page) => nav(page).locator("section", { has: page.locator("#agents-heading") });
const agentRow = (page: Page, name: string) =>
  agents(page).locator("a.thread-row", { has: page.locator(".thread-row-name", { hasText: new RegExp(`^${name}$`) }) });

async function openAccount(page: Page) {
  await page.getByRole("button", { name: "Account and settings" }).click();
}

async function asPhone(page: Page) {
  return (page.viewportSize()?.width ?? 1440) < 640; // two panes from 40rem
}

test.beforeEach(async ({ page }) => {
  await page.goto("/");
  // Start every test in English, system theme, for the owner (preferences persist).
  const r = await page.request.post("/api/v1/auth/login", { data: { username: "owner", password: PASSWORD } });
  const { csrf } = (await r.json()) as { csrf: string };
  await page.request.patch("/api/v1/me", { data: { locale: "en", theme: "system" }, headers: { "x-rubban-csrf": csrf } });
  await page.request.post("/api/v1/auth/logout", { headers: { "x-rubban-csrf": csrf } });
});

test("signed out: nothing shown without sign-in", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
  expect((await page.request.get("/api/v1/cards")).status()).toBe(401);
});

test("needs you first, with the reason; the header and title count it (FR-089)", async ({ page }) => {
  await signIn(page);
  const needs = needsYou(page);
  await expect(needs.locator("a.thread-row", { hasText: "site" })).toContainText(/Wants permission to use \p{Cf}*Bash/u);
  const billing = needs.locator("a.thread-row", { hasText: "billing" });
  await expect(billing).toContainText("Rate limit reached"); // the action card's words (T090 I-1)
  await expect(billing.locator(".status")).toHaveClass(/status-failed/); // a failure, never calm (FR-096)
  await expect(page.locator(".pill-attention")).toHaveText(/\u2068\d+\u2069 needs? you/);
  await expect(page).toHaveTitle(/^\(\u2068\d+\u2069\) \u2068Rubban\u2069$/);
});

test("agents keep workspace order and show state as shape + word (FR-088)", async ({ page }) => {
  await signIn(page);
  await expect(agents(page).locator(".thread-row-name")).toHaveText(["app", "site", "infra", "studio", "docs", "billing"]);
  const app = agentRow(page, "app");
  await expect(app.locator(".status svg")).toBeAttached();
  await expect(app.locator(".status")).toContainText("Working"); // the word, for screen readers too
});

// Maintainer report (2026-10-20): a working agent could be neither followed nor stopped from the
// board. Its header now offers Interrupt (one Esc, never while it asks) and its own Claude app link,
// read from the session's startup banner (research E17; the demo agent prints a made-up one).
test("a working agent: Interrupt and its own Open in Claude app link in the header", async ({ page }) => {
  await signIn(page, "owner", "/#/p/harbour/t/app");
  const head = page.locator(".thread-head");
  await expect(head.getByRole("button", { name: "Interrupt" })).toBeEnabled();
  const open = head.getByRole("link", { name: /Open in Claude app/ });
  await expect(open).toHaveAttribute("href", "https://claude.ai/code/session_demoapp00000");
  await expect(open).toHaveAttribute("target", "_blank");
  // Every header action stays on screen at every width: the row wraps instead of running off.
  const width = page.viewportSize()?.width ?? 0;
  for (const action of await head.locator(".thread-actions > *").all()) {
    const box = await action.boundingBox();
    expect(box && box.x >= 0 && box.x + box.width <= width).toBe(true);
  }
  // Waiting on you: Interrupt stays, switched off, and says why.
  await page.goto("/#/p/harbour/t/site");
  await expect(head.getByRole("button", { name: "Interrupt" })).toBeDisabled();
  await expect(page.getByText(/Esc would answer its question/)).toBeVisible();
});

// D-27: Remote Control is the owner's opt-in. The demo turns it on for the project and off for
// docs, whose session was started without it: no link at all, not even the Claude app's list.
test("a session started without Remote Control offers no Claude app link", async ({ page }) => {
  await signIn(page, "owner", "/#/p/harbour/t/docs");
  const head = page.locator(".thread-head");
  await expect(head.getByRole("heading", { name: "docs" })).toBeVisible();
  await expect(head.getByRole("link", { name: /Open in Claude app/ })).toHaveCount(0);
  // Per conversation: it can be turned on in the running session, with what that does said. Its
  // state is unknown until the service has read docs' pane (first reads are spread across ticks),
  // so the menu is opened again until it says off.
  await expect(async () => {
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: "More" }).click();
    await expect(page.getByRole("button", { name: "Turn on Remote Control" })).toBeVisible({ timeout: 1000 });
  }).toPass({ timeout: 20_000 });
  await expect(page.getByRole("link", { name: /Open Claude sessions/ })).toHaveCount(0);
  await expect(page.locator("#rc-on-why")).toBeVisible();
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
  expect(results.violations, JSON.stringify(results.violations.map((v) => [v.id, v.nodes[0]?.target]))).toEqual([]);
  // docs' session gives no signal, so it is not known to be idle: offered, but off, saying why
  // (the naming dialog itself: tests/unit/live-refresh.test.tsx).
  await expect(page.getByRole("button", { name: "Turn on Remote Control" })).toBeDisabled();
  await page.keyboard.press("Escape");
  // The new-conversation choice starts from what docs' next session would get: off.
  await page.getByRole("button", { name: "New conversation", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("checkbox", { name: /Reachable from the Claude app/ })).not.toBeChecked();
  await expect(dialog.getByLabel("Name on claude.ai and in the Claude app")).toHaveCount(0);
  // Ticked, it may be named for this launch: one line of visible text, said if not.
  await dialog.getByRole("checkbox", { name: /Reachable from the Claude app/ }).check();
  const rcName = dialog.getByLabel("Name on claude.ai and in the Claude app");
  await expect(rcName).toHaveAttribute("placeholder", "docs");
  await rcName.fill("x".repeat(81));
  await expect(dialog.getByRole("status")).toHaveText(`Use ${iso("80")} characters or fewer.`);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  const named = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
  expect(named.violations, JSON.stringify(named.violations.map((v) => [v.id, v.nodes[0]?.target]))).toEqual([]);
  await page.keyboard.press("Escape"); // looked at, never started here
  await page.goto("/#/p/harbour/t/infra");
  // Started with it: on, so it can be turned off; the header says so, with where that was read
  // and how long ago (Constitution V, R9).
  await expect(page.locator(".thread-head .thread-rc")).toBeVisible();
  await expect(page.locator(".thread-head .thread-rc-age")).toHaveText(/^\u2068session screen\u2069, \u2068(now|\d+ seconds? ago)\u2069$/);
  await page.getByRole("button", { name: "More" }).click();
  await expect(page.getByRole("button", { name: "Turn off Remote Control" })).toBeVisible();
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "New conversation", exact: true }).click();
  await expect(page.getByRole("dialog").getByRole("checkbox", { name: /Reachable from the Claude app/ })).toBeChecked();
});

test("live: a session's state follows its hooks without its row moving", async ({ page }) => {
  await signIn(page);
  const site = agentRow(page, "site");
  await expect(site.locator(".status")).toHaveClass(/status-waiting_on_me/);
  const before = await agents(page).locator(".thread-row-name").allTextContents();
  // Approving the dialog makes Claude Code run the tool: PreToolUse arrives through rub-hook.
  hook("site", { hook_event_name: "PreToolUse", prompt_id: "p2", tool_name: "Bash" });
  await expect(site.locator(".status")).toHaveClass(/status-working/, { timeout: 2000 }); // SC-005
  expect(await agents(page).locator(".thread-row-name").allTextContents()).toEqual(before);
  await expect(needsYou(page).locator("a.thread-row", { hasText: "site" })).toHaveCount(0);
  hook("site", {
    hook_event_name: "PermissionRequest",
    prompt_id: "p2",
    tool_name: "Bash",
    tool_input: { command: 'echo "demo command" > demo.txt' }, // what the stand-in dialog shows
  });
  await expect(site.locator(".status")).toHaveClass(/status-waiting_on_me/); // back for the next run
});

test("an agent conversation: send, see it once, read the reply; drafts survive navigation (FR-090, FR-091)", async ({ page }, info) => {
  await signIn(page, "owner", "/#/p/harbour/t/studio");
  await expect(page.getByRole("heading", { level: 1, name: "studio" })).toBeVisible();
  const box = page.getByPlaceholder(`Message ${iso("studio")}`);
  const text = `Draft the banner ${info.project.name}-${Date.now()}`;
  await box.fill(text);
  await page.getByRole("button", { name: "Send", exact: true }).click();
  const log = page.getByRole("log", { name: `Conversation with ${iso("studio")}` });
  await expect(log.locator(".message-mine", { hasText: text })).toHaveCount(1);
  await expect(page.getByRole("status").filter({ hasText: "Sent to the session." })).toBeVisible();
  // The demo agent answers through the real rub-hook path; its reply lands in this thread.
  await expect(log.locator(".message-agent").last()).toContainText(text, { timeout: 10_000 });
  // A draft is kept when you look elsewhere and come back.
  await box.fill("unsent draft");
  await page.goto("/#/p/harbour/t/room");
  await page.goto("/#/p/harbour/t/studio");
  await expect(page.getByPlaceholder(`Message ${iso("studio")}`)).toHaveValue("unsent draft");
  await page.getByPlaceholder(`Message ${iso("studio")}`).fill("");
});

test("the room: @ picker, chips, everyone, and the lead's reply (FR-094)", async ({ page }) => {
  await signIn(page, "owner", "/#/p/harbour/t/room");
  const box = page.getByPlaceholder(/Message the lead/);
  await box.fill("@inf");
  await expect(page.getByRole("option", { name: /@infra/ })).toHaveAttribute("aria-selected", "true");
  await box.press("Enter"); // the keyboard picks from the combobox (FR-094)
  await expect(box).toHaveValue("infra "); // the typed @token became the name, plus a chip
  await expect(page.getByRole("button", { name: `Remove ${iso("infra")}` })).toBeVisible();
  await page.getByRole("button", { name: "@ Mention" }).click();
  await page.getByRole("option", { name: "Everyone" }).click();
  await expect(page.getByRole("button", { name: `Remove ${iso("Everyone")}` })).toBeVisible(); // replaces @infra
  await expect(page.getByRole("button", { name: `Remove ${iso("infra")}` })).toHaveCount(0);
  await page.getByRole("button", { name: `Remove ${iso("Everyone")}` }).click();
  await box.fill("@sit");
  await page.getByRole("option", { name: /@site/ }).click();
  const question = `pricing status? ${Date.now()}`;
  await box.fill(question);
  await page.getByRole("button", { name: "Send to the lead" }).click();
  const log = page.getByRole("log", { name: `Conversation with ${iso("Lead")}` });
  const mine = log.locator(".message-mine", { hasText: question });
  await expect(mine).toHaveCount(1);
  await expect(mine).toContainText("@site");
  await expect(log.locator(".message-lead").last()).toContainText("would ask site", { timeout: 10_000 });
});

test("the terminal opens only on request, over the board, and closes back to the thread (FR-092)", async ({ page }) => {
  await signIn(page, "owner", "/#/p/harbour/t/studio");
  const open = page.getByRole("button", { name: "Terminal", exact: true });
  test.skip(!HAS_TTYD, "ttyd is not installed here");
  await expect(open).toBeVisible(); // after live data
  await open.click();
  await expect(page).toHaveURL(/#\/p\/harbour\/t\/studio\/terminal$/);
  const frame = page.locator("iframe.terminal-frame");
  await expect(frame).toBeVisible();
  const wide = (page.viewportSize()?.width ?? 0) >= 1344;
  if (wide) {
    await expect(page.locator("aside.terminal-drawer")).toBeVisible();
    await expect(page.getByRole("log", { name: `Conversation with ${iso("studio")}` }).or(page.getByText("No messages yet."))).toBeVisible(); // still beside it
  } else {
    await expect(page.locator("dialog.terminal-sheet[open]")).toBeVisible();
  }
  await page.getByRole("button", { name: "Close terminal" }).click();
  await expect(page).toHaveURL(/#\/p\/harbour\/t\/studio$/);
  await expect(page.locator("#open-terminal")).toBeFocused();
  // Closing steps back: Back now leaves the thread, it never reopens the terminal.
  await page.goBack();
  await expect(page.locator("iframe.terminal-frame")).toHaveCount(0);
  await page.goForward();
  await expect(page).toHaveURL(/#\/p\/harbour\/t\/studio$/);
  // Back also closes it, and focus returns to the button.
  await open.click();
  await expect(frame).toBeVisible();
  await page.goBack();
  await expect(page.locator("iframe.terminal-frame")).toHaveCount(0);
  await expect(page.locator("#open-terminal")).toBeFocused();
  if (wide) {
    // On the drawer, Esc on the page closes it (inside the terminal Esc stays the terminal's).
    await open.click();
    await page.getByRole("button", { name: "Close terminal" }).focus();
    await page.keyboard.press("Escape");
    await expect(page.locator("iframe.terminal-frame")).toHaveCount(0);
  }
});

test("phone: list, then conversation, with a compact header (SC-011)", async ({ page }) => {
  test.skip(!(await asPhone(page)), "phone layout only");
  await signIn(page);
  const header = await page.locator("header.header").boundingBox();
  expect(header?.height ?? 999).toBeLessThanOrEqual(64);
  await expect(nav(page)).toBeVisible();
  await expect(needsYou(page)).toBeInViewport(); // what needs you is on the first screen
  await agentRow(page, "studio").click();
  await expect(page.getByRole("heading", { level: 1, name: "studio" })).toBeVisible();
  await expect(nav(page)).toBeHidden();
  await page.getByRole("link", { name: /Conversations/ }).click();
  await expect(nav(page)).toBeVisible();
});

test("ready to review clears only for the user who opened it", async ({ page, browser }, info) => {
  const a = `viewer-a-${info.project.name}`;
  const b = `viewer-b-${info.project.name}`;
  const r = await page.request.post("/api/v1/auth/login", { data: { username: "owner", password: PASSWORD } });
  const { csrf } = (await r.json()) as { csrf: string };
  for (const u of [a, b]) {
    await page.request.post("/api/v1/users", { data: { username: u, password: PASSWORD }, headers: { "x-rubban-csrf": csrf } });
  }
  await page.request.post("/api/v1/auth/logout", { headers: { "x-rubban-csrf": csrf } });
  await signIn(page, a);
  const infra = () => agentRow(page, "infra");
  await expect(infra().locator(".status")).toHaveClass(/status-ready_to_review/);
  await infra().click();
  await expect(page.getByRole("heading", { level: 1, name: "infra" })).toBeVisible();
  await page.goto("/#/p/harbour"); // phones show the list on its own screen
  await expect(infra().locator(".status")).toHaveClass(/status-idle/); // opened = reviewed (FR-042)
  const other = await browser.newPage();
  await signIn(other, b);
  await expect(agentRow(other, "infra").locator(".status")).toHaveClass(/status-ready_to_review/);
  await other.close();
});

test("no accessibility violations (WCAG 2.1 AA), light and dark", async ({ page }) => {
  // Measure settled colours: with reduced motion the board has no transitions mid-switch.
  await page.emulateMedia({ reducedMotion: "reduce" });
  await signIn(page);
  for (const theme of ["Light", "Dark"]) {
    await openAccount(page);
    await page.getByRole("radio", { name: theme }).check();
    await page.keyboard.press("Escape");
    const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
    expect(results.violations, JSON.stringify(results.violations.map((v) => [v.id, v.nodes[0]?.target]))).toEqual([]);
  }
});

test("theme choice survives a reload (FR-095)", async ({ page }) => {
  await signIn(page);
  await openAccount(page);
  await page.getByRole("radio", { name: "Dark" }).check();
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
});

test("no horizontal scroll at this width", async ({ page }) => {
  await signIn(page, "owner", "/#/p/harbour/t/room");
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
});

test("a long Remote Control name shrinks in the header, never widening the page", async ({ page }) => {
  const long = "Harbour release review for the billing and site migration, with the whole team!!";
  expect(long).toHaveLength(80);
  await page.routeWebSocket("**/api/v1/live", (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((m) => server.send(m));
    server.onMessage((m) => {
      if (typeof m !== "string") return ws.send(m);
      const data = JSON.parse(m) as { type?: string; cards?: Record<string, unknown>[] };
      if (data.type === "cards")
        for (const c of data.cards ?? [])
          if (c.name === "app")
            Object.assign(c, { remote_control: c.remote_control ?? { url: "https://claude.ai/code", kind: "generic" }, remote_control_name: long });
      ws.send(JSON.stringify(data));
    });
  });
  await signIn(page, "owner", "/#/p/harbour/t/app");
  const rc = page.locator(".thread-head .thread-rc");
  await expect(rc).toBeVisible();
  await expect(rc.locator(".visually-hidden")).toHaveText(`Remote Control on. Its name on claude.ai and in the Claude app: ${iso(long)}`);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
  const box = await rc.boundingBox();
  expect((box?.x ?? 0) + (box?.width ?? 0)).toBeLessThanOrEqual(page.viewportSize()?.width ?? 0);
});

test("Arabic: right-to-left, no English UI text, names stay left-to-right", async ({ page }) => {
  await signIn(page);
  await openAccount(page);
  await page.locator("#lang").selectOption("ar");
  await page.keyboard.press("Escape");
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  await expect(page.locator(".wordmark")).toHaveText("ربّان");
  const en = (await (await page.request.get("/i18n/en/board.json")).json()) as Record<string, unknown>;
  const ar = (await (await page.request.get("/i18n/ar/board.json")).json()) as Record<string, unknown>;
  const same = new Set<string>(); // key names and brands are the same in both: not English UI text
  const collect = (o: unknown) => {
    if (typeof o === "string") same.add(o);
    else if (o && typeof o === "object") Object.values(o).forEach(collect);
  };
  collect(ar);
  const phrases: string[] = [];
  const walk = (o: unknown) => {
    if (typeof o === "string") {
      if (/[A-Za-z]{4,}/.test(o) && !o.includes("{{") && !/Claude|Rubban/.test(o) && !same.has(o)) phrases.push(o);
    } else if (o && typeof o === "object") Object.values(o).forEach(walk);
  };
  walk(en);
  const ui = await page.locator("header, nav, .thread-head, .composer, .thread-record-note").allInnerTexts();
  for (const p of phrases) for (const text of ui) expect(text, p).not.toContain(p);
  await expect(page.locator("a.thread-row bdi[dir='ltr']").first()).toBeVisible(); // agent names
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
  expect(results.violations.map((v) => v.id)).toEqual([]);
});

test("sign out from the account menu", async ({ page }) => {
  await signIn(page);
  await openAccount(page);
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
  expect((await page.request.get("/api/v1/me")).status()).toBe(401);
});

test("system theme follows the device setting", async ({ page }) => {
  await signIn(page);
  const bg = () => page.evaluate(() => getComputedStyle(document.body).backgroundColor);
  await page.emulateMedia({ colorScheme: "dark" });
  await expect.poll(bg).toBe("rgb(12, 21, 28)"); // --bg, dark
  await page.emulateMedia({ colorScheme: "light" });
  await expect.poll(bg).toBe("rgb(238, 242, 243)"); // --bg, light
});

test("removing a user asks first", async ({ page }, info) => {
  const name = `remove-me-${info.project.name}`;
  const r = await page.request.post("/api/v1/auth/login", { data: { username: "owner", password: PASSWORD } });
  const { csrf } = (await r.json()) as { csrf: string };
  await page.request.post("/api/v1/users", { data: { username: name, password: PASSWORD }, headers: { "x-rubban-csrf": csrf } });
  await page.request.post("/api/v1/auth/logout", { headers: { "x-rubban-csrf": csrf } });
  await signIn(page);
  await openAccount(page);
  await page.getByRole("button", { name: "Users" }).click();
  const row = page.getByRole("row", { name: new RegExp(name) });
  await row.getByRole("button", { name: "Remove" }).click();
  await expect(row).toContainText(`Remove ${iso(name)}?`);
  await row.getByRole("button", { name: "Cancel" }).click();
  await row.getByRole("button", { name: "Remove" }).click();
  await row.getByRole("button", { name: "Remove" }).click(); // confirm
  await expect(page.getByRole("status")).toHaveText(`${iso(name)} was removed.`);
  await expect(page.getByRole("row", { name: new RegExp(name) })).toHaveCount(0);
});

test("a malformed address never blanks the board", async ({ page }) => {
  await signIn(page, "owner", "/#/p/harbour/t/%E0%A4%A");
  await expect(page.locator("header.header")).toBeVisible();
  // An address that cannot be read is just an unknown place: Home, never a blank board.
  await expect(page.getByRole("heading", { level: 1, name: "Projects" })).toBeVisible();
});

test("a session waiting on you: the action card names the tool and offers the answers (FR-100)", async ({ page }) => {
  await signIn(page, "owner", "/#/p/harbour/t/site");
  const card = page.getByRole("region", { name: /\u2068site\u2069 wants permission to use \u2068Bash\u2069/ });
  await expect(card).toBeVisible();
  await expect(card.locator(".action-command")).toHaveText('echo "demo command" > demo.txt'); // as the dialog shows it
  await expect(card.getByRole("button", { name: "Allow once" })).toBeVisible();
  await expect(card.getByRole("button", { name: "Deny" })).toBeVisible();
  await expect(page.getByLabel(`Message to ${iso("site")}`)).toBeDisabled(); // answer first; the box says why
  await expect(page.getByText("No messages yet.")).toBeVisible(); // empty is said, never a blank pane
  await expect(page.getByText("Write below to start.")).toHaveCount(0); // no contradicting invitation
});

// Maintainer report (2026-10-20): an empty conversation was a blank pane. It says it is empty and
// how to start, with the box in view, at every width. (The demo enables writing from the board, so
// the turned-off notice is proved in the unit tests.)
test("an empty conversation says so and how to start, the box in view", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await signIn(page, "owner", "/#/p/atlas/t/backend"); // idle, and nothing ever written to it
  await expect(page.getByRole("heading", { level: 1, name: "backend" })).toBeVisible();
  await expect(page.getByText("No messages yet.")).toBeInViewport();
  await expect(page.getByText("Write below to start.")).toBeInViewport();
  await expect(page.getByPlaceholder(`Message ${iso("backend")}`)).toBeInViewport();
  await expect(page.locator(".thread-record-note")).toContainText("as Claude Code reports them"); // kept
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
  expect(results.violations, JSON.stringify(results.violations.map((v) => [v.id, v.nodes[0]?.target]))).toEqual([]);
});

test("every thread is labelled as a record, phones included (Constitution VI)", async ({ page }) => {
  await signIn(page, "owner", "/#/p/harbour/t/studio");
  await expect(page.locator(".thread-record-note")).toBeVisible();
  await expect(page.locator(".thread-record-note")).toContainText("as Claude Code reports them");
});

test("Esc closes the topmost layer only: the @ picker, not the terminal drawer", async ({ page }) => {
  test.skip((page.viewportSize()?.width ?? 0) < 1344, "the drawer is a wide-screen layout");
  await signIn(page, "owner", "/#/p/harbour/t/room");
  const open = page.getByRole("button", { name: "Terminal", exact: true });
  test.skip(!HAS_TTYD, "ttyd is not installed here");
  await expect(open).toBeVisible(); // after live data
  await open.click();
  await expect(page.locator("aside.terminal-drawer")).toBeVisible();
  const box = page.getByPlaceholder(/Message the lead/);
  await box.fill("@");
  await expect(page.getByRole("listbox")).toBeVisible();
  await box.press("Escape");
  await expect(page.getByRole("listbox")).toHaveCount(0);
  await expect(page.locator("aside.terminal-drawer")).toBeVisible(); // still open
  await box.fill("");
  await page.getByRole("button", { name: "Close terminal" }).click();
});

test("a session with no signal needs you too (FR-104)", async ({ page }) => {
  await signIn(page);
  await expect(needsYou(page).locator("a.thread-row", { hasText: "docs" })).toBeVisible();
});

test("a thread says where its state comes from, and how old it is, phones included (Constitution V)", async ({ page }) => {
  await signIn(page, "owner", "/#/p/harbour/t/site");
  const observed = page.locator(".thread-sub .thread-age");
  await expect(observed).toBeVisible();
  await expect(observed).toHaveText(/^\u2068Claude Code \(.+\)\u2069, \u2068.+\u2069$/);
  await page.goto("/#/p/harbour/t/docs");
  await expect(page.locator(".thread-sub .thread-age")).toHaveText(/^\u2068process check\u2069, \u2068.+\u2069$/);
});

test("sign-in puts the cursor in Username", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByLabel("Username")).toBeFocused();
});

test("message snippets read from their own start in either direction", async ({ page }) => {
  await signIn(page);
  const snippet = nav(page).locator(".thread-row-snippet").first();
  await expect(snippet).toHaveCSS("unicode-bidi", "plaintext");
});

test("Ctrl+] leaves the terminal for its Close button; touch screens get the key bar", async ({ page }) => {
  await signIn(page, "owner", "/#/p/harbour/t/studio");
  const open = page.getByRole("button", { name: "Terminal", exact: true });
  test.skip(!HAS_TTYD, "ttyd is not installed here");
  await expect(open).toBeVisible(); // after live data
  await open.click();
  const frame = page.locator("iframe.terminal-frame");
  await expect(frame).toBeVisible();
  await expect(page.locator(".terminal-title")).toHaveText(`Terminal of ${iso("studio")}`); // one sentence (XI)
  await expect.poll(() => frame.evaluate((f: HTMLIFrameElement) => typeof (f.contentWindow as unknown as { term?: { input?: unknown } }).term?.input)).toBe("function");
  await page.frameLocator("iframe.terminal-frame").locator(".xterm").click();
  await page.keyboard.press("Control+BracketRight");
  await expect(page.getByRole("button", { name: "Close terminal" })).toBeFocused();
  const keys = page.getByRole("toolbar", { name: /keys/i });
  if (await asPhone(page)) await expect(keys).toBeVisible();
  else if ((page.viewportSize()?.width ?? 0) >= 1344) await expect(keys).toBeHidden();
});

test("a clear or a setting that fails says so (akhiq T090 cycle 4)", async ({ page }) => {
  // billing has an action card showing (its failed turn): the failure must show anyway (cycle 5).
  await signIn(page, "owner", "/#/p/harbour/t/billing");
  await page.route("**/api/v1/threads/billing?*", (r) => (r.request().method() === "DELETE" ? r.fulfill({ status: 500, body: "{}" }) : r.fallback()));
  await page.getByRole("button", { name: "More" }).click();
  await page.getByRole("button", { name: "Clear this conversation" }).click();
  await page.getByRole("button", { name: "Clear this conversation" }).click(); // confirm
  await expect(page.getByRole("alert").filter({ hasText: "The conversation was not cleared. Try again." })).toBeVisible();
  await page.route("**/api/v1/me", (r) => (r.request().method() === "PATCH" ? r.fulfill({ status: 500, body: "{}" }) : r.fallback()));
  await openAccount(page);
  await page.getByRole("radio", { name: "Dark" }).check();
  await expect(page.getByRole("status").filter({ hasText: "Not saved" })).toBeVisible();
});

test("offline, the header shows only Reconnecting, never last-known counts (akhiq T090 cycle 5)", async ({ page }) => {
  // The feed is cut mid-session, with cards already on screen, and refused while reconnecting.
  let live = true;
  const feeds: { close: () => Promise<void> }[] = [];
  await page.routeWebSocket("**/api/v1/live", (ws) => {
    if (!live) return void ws.close();
    feeds.push(ws);
    ws.connectToServer();
  });
  await signIn(page);
  await expect(page.locator(".header .pill", { hasText: /need/ })).toBeVisible(); // live: counted
  live = false;
  for (const ws of feeds) await ws.close();
  await expect(page.getByText("Reconnecting…")).toBeVisible();
  await expect(page.locator(".header .pill", { hasText: /All clear|need/ })).toHaveCount(0);
  await expect(page).toHaveTitle("Rubban"); // the tab title drops the count too (cycle 6)
});

test("failures read as sentences: terminal and users list (akhiq T090 cycle 5)", async ({ page }) => {
  await signIn(page, "owner", "/#/p/harbour/t/studio");
  // A terminal that cannot start: a sentence, not a raw error body in a frame.
  await page.route("**/term/**", (r) => r.fulfill({ status: 503, contentType: "application/json", body: '{"error":{"code":"terminal_unavailable","params":{}}}' }));
  const open = page.getByRole("button", { name: "Terminal", exact: true });
  test.skip(!HAS_TTYD, "ttyd is not installed here");
  await expect(open).toBeVisible(); // after live data
  await open.click();
  await expect(page.getByRole("alert").filter({ hasText: "The terminal could not start" })).toBeVisible();
  await expect(page.locator("iframe.terminal-frame")).toHaveCount(0);
  await page.getByRole("button", { name: "Close terminal" }).click();
  // A users list that cannot load says so, never an empty table.
  await page.route("**/api/v1/users", (r) => (r.request().method() === "GET" ? r.fulfill({ status: 500, body: "{}" }) : r.fallback()));
  await page.goto("/#/users");
  await expect(page.getByRole("status").filter({ hasText: "Something went wrong" })).toBeVisible();
});
