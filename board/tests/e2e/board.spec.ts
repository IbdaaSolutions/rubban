// The board end to end: the deck, the rail and the thread (005 US2 to US4, US7; earlier 001/002
// behaviour kept). The demo's seeded states are in tests/fixtures/board_demo.py's docstring.
import { expect, test, type Locator, type Page } from "@playwright/test";

import {
  axeClean,
  compose,
  HAS_GH,
  HAS_TTYD,
  hook,
  iso,
  layoutOf,
  noOverflow,
  paneFolder,
  PASSWORD,
  prefer,
  rewriteCards,
  say,
  settled,
  signIn,
} from "./demo";
import { sizeText } from "../../src/components/numbers";

const exact = (name: string) => new RegExp(`^${name}$`);
// The rail beside a thread (768 px and up; a phone has the deck instead).
const rail = (page: Page) => page.getByRole("navigation", { name: "Conversations", exact: true });
const railNeeds = (page: Page) => rail(page).locator("section", { has: page.locator("#needs-you") });
const railAgents = (page: Page) => rail(page).locator("section", { has: page.locator("#agents-heading") });
const agentRow = (page: Page, name: string) =>
  railAgents(page).locator("a.agent-row", { has: page.locator(".thread-row-name", { hasText: exact(name) }) });
// The deck at #/p/<project>: a tile per agent, and the Needs you band above them.
const tile = (page: Page, name: string) => page.locator("li.tile", { has: page.locator(`h3[id="tile-${name}"]`) });
const band = (page: Page) => page.locator("section.band");
const tileNames = (page: Page) => page.locator(".deck-grid .tile-name");
/** A state as glyph + word (StateBadge), never the decorative glyph beside it. */
const badge = (scope: Locator) => scope.locator(".state[data-state]");
const head = (page: Page) => page.locator("section.thread-full > .thread-head");
const MEMBERS = ["app", "site", "infra", "studio", "docs", "billing"];

async function openAccount(page: Page) {
  await page.getByRole("button", { name: "Account and settings" }).click();
}

const isPhone = (page: Page) => layoutOf(page) === "phone";

/** A thread header action: its own button, or, on a phone, the same action inside ⋯. */
async function headerAction(page: Page, name: string): Promise<Locator> {
  if (!isPhone(page)) return head(page).getByRole("button", { name, exact: true });
  await head(page).getByRole("button", { name: "More actions" }).click();
  return head(page).locator(".menu-panel").getByRole("button", { name, exact: true });
}

test.beforeEach(async ({ page }) => {
  // Start every test in English, system theme, for the owner (preferences persist).
  await prefer(page, "en");
});

test("signed out: nothing shown without sign-in", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
  expect((await page.request.get("/api/v1/cards")).status()).toBe(401);
});

test("needs you first, with the reason; the header and title count it (FR-089)", async ({ page }) => {
  await signIn(page); // the deck: the band sits above the team
  const needs = band(page);
  await expect(needs).toBeVisible();
  expect((await needs.boundingBox())?.y ?? 1e9).toBeLessThan((await page.locator(".deck-grid").boundingBox())?.y ?? 0);
  await expect(needs.locator(".perm[data-form=compact]")).toContainText(/site\p{Cf}* wants permission to use \p{Cf}*Bash/u);
  const billing = needs.locator(".band-item", { hasText: "billing" });
  await expect(badge(billing)).toHaveAttribute("data-state", "rate_limited"); // a failure, never calm (FR-096)
  await expect(billing).toContainText("Claude Code reported a usage limit");
  if (!isPhone(page)) {
    await page.goto("/#/p/harbour/t/room");
    await expect(rail(page).locator("section").first()).toHaveAttribute("aria-labelledby", "needs-you");
    // Another session's permission is answerable from the rail, as a compact card (005 FR-008).
    await expect(railNeeds(page).locator(".perm[data-form=compact]")).toContainText(/site\p{Cf}* wants permission to use \p{Cf}*Bash/u);
    const row = railNeeds(page).locator("a.agent-row", { hasText: "billing" });
    await expect(badge(row)).toHaveAttribute("data-state", "rate_limited");
    await expect(row).toContainText("Claude Code reported a usage limit");
  }
  await expect(page.locator(".pill-attention")).toHaveText(/⁨\d+⁩ needs? you/);
  await expect(page).toHaveTitle(/^\(⁨\d+⁩\) ⁨Rubban⁩$/);
});

test("agents keep workspace order and show state as shape + word (FR-088)", async ({ page }) => {
  await signIn(page);
  await expect(tileNames(page)).toHaveText(MEMBERS);
  const app = badge(tile(page, "app"));
  await expect(app).toHaveAttribute("data-state", "working");
  await expect(app.locator("svg")).toBeAttached();
  await expect(app).toContainText("Working"); // the word, for screen readers too
  if (!isPhone(page)) {
    await page.goto("/#/p/harbour/t/room");
    await expect(railAgents(page).locator(".thread-row-name")).toHaveText(MEMBERS);
    const row = badge(agentRow(page, "app"));
    await expect(row).toHaveAttribute("data-state", "working");
    await expect(row.locator("svg")).toBeAttached();
    await expect(row).toContainText("Working");
  }
});

// 005 T021: one observed state per agent, each with its own sentence, source and age.
test("Stopped by a rub command, Stale and Rate-limited, each with where it was observed (T021)", async ({ page }) => {
  // billing's failed turn as Claude Code reports it, through rub-hook (the seed says only "demo").
  hook("billing", { hook_event_name: "StopFailure", prompt_id: "p4", error: "rate_limit" });
  await signIn(page);
  const docs = tile(page, "docs");
  await expect(badge(docs)).toHaveAttribute("data-state", "stopped");
  await expect(badge(docs).locator(".state-word")).toHaveText("Stopped");
  await expect(docs.locator(".tile-last")).toHaveText("Stopped with a rub command");
  const infra = tile(page, "infra");
  await expect(badge(infra)).toHaveAttribute("data-state", "stale");
  await expect(badge(infra).locator(".state-word")).toHaveText("Stale");
  await expect(infra.locator(".tile-last")).toHaveText(/^No signal for ⁨\d+ hours?⁩: state not known$/);
  const billing = tile(page, "billing");
  await expect(badge(billing)).toHaveAttribute("data-state", "rate_limited");
  await expect(badge(billing).locator(".state-word")).toHaveText("Rate-limited");
  if (!isPhone(page)) {
    // The source and its age on the tile (Constitution V); a phone's mini tile leaves them to the thread.
    await expect(docs.locator(".tile-src")).toHaveText(/^⁨rub command⁩, ⁨\d+ minutes ago⁩$/);
    await expect(billing.locator(".tile-src")).toHaveText(/^⁨Claude Code \(StopFailure\)⁩, ⁨.+⁩$/);
  }
  await page.goto("/#/p/harbour/t/docs");
  // Two sentences side by side, never joined in code (XI): why it stopped, and where that was seen.
  await expect(head(page).locator(".thread-detail")).toHaveText("Stopped with a rub command");
  await expect(head(page).locator(".thread-age")).toHaveText(/^⁨rub command⁩, ⁨\d+ minutes ago⁩$/);
  await page.goto("/#/p/harbour/t/billing");
  await expect(head(page).locator(".thread-age")).toContainText("⁨Claude Code (StopFailure)⁩");
});

test("a session waiting on you is never shown Rate-limited (T021)", async ({ page }) => {
  // The waiting session's card as if its last turn had also failed on a usage limit.
  await rewriteCards(page, (c) => {
    if (c.name === "site") Object.assign(c, { error: true, reason: "rate_limit" });
  });
  await signIn(page);
  await expect(badge(tile(page, "site"))).toHaveAttribute("data-state", "waiting_on_me");
  await expect(page.locator(".state[data-state=rate_limited]", { hasText: "site" })).toHaveCount(0);
  await expect(tile(page, "site")).not.toContainText("Rate-limited");
});

test("in greyscale every state still has its own glyph (SC-004)", async ({ page }) => {
  await signIn(page);
  await expect(tileNames(page)).toHaveText(MEMBERS);
  await page.addStyleTag({ content: "html { filter: grayscale(1); }" });
  const glyphs = new Map<string, Set<string>>();
  for (const t of await page.locator(".deck-grid li.tile").all()) {
    const state = (await badge(t).getAttribute("data-state")) ?? "";
    const shape = await badge(t).locator("svg").evaluate((svg) => svg.innerHTML);
    glyphs.set(state, (glyphs.get(state) ?? new Set()).add(shape));
  }
  expect(glyphs.size).toBeGreaterThanOrEqual(5); // the demo's six agents span at least five states
  for (const [state, shapes] of glyphs) expect(shapes.size, state).toBe(1); // one state, one shape
  const all = [...glyphs.values()].map((s) => [...s][0]);
  expect(new Set(all).size).toBe(all.length); // and no two states share one
});

// 005 T032: the team at a glance.
test("the deck: six tiles with word, source and age; the band holds the waiting card; two columns on a phone (T032)", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await signIn(page);
  const words: Record<string, RegExp> = {
    app: /^Working$/,
    site: /^Waiting on me$/,
    infra: /^Stale$/,
    studio: /^(Ready to review|Idle)$/, // reviewed once the owner opens it
    docs: /^Stopped$/,
    billing: /^Rate-limited$/,
  };
  await expect(page.locator(".deck-grid li.tile")).toHaveCount(6);
  for (const [name, word] of Object.entries(words)) {
    const t = tile(page, name);
    await expect(badge(t).locator(".state-word"), name).toHaveText(word);
    await expect(t.locator(".tile-age"), name).toHaveText(/ago$|^now$/);
    if (!isPhone(page)) await expect(t.locator(".tile-src"), name).toHaveText(/^⁨.+⁩, ⁨(.+ ago|now)⁩$/);
  }
  await expect(tile(page, "site")).toHaveClass(/tile--waiting/);
  const perms = band(page).locator(".perm[data-form=compact]");
  await expect(perms).toHaveCount(1);
  await expect(perms).toContainText(/site\p{Cf}* wants permission to use \p{Cf}*Bash/u);
  await expect(perms.getByRole("button", { name: "Allow once" })).toBeVisible();
  if (isPhone(page)) {
    const [a, b, c] = await Promise.all([0, 1, 2].map(async (i) => page.locator(".deck-grid li.tile").nth(i).boundingBox()));
    expect(a && b && c).toBeTruthy();
    expect(Math.abs((a?.y ?? 0) - (b?.y ?? 1))).toBeLessThan(2); // side by side
    expect(b?.x).not.toBe(a?.x);
    expect(c?.y ?? 0).toBeGreaterThan(a?.y ?? 0); // the third starts the next row
  }
  await noOverflow(page);
  await axeClean(page);
});

// Maintainer report (2026-10-20): a working agent could be neither followed nor stopped from the
// board. Its header now offers Interrupt (one Esc, never while it asks) and its own Claude app link,
// from the Remote Control id Claude Code gives the session's hooks (002 research F-rc; the demo
// agent's hooks carry a made-up one).
test("a working agent: Interrupt and its own Open in Claude app link in the header", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/app");
  await expect(await headerAction(page, "Interrupt")).toBeEnabled();
  if (isPhone(page)) await page.keyboard.press("Escape");
  const open = head(page).getByRole("link", { name: /^Open (in Claude app|⁨app⁩ in the Claude app)$/ });
  await expect(open).toBeVisible({ timeout: 15_000 }); // once the demo session's hook has come
  await expect(open).toHaveAttribute("href", "https://claude.ai/code/session_demoapp00000");
  await expect(open).toHaveAttribute("target", "_blank");
  // Every header action stays on screen at every width.
  const width = page.viewportSize()?.width ?? 0;
  for (const action of await head(page).locator(".thread-actions > *:visible").all()) {
    const box = await action.boundingBox();
    expect(box && box.x >= 0 && box.x + box.width <= width).toBe(true);
  }
  // Waiting on you, Interrupt is off and says why: tests/unit/live-refresh.test.tsx.
});

// D-27: Remote Control is the owner's opt-in. The demo turns it on for the project and off for
// docs, whose session (stopped by `rub down`) was started without it: no link, and the Claude app
// part of the session control says why it cannot open (005 FR-020).
test("a session started without Remote Control offers no Claude app link", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/docs");
  await expect(head(page).getByRole("heading", { name: "docs" })).toBeVisible();
  await expect(head(page).getByRole("link", { name: /Claude app/ })).toHaveCount(0);
  const app = head(page).locator(".session-control").getByRole("button", { name: /Claude app/ });
  await expect(app).toHaveAttribute("aria-disabled", "true");
  await expect(app).toHaveAccessibleDescription("The session isn't running.");
  await axeClean(page);
  // The new-conversation choice starts from what docs' next session would get by the settings: off.
  await (await headerAction(page, "New conversation")).click();
  await expect(page.getByRole("dialog").getByRole("checkbox", { name: /Reachable from the Claude app/ })).not.toBeChecked();
  await noOverflow(page);
  await page.keyboard.press("Escape"); // looked at, never started here
  await page.goto("/#/p/harbour/t/studio");
  // Started with it: the header says so, with the Claude Code hook that said it and how long ago
  // (Constitution V), read to assistive technology.
  await expect(head(page).locator(".thread-rc")).toBeVisible({ timeout: 15_000 });
  await expect(head(page).locator(".thread-rc-age")).toHaveText(/^⁨Claude Code \((Notification|Stop|UserPromptSubmit)\)⁩, ⁨(now|\d+ (seconds?|minutes?) ago)⁩$/);
  await (await headerAction(page, "New conversation")).click();
  await expect(page.getByRole("dialog").getByRole("checkbox", { name: /Reachable from the Claude app/ })).toBeChecked();
});

test("live: a session's state follows its hooks without its tile moving", async ({ page }) => {
  await signIn(page);
  const site = badge(tile(page, "site"));
  await expect(site).toHaveAttribute("data-state", "waiting_on_me");
  const before = await tileNames(page).allTextContents();
  // Approving the dialog makes Claude Code run the tool: PreToolUse arrives through rub-hook.
  hook("site", { hook_event_name: "PreToolUse", prompt_id: "p2", tool_name: "Bash" });
  await expect(site).toHaveAttribute("data-state", "working", { timeout: 2000 }); // SC-005
  expect(await tileNames(page).allTextContents()).toEqual(before);
  await expect(band(page).locator(".perm", { hasText: "site" })).toHaveCount(0);
  hook("site", {
    hook_event_name: "PermissionRequest",
    prompt_id: "p2",
    tool_name: "Bash",
    tool_input: { command: 'echo "demo command" > demo.txt' }, // what the stand-in dialog shows
  });
  await expect(site).toHaveAttribute("data-state", "waiting_on_me"); // back for the next run
});

test("an agent conversation: send, see it once, read the reply; drafts survive navigation (FR-090, FR-091)", async ({ page }, info) => {
  await signIn(page, "/#/p/harbour/t/studio");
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
  // Each message says who wrote it and to whom (005 FR-005).
  await expect(log.locator(".message-mine", { hasText: text }).locator(".message-target")).toHaveText("studio");
  // A draft is kept when you look elsewhere and come back.
  await box.fill("unsent draft");
  await page.goto("/#/p/harbour/t/room");
  await page.goto("/#/p/harbour/t/studio");
  await expect(page.getByPlaceholder(`Message ${iso("studio")}`)).toHaveValue("unsent draft");
  await page.getByPlaceholder(`Message ${iso("studio")}`).fill("");
});

test("the room: @ picker, chips, everyone, and the lead's reply (FR-094)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/room");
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
  await signIn(page, "/#/p/harbour/t/studio");
  const open = page.locator("#open-terminal"); // the thread header's Terminal, at every width
  test.skip(!HAS_TTYD, "ttyd is not installed here");
  await expect(open).toBeVisible(); // after live data
  await open.click();
  await expect(page).toHaveURL(/#\/p\/harbour\/t\/studio\/terminal(\?card=[^/]+)?$/);
  const frame = page.locator("iframe.terminal-frame");
  await expect(frame).toBeVisible();
  const wide = (page.viewportSize()?.width ?? 0) >= 1280; // the wide layout (layout.ts)
  if (wide) {
    await expect(page.locator("aside.terminal-drawer")).toBeVisible();
    await expect(page.getByRole("log", { name: `Conversation with ${iso("studio")}` }).or(page.getByText("No messages yet."))).toBeVisible(); // still beside it
  } else {
    await expect(page.locator("dialog.terminal-sheet[open]")).toBeVisible();
  }
  await page.getByRole("button", { name: "Close terminal" }).click();
  await expect(page).toHaveURL(/#\/p\/harbour\/t\/studio$/);
  await expect(open).toBeFocused();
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
  await expect(open).toBeFocused();
  if (wide) {
    // On the drawer, Esc on the page closes it (inside the terminal Esc stays the terminal's).
    await open.click();
    await page.getByRole("button", { name: "Close terminal" }).focus();
    await page.keyboard.press("Escape");
    await expect(page.locator("iframe.terminal-frame")).toHaveCount(0);
  }
});

test("phone: the team, then a conversation, with a compact header and the bottom tabs (SC-011)", async ({ page }) => {
  test.skip(!isPhone(page), "phone layout only");
  await signIn(page);
  const header = await page.locator("header.header").boundingBox();
  expect(header?.height ?? 999).toBeLessThanOrEqual(64);
  await expect(page.locator(".deck-grid")).toBeVisible();
  await expect(band(page)).toBeInViewport(); // what needs you is on the first screen
  await tile(page, "studio").getByRole("link", { name: "studio" }).first().click();
  await expect(page.getByRole("heading", { level: 1, name: "studio" })).toBeVisible();
  await expect(page.locator(".deck-grid")).toHaveCount(0);
  await expect(page.locator(".bottom-tabs")).toBeVisible();
  await head(page).getByRole("link", { name: "Team" }).click(); // the way back up
  await expect(page).toHaveURL(/#\/p\/harbour$/);
  await expect(page.locator(".deck-grid")).toBeVisible();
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
  await signIn(page, undefined, a);
  const studio = (p: Page) => badge(tile(p, "studio"));
  await expect(studio(page)).toHaveAttribute("data-state", "ready_to_review");
  await tile(page, "studio").getByRole("link", { name: "studio" }).first().click();
  await expect(page.getByRole("heading", { level: 1, name: "studio" })).toBeVisible();
  await page.goto("/#/p/harbour");
  await expect(studio(page)).toHaveAttribute("data-state", "idle"); // opened = reviewed (FR-042)
  const other = await browser.newPage();
  await signIn(other, undefined, b);
  await expect(studio(other)).toHaveAttribute("data-state", "ready_to_review");
  await other.close();
});

test("no accessibility violations (WCAG 2.1 AA), light and dark", async ({ page }) => {
  // Measure settled colours: with reduced motion the board has no transitions mid-switch.
  await page.emulateMedia({ reducedMotion: "reduce" });
  await signIn(page);
  for (const path of ["/#/p/harbour", "/#/p/harbour/t/site"]) {
    await page.goto(path);
    await expect(page.locator(".perm").first()).toBeVisible();
    for (const theme of ["Light", "Dark"]) {
      await openAccount(page);
      await page.getByRole("radio", { name: theme }).check();
      await page.keyboard.press("Escape");
      await axeClean(page);
    }
  }
});

test("theme choice survives a reload (FR-095)", async ({ page }) => {
  await signIn(page);
  await openAccount(page);
  await page.getByRole("radio", { name: "Dark" }).check();
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
});

test("no horizontal scroll at this width, on every 005 surface (SC-003)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/room");
  await expect(head(page)).toBeVisible();
  await noOverflow(page);
  for (const [path, ready] of [
    ["/#/", "#queue-needs"],
    ["/#/p/harbour", ".deck-grid"],
    ["/#/p/harbour/t/site", ".perm"],
    ["/#/p/harbour/t/app", ".statusbar"],
  ] as const) {
    await page.goto(path);
    await expect(page.locator(ready).first()).toBeVisible();
    await noOverflow(page);
  }
});

test("a long Remote Control name shrinks in the header, never widening the page", async ({ page }) => {
  const long = "Harbour release review for the billing and site migration, with the whole team!!";
  expect(long).toHaveLength(80);
  await rewriteCards(page, (c) => {
    if (c.name === "app")
      Object.assign(c, { remote_control: { url: "https://claude.ai/code/session_demoapp00000", kind: "session" }, remote_control_name: long });
  });
  await signIn(page, "/#/p/harbour/t/app");
  const rc = head(page).locator(".thread-rc");
  await expect(rc).toBeVisible();
  await expect(rc.locator(".visually-hidden")).toHaveText(`Remote Control on. Its name on claude.ai and in the Claude app: ${iso(long)}`);
  await noOverflow(page);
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
  const same = new Set<string>(); // key names and brands are the same in both: not English UI text (Remote Control is a Claude Code feature name, kept as is)
  const collect = (o: unknown) => {
    if (typeof o === "string") same.add(o);
    else if (o && typeof o === "object") Object.values(o).forEach(collect);
  };
  collect(ar);
  const phrases: string[] = [];
  const walk = (o: unknown) => {
    if (typeof o === "string") {
      if (/[A-Za-z]{4,}/.test(o) && !o.includes("{{") && !/Claude|Rubban|Remote Control/.test(o) && !same.has(o)) phrases.push(o);
    } else if (o && typeof o === "object") Object.values(o).forEach(walk);
  };
  walk(en);
  const surfaces = "header, nav, .deck, .thread-head, .composer, .thread-record-note, .bottom-tabs";
  for (const path of ["/#/p/harbour", "/#/p/harbour/t/studio"]) {
    await page.goto(path);
    await expect(page.locator("header.header")).toBeVisible();
    await expect(page.locator(path.includes("/t/") ? ".thread-head" : ".deck-grid").first()).toBeVisible();
    // UI text only: conversation text (a reply naming `missing.png`, in a dir="auto" block) is
    // the session's own words, never the board's, so it is left out of the check.
    const ui = await page.evaluate((sel) => {
      const quoted = [...document.querySelectorAll<HTMLElement>("[dir=auto]")];
      const was = quoted.map((el) => el.style.display);
      quoted.forEach((el) => (el.style.display = "none"));
      // Only what is on screen: a hidden surface's innerText is its whole text content (the rail is
      // not shown on a phone, yet holds every reply's snippet).
      const texts = [...document.querySelectorAll<HTMLElement>(sel)].filter((el) => el.checkVisibility()).map((el) => el.innerText);
      quoted.forEach((el, i) => (el.style.display = was[i]));
      return texts;
    }, surfaces);
    // Whole words only: a hook's own name ("PermissionRequest") is data, not UI text.
    for (const p of phrases) {
      const word = new RegExp(`(^|[^A-Za-z])${p.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}($|[^A-Za-z])`);
      for (const text of ui) expect(text, p).not.toMatch(word);
    }
  }
  await page.goto("/#/p/harbour");
  await expect(page.locator(".tile-name bdi[dir='ltr']").first()).toBeVisible(); // agent names
  await axeClean(page);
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
  await expect.poll(bg).toBe("rgb(11, 22, 30)"); // --bg, dark (#0b161e)
  await page.emulateMedia({ colorScheme: "light" });
  await expect.poll(bg).toBe("rgb(231, 238, 241)"); // --bg, light (#e7eef1)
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
  await expect(page.getByRole("main").getByRole("status")).toHaveText(`${iso(name)} was removed.`);
  await expect(page.getByRole("row", { name: new RegExp(name) })).toHaveCount(0);
});

test("a malformed address never blanks the board", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/%E0%A4%A");
  await expect(page.locator("header.header")).toBeVisible();
  // An address that cannot be read is just an unknown place: Home, never a blank board.
  await expect(page.getByRole("heading", { level: 1, name: "Projects" })).toBeVisible();
});

test("a session waiting on you: the action card names the tool and offers the answers (FR-100)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/site");
  const card = page.getByRole("region", { name: /⁨site⁩ wants permission to use ⁨Bash⁩/ });
  await expect(card).toBeVisible();
  await expect(card).toHaveAttribute("data-form", "full");
  await expect(card.locator(".action-command")).toHaveText('echo "demo command" > demo.txt'); // as the dialog shows it
  await expect(card.locator(".action-command")).toHaveAttribute("dir", "ltr");
  await expect(card.getByRole("button", { name: "Allow once" })).toBeVisible();
  await expect(card.getByRole("button", { name: "Deny" })).toBeVisible();
  await expect(page.getByLabel(`Message to ${iso("site")}`)).toBeDisabled(); // answer first; the box says why
  await expect(page.getByText("No messages yet.")).toBeVisible(); // empty is said, never a blank pane
  await expect(page.getByText("Write below to start.")).toHaveCount(0); // no contradicting invitation
});

// Maintainer report (2026-10-20): an empty conversation was a blank pane. It says it is empty and
// how to start, with the box in view, at every width. (The demo enables writing from the board, so
// the turned-off notice is proved in the unit tests.) Every demo session that can be written to has
// a record by now, so atlas's backend, never written to, is shown as idle and writable.
test("an empty conversation says so and how to start, the box in view", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await rewriteCards(page, (c) => {
    if (c.name === "backend")
      Object.assign(c, { lane: "idle", reason: null, tool: null, permission: null, composer_available: true, composer_block_reason: null });
  });
  await signIn(page, "/#/p/atlas/t/backend");
  await expect(page.getByRole("heading", { level: 1, name: "backend" })).toBeVisible();
  await expect(page.getByText("No messages yet.")).toBeInViewport();
  await expect(page.getByText("Write below to start.")).toBeInViewport();
  await expect(page.getByPlaceholder(`Message ${iso("backend")}`)).toBeInViewport();
  await expect(page.locator(".thread-record-note")).toContainText("as Claude Code reports them"); // kept
  await noOverflow(page);
  await axeClean(page);
});

test("every thread is labelled as a record, phones included (Constitution VI)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/studio");
  await expect(page.locator(".thread-record-note")).toBeVisible();
  await expect(page.locator(".thread-record-note")).toContainText("as Claude Code reports them");
});

test("Esc closes the topmost layer only: the @ picker, not the terminal drawer", async ({ page }) => {
  test.skip((page.viewportSize()?.width ?? 0) < 1344, "the drawer is a wide-screen layout");
  await signIn(page, "/#/p/harbour/t/room");
  const open = page.locator("#open-terminal");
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

test("a session with no signal needs you too; one Rubban stopped does not (FR-104)", async ({ page }) => {
  await signIn(page);
  const infra = band(page).locator(".band-item", { hasText: "infra" });
  await expect(badge(infra)).toHaveAttribute("data-state", "stale");
  await expect(band(page).locator(".band-item", { hasText: "docs" })).toHaveCount(0); // its own stop, said on its tile
  if (!isPhone(page)) {
    await page.goto("/#/p/harbour/t/room");
    await expect(railNeeds(page).locator("a.agent-row", { hasText: "infra" })).toBeVisible();
    await expect(railNeeds(page).locator("a.agent-row", { hasText: "docs" })).toHaveCount(0);
  }
});

test("a thread says where its state comes from, and how old it is, phones included (Constitution V)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/site");
  const observed = head(page).locator(".thread-sub .thread-age");
  await expect(observed).toBeVisible();
  await expect(observed).toHaveText(/^⁨Claude Code \(.+\)⁩, ⁨.+⁩$/);
  await page.goto("/#/p/harbour/t/docs");
  await expect(head(page).locator(".thread-sub .thread-age")).toHaveText(/⁨rub command⁩, ⁨.+⁩$/);
});

test("sign-in puts the cursor in Username", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByLabel("Username")).toBeFocused();
});

test("message snippets read from their own start in either direction", async ({ page }) => {
  await signIn(page);
  await expect(tile(page, "studio").locator(".tile-last")).toHaveAttribute("dir", "auto");
  if (!isPhone(page)) {
    await page.goto("/#/p/harbour/t/room");
    await expect(rail(page).locator(".thread-row-snippet").first()).toHaveCSS("unicode-bidi", "plaintext");
  }
});

test("Ctrl+] leaves the terminal for its Close button; touch screens get the key bar", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/studio");
  const open = page.locator("#open-terminal");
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
  if (await page.evaluate(() => matchMedia("(pointer: coarse)").matches)) await expect(keys).toBeVisible();
  else await expect(keys).toBeHidden();
});

test("a clear or a setting that fails says so (akhiq T090 cycle 4)", async ({ page }) => {
  // billing has an action card showing (its failed turn): the failure must show anyway (cycle 5).
  await signIn(page, "/#/p/harbour/t/billing");
  await page.route("**/api/v1/threads/billing?*", (r) => (r.request().method() === "DELETE" ? r.fulfill({ status: 500, body: "{}" }) : r.fallback()));
  await page.getByRole("button", { name: "More actions" }).click();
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
  await expect(page.locator(".header").getByText("Reconnecting…")).toBeVisible();
  await expect(page.locator(".header .pill", { hasText: /All clear|need/ })).toHaveCount(0);
  await expect(page).toHaveTitle("Rubban"); // the tab title drops the count too (cycle 6)
  // The bottom tabs drop their count with it.
  if (isPhone(page)) await expect(page.locator(".bottom-tabs .count")).toHaveCount(0);
});

test("failures read as sentences: terminal and users list (akhiq T090 cycle 5)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/studio");
  // A terminal that cannot start: a sentence, not a raw error body in a frame.
  await page.route("**/term/**", (r) => r.fulfill({ status: 503, contentType: "application/json", body: '{"error":{"code":"terminal_unavailable","params":{}}}' }));
  const open = page.locator("#open-terminal");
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

// --- 005 T039: a thread that uses the screen -------------------------------------------------

test("1440: rail, thread and context side by side, the header on one row (T039)", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "the 1440 layout");
  await signIn(page, "/#/p/harbour/t/app");
  const [r, t, c] = await Promise.all(
    [rail(page), page.locator("section.thread-full"), page.locator("aside.context")].map((l) => l.boundingBox()),
  );
  expect(r && t && c).toBeTruthy();
  if (!r || !t || !c) return;
  expect(r.x + r.width).toBeLessThanOrEqual(t.x + 1);
  expect(t.x + t.width).toBeLessThanOrEqual(c.x + 1);
  expect(Math.max(r.y, t.y, c.y)).toBeLessThan(Math.min(r.y + r.height, t.y + t.height, c.y + c.height)); // one row
  // The header is one row: title, state and every action share it.
  const title = await head(page).locator(".thread-title").boundingBox();
  for (const action of await head(page).locator(".thread-actions > *:visible").all()) {
    const box = await action.boundingBox();
    expect(box && title && box.y < title.y + title.height && title.y < box.y + box.height).toBe(true);
  }
  await expect(head(page).locator(".thread-title-row .state[data-state=working]")).toBeVisible();
});

test("1280: the terminal opens as a drawer beside the rail and thread, nothing scrolls sideways (T039, FR-092)", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "the first wide width");
  await page.setViewportSize({ width: 1280, height: 800 });
  await signIn(page, "/#/p/harbour/t/studio/terminal");
  await expect(page.locator(".shell")).toHaveAttribute("data-layout", "wide");
  // The same width that shows the live session pane shows the terminal as a drawer, not a sheet.
  await expect(page.locator("aside.terminal-drawer")).toBeVisible();
  await expect(page.locator("dialog.terminal-sheet")).toHaveCount(0);
  await expect(rail(page)).toBeVisible();
  await expect(page.locator("section.thread-full")).toBeVisible();
  await noOverflow(page);
});

// Maintainer request: at wide widths the live session pane can be hidden; the thread takes its
// width, the header's "Live session" brings it back, and the choice holds for every thread.
test("wide: the live session pane hides and comes back; the choice is kept (T039)", async ({ page }, info) => {
  test.skip(!["desktop", "wide"].includes(info.project.name), "the wide layouts");
  await signIn(page, "/#/p/harbour/t/app");
  const pane = page.locator("aside.context");
  const thread = page.locator("section.thread-full");
  await expect(pane).toBeVisible();
  const before = (await thread.boundingBox())?.width ?? 0;
  const show = head(page).getByRole("button", { name: "Live session" });
  await expect(show).toHaveCount(0); // nothing to bring back while it shows
  await pane.getByRole("button", { name: "Hide the live session" }).click();
  await expect(pane).toHaveCount(0);
  await expect(show).toBeFocused();
  await expect(show).toHaveAttribute("aria-expanded", "false");
  expect((await thread.boundingBox())?.width ?? 0).toBeGreaterThan(before + 100); // the thread takes the width
  await noOverflow(page);
  await axeClean(page);
  // Kept on this device, for every thread.
  await page.reload();
  await expect(head(page).getByRole("heading", { level: 1, name: "app" })).toBeVisible();
  await expect(show).toBeVisible();
  await expect(pane).toHaveCount(0);
  await page.goto("/#/p/harbour/t/studio");
  await expect(head(page).getByRole("heading", { level: 1, name: "studio" })).toBeVisible();
  await expect(pane).toHaveCount(0);
  await show.click();
  await expect(pane).toBeVisible();
  await expect(pane.getByRole("button", { name: "Hide the live session" })).toBeFocused();
  await expect(show).toHaveCount(0);
  await page.reload();
  await expect(pane).toBeVisible();
});

test("2000: messages keep their measure, the extra width goes to the panes (T039, SC-002)", async ({ page }, info) => {
  test.skip(info.project.name !== "wide", "the 2000 layout");
  await signIn(page, "/#/p/harbour/t/room");
  const log = page.getByRole("log", { name: `Conversation with ${iso("Lead")}` });
  await expect(log.locator(".message").first()).toBeVisible();
  const measure = await log.evaluate((el) => {
    const probe = document.createElement("div");
    probe.style.inlineSize = "70ch";
    el.querySelector(".message-body")?.appendChild(probe);
    const w = probe.getBoundingClientRect().width;
    probe.remove();
    return w;
  });
  for (const body of await log.locator(".message-body").all()) {
    expect((await body.boundingBox())?.width ?? 1e9).toBeLessThanOrEqual(measure + 1);
  }
  const rem = await page.evaluate(() => parseFloat(getComputedStyle(document.documentElement).fontSize));
  expect((await rail(page).boundingBox())?.width ?? 0).toBeGreaterThanOrEqual(24 * rem - 1); // --rail-w-wide
  expect((await page.locator("aside.context").boundingBox())?.width ?? 0).toBeGreaterThanOrEqual(700); // FR-004
});

// A reply's table (004 US5) keeps whole words: the reply's text may break anywhere, a cell may
// not, so a short first column is never squeezed letter by letter. A table wider than the card
// takes the card past the reading measure, up to the thread, then scrolls inside its own frame;
// the page never scrolls sideways. Built as Markdown.tsx renders a table (div.md-table > table).
test("a reply's table keeps whole words, may widen its card past the measure, and scrolls in its own frame", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/room");
  const log = page.getByRole("log", { name: `Conversation with ${iso("Lead")}` });
  await expect(log.locator(".message-body").first()).toBeVisible();
  const m = await log.evaluate((el) => {
    const body = el.querySelector(".message-lead .message-body, .message-body");
    if (!body) return null;
    const md = document.createElement("div");
    md.className = "message-text message-md markdown";
    // A long path, which has no place to break: wider than any card.
    const rows = [["Backend", "Website", "Path"], ["Backend", "Website", `/srv/${"segment/".repeat(60)}`]];
    md.innerHTML = `<div class="md-table" tabindex="0"><table><tbody>${rows
      .map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`)
      .join("")}</tbody></table></div>`;
    body.appendChild(md);
    const cell = md.querySelector("td") as HTMLElement;
    const probe = document.createElement("div");
    probe.style.inlineSize = "70ch";
    body.appendChild(probe);
    const measure = probe.getBoundingClientRect().width;
    probe.remove();
    const frame = md.querySelector(".md-table") as HTMLElement;
    const lineHeight = parseFloat(getComputedStyle(cell).lineHeight) || 20;
    return {
      cellLines: Math.round((cell.getBoundingClientRect().height - 8) / lineHeight),
      bodyWidth: body.getBoundingClientRect().width,
      measure,
      threadWidth: (el as HTMLElement).clientWidth,
      scrolls: frame.scrollWidth > frame.clientWidth,
    };
  });
  expect(m).not.toBeNull();
  if (!m) return;
  expect(m.cellLines).toBeLessThanOrEqual(1); // "Backend" on one line, never "Bac / ken / d"
  // Where the thread has room beyond the measure, the table took the card past it.
  if (m.threadWidth > m.measure + 64) expect(m.bodyWidth).toBeGreaterThan(m.measure);
  expect(m.bodyWidth).toBeLessThanOrEqual(m.threadWidth); // up to the thread, no further
  expect(m.scrolls).toBe(true); // the rest scrolls inside the table's own frame
  await noOverflow(page);
});

test("1024: the live session opens as a drawer, Escape closes it and focus returns (T039)", async ({ page }, info) => {
  test.skip(info.project.name !== "tablet", "the split layout at 1024");
  await signIn(page, "/#/p/harbour/t/app");
  await expect(page.locator("aside.context")).toHaveCount(0); // no pane beside the thread here
  const opener = head(page).getByRole("button", { name: "Live session" });
  await opener.click();
  const drawer = page.getByRole("dialog", { name: "Live session" });
  await expect(drawer).toBeVisible();
  await expect(drawer.locator("aside.context")).toContainText(`Live session · ${iso("app")}`);
  await axeClean(page);
  await page.keyboard.press("Escape");
  await expect(drawer).toHaveCount(0);
  await expect(opener).toBeFocused();
});

test("768 to 1279: the thread header fits beside the rail, nothing scrolls sideways (T039, SC-003)", async ({ page }, info) => {
  test.skip(info.project.name !== "tablet", "split widths, set here one by one");
  await signIn(page, "/#/p/harbour/t/infra");
  for (const width of [768, 900, 1100, 1279]) {
    await page.setViewportSize({ width, height: 800 });
    await page.reload();
    await expect(page.locator(".shell")).toHaveAttribute("data-layout", "split");
    await expect(head(page).getByRole("group", { name: `Session of ${iso("infra")}` })).toBeVisible();
    // The name is never clipped to nothing, and the page never scrolls sideways.
    expect(await page.locator("#thread-title").evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
    await noOverflow(page);
  }
});

test("360 and 390: the header holds only the session control and ⋯ (T039)", async ({ page }, info) => {
  test.skip(!["phone", "phone-390"].includes(info.project.name), "the phone widths");
  await signIn(page, "/#/p/harbour/t/app"); // working: Interrupt is offered, from ⋯
  await expect(head(page).locator(".session-control")).toBeVisible();
  const shown = head(page).locator(".thread-actions > *:visible");
  await expect(shown).toHaveCount(2);
  await expect(shown.nth(0)).toHaveClass(/session-control/);
  await expect(shown.nth(1)).toHaveClass(/menu/);
  await head(page).getByRole("button", { name: "More actions" }).click();
  const menu = head(page).locator(".menu-panel");
  await expect(menu.getByRole("link", { name: "History" })).toBeVisible();
  await expect(menu.getByRole("button", { name: "New conversation" })).toBeVisible();
  await expect(menu.getByRole("button", { name: "Interrupt" })).toBeVisible();
  await noOverflow(page);
});

// --- 005 T051: a workbench around each session ------------------------------------------------

test("tabs: three open and close without stopping anything (T051)", async ({ page }) => {
  test.skip(layoutOf(page) !== "wide", "tabs from 1280px");
  const sent: string[] = [];
  page.on("request", (r) => {
    if (r.method() !== "GET" && /\/api\/v1\//.test(r.url()) && !/\/opened$/.test(r.url())) sent.push(`${r.method()} ${r.url()}`);
  });
  await signIn(page, "/#/p/harbour/t/app");
  await expect(page.getByRole("heading", { level: 1, name: "app" })).toBeVisible();
  for (const thread of ["studio", "site"]) {
    await page.goto(`/#/p/harbour/t/${thread}`);
    await expect(page.getByRole("heading", { level: 1, name: thread })).toBeVisible();
  }
  const tabs = page.getByRole("navigation", { name: "Open conversations" }).locator("a.tab-link");
  await expect(tabs).toHaveText([/app/, /studio/, /site/]);
  await expect(tabs.nth(2)).toHaveAttribute("aria-current", "page");
  // Each tab's name says its state too (FR-012).
  await expect(tabs.nth(2)).toHaveAccessibleName(`${iso("site")}, ${iso("Waiting on me")}`);
  sent.length = 0; // only what closing sends counts
  await page.getByRole("button", { name: `Close ${iso("studio")}` }).click();
  await expect(tabs).toHaveText([/app/, /site/]);
  await page.getByRole("button", { name: `Close ${iso("site")}` }).click(); // the open one: on to the next
  await expect(tabs).toHaveText([/app/]);
  await expect(page).toHaveURL(/#\/p\/harbour\/t\/app$/);
  expect(sent).toEqual([]); // closing a tab stops nothing (FR-017)
  // The sessions still run.
  const cards = ((await (await page.request.get("/api/v1/cards?project=harbour")).json()) as { cards: { name: string; lane: string }[] }).cards;
  expect(cards.find((c) => c.name === "studio")?.lane).not.toBe("offline");
  await axeClean(page);
});

test("Alt+1 opens the first agent and Alt+0 the Lead; in the message box it does nothing (T051, FR-016)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/studio");
  await expect(page.getByRole("heading", { level: 1, name: "studio" })).toBeVisible();
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await page.keyboard.press("Alt+Digit1");
  await expect(page).toHaveURL(/#\/p\/harbour\/t\/app$/);
  await page.keyboard.press("Alt+Digit0");
  await expect(page).toHaveURL(/#\/p\/harbour\/t\/room$/);
  await page.goto("/#/p/harbour/t/studio");
  const box = page.getByPlaceholder(`Message ${iso("studio")}`);
  await box.fill("draft");
  await box.press("Alt+Digit1");
  await expect(page).toHaveURL(/#\/p\/harbour\/t\/studio$/);
  await expect(box).toHaveValue("draft"); // typed nothing
  await box.fill("");
});

test("the toolbar has Terminal, Record and Lock; the status bar has 008's usage facts, and 006's Compact and Restart (T051, SC-007)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/app");
  if (!isPhone(page)) {
    const tools = page.getByRole("toolbar", { name: `Tools for ${iso("app")}` });
    // 007: plus each workbench tool the card lists as on (none unless the project turned it on).
    await expect(tools.locator(":scope > *")).toHaveCount((HAS_TTYD ? 3 : 2) + (await workbenchTools(page, "harbour", "app")).length);
    if (HAS_TTYD) await expect(tools.getByRole("button", { name: "Terminal" })).toBeVisible();
    await expect(tools.getByRole("link", { name: "Record" })).toBeVisible();
    await expect(tools.getByRole("button", { name: "Lock" })).toBeVisible(); // 006, last
  }
  const bar = page.locator(".statusbar");
  await expect(bar.locator("dt").first()).toHaveText("Model");
  await expect(bar.locator("dt").last()).toHaveText("Conversation");
  // The model Claude Code reports wins over the launch's --model=opus, with its source and age.
  await expect(bar.locator("dd").first()).toHaveText("claude-opus-5-5");
  await expect(bar.locator("div").first()).toHaveAttribute("title", /^From Claude Code's status line, /);
  // 008: effort, context and lines from Claude Code's status line (a value, or "—" with why).
  for (const term of ["Effort", "Context", "Lines"]) await expect(bar.locator("dt", { hasText: new RegExp(`^${term}$`) })).toHaveCount(1);
  await expect(bar.locator(".statusbar-facts")).not.toContainText(/token|plan/i); // no token totals, no plan windows here
  await expect(bar.getByRole("button")).toHaveText(["Compact", "Restart"]); // 006 US4
  // infra started without a model choice; Claude Code still reports one (the demo's reading is
  // hours old), so that shows, with its source. A dash with why is proved in the unit tests.
  await page.goto("/#/p/harbour/t/infra");
  await expect(bar.locator("dd").first()).toHaveText("claude-opus-5-5");
  await expect(bar.locator("div").first()).toHaveAttribute("title", /^From Claude Code's status line, /);
});

test("the footer says the connection and both versions (T051, FR-024)", async ({ page }) => {
  test.skip(layoutOf(page) !== "wide", "the footer is from 1280px; a phone has it in More");
  await signIn(page, "/#/p/harbour/t/app");
  const footer = page.locator("footer.app-footer");
  await expect(footer).toContainText("Board connected");
  await expect(footer).toContainText(/Rubban ⁨\S+⁩/);
  await expect(footer).toContainText(/Claude Code ⁨2\.1\.306⁩ · (meets|below) ⁨\S+⁩/); // the demo's stand-in
  await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible(); // the icon navigation
});

test("phones: bottom tabs Needs you · Team · Lead · More, each a 44px target (T051, FR-025)", async ({ page }) => {
  test.skip(!isPhone(page), "the phone layout");
  await signIn(page, "/#/p/harbour");
  const tabs = page.getByRole("navigation", { name: "Sections" }).getByRole("link");
  await expect(tabs).toHaveCount(4);
  await expect(tabs.nth(0)).toContainText("Needs you");
  await expect(tabs.nth(0)).toContainText(/\u2068\d+\u2069 needs? you/); // the count, said
  for (const tab of await tabs.all()) expect((await tab.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(44);
  await expect(tabs.nth(1)).toHaveAttribute("aria-current", "page");
  await tabs.nth(2).click();
  await expect(page).toHaveURL(/#\/p\/harbour\/t\/room$/);
  await expect(tabs.nth(2)).toHaveAttribute("aria-current", "page");
  await expect(page.locator(".team-strip")).toBeVisible(); // the team above the Lead's record
  await tabs.nth(3).click();
  await expect(page).toHaveURL(/#\/more$/);
  await expect(page.getByRole("heading", { level: 1, name: "More" })).toBeVisible();
  await expect(page.locator(".more-foot")).toContainText("Board connected");
  await tabs.nth(0).click();
  await expect(page).toHaveURL(/#\/$/);
  await expect(page.locator("#queue-needs")).toBeVisible();
  // A thread waiting on you is the longest screen: the tabs stay on top of it, tappable.
  await page.goto("/#/p/harbour/t/site");
  await expect(page.locator(".perm[data-form=full]")).toBeVisible();
  await tabs.nth(1).click({ timeout: 5_000 });
  await expect(page).toHaveURL(/#\/p\/harbour$/);
  await noOverflow(page);
  await axeClean(page);
});

// 005 review (E-02): on a touch screen every compact control grows to 44px, whatever rule drew
// it small: queue rows' and tiles' session controls, the team chips and compact permission answers.
test("touch: compact controls are 44px targets too (FR-025, WCAG 2.5.5)", async ({ page }) => {
  await signIn(page, "/");
  test.skip(!(await page.evaluate(() => matchMedia("(pointer: coarse)").matches)), "a touch screen");
  const tall = async (sel: string) => {
    const all = await page.locator(sel).all();
    expect(all.length, sel).toBeGreaterThan(0);
    for (const el of all) {
      if (!(await el.isVisible())) continue;
      const box = await el.boundingBox();
      expect(box?.height ?? 0, sel).toBeGreaterThanOrEqual(44);
      if (sel.includes("session-part")) expect(box?.width ?? 0, sel).toBeGreaterThanOrEqual(44);
    }
  };
  await expect(page.locator(".queue-item .session-part").first()).toBeVisible();
  await tall(".queue-item .session-part");
  await noOverflow(page);
  await page.goto("/#/p/harbour");
  await expect(page.locator(".deck-grid li.tile")).toHaveCount(6);
  await tall(".tile .session-control-icon .session-part");
  await tall(".band .perm[data-form=compact] .action-buttons .button");
  await noOverflow(page);
  await page.goto("/#/p/harbour/t/room");
  await expect(page.locator(".team-strip")).toBeVisible();
  await tall(".team-chip");
  await noOverflow(page);
});

// 008 (T117): Claude Code's own figures from its status line, seeded over 14 days for harbour
// (tests/fixtures/board_demo.py seed_usage). harbour shows cost; atlas does not.
const fact = (page: Page, term: string | RegExp) =>
  page.locator(".statusbar div", { has: page.locator("dt", { hasText: typeof term === "string" ? exact(term) : term }) });

test("008: studio's status bar shows effort, a context meter, lines and cost as Claude Code's estimate (T117)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/studio");
  await expect(fact(page, "Effort").locator("dd").first()).toHaveText("high");
  const meter = fact(page, "Context").getByRole("meter", { name: "Context" });
  await expect(meter).toHaveAttribute("aria-valuenow", "61");
  await expect(fact(page, "Context").locator(".ctx-text")).toHaveText(/61%.*122K.*200K/); // the % as text too
  const lines = fact(page, "Lines");
  await expect(lines.locator("dd").first()).toContainText("+412");
  await expect(lines.locator("dd").first()).toContainText(/[-−]96/);
  await expect(lines).toHaveAttribute("title", /^Claude Code's count of this session's edits/);
  // harbour shows cost: one fact, labelled as Claude Code's estimate, an LTR island.
  const cost = fact(page, "Claude Code's estimate");
  await expect(cost).toHaveCount(1);
  await expect(cost.locator("dd").first()).toContainText("$14.86");
  await expect(cost.locator("dd bdi[dir=ltr]").first()).toBeVisible();
  await expect(cost).toHaveAttribute("title", /^Claude Code's estimate at list price, not a bill/);
});

test("008: a Rate-limited session says when its full 5-hour window resets (T117)", async ({ page }) => {
  hook("billing", { hook_event_name: "StopFailure", prompt_id: "p4", error: "rate_limit" });
  await signIn(page, "/#/p/harbour/t/billing");
  await expect(head(page).locator(".thread-detail")).toHaveText(/^Claude Code reported a usage limit · resets ⁨.+⁩$/);
});

test("008: the wide footer shows the plan windows with their reset times (T117)", async ({ page }) => {
  test.skip(layoutOf(page) !== "wide", "the footer is from 1280px; a phone has it in More");
  await signIn(page, "/#/p/harbour/t/app");
  const plan = page.locator("footer.app-footer").getByRole("group", { name: "Plan usage" });
  await expect(plan).toBeVisible();
  await expect(plan.getByRole("meter", { name: "5-hour" })).toHaveAttribute("aria-valuenow", "41");
  await expect(plan.getByRole("meter", { name: "Week" })).toHaveAttribute("aria-valuenow", "12");
  await expect(plan).toContainText(/resets ⁨.+⁩/);
  await expect(plan).toHaveAttribute("title", /^Account-wide, from Claude Code's status line/);
});

test("008: the usage page at 1440 and 390: cards, a chart as a table, the conversations, axe light and dark (T117)", async ({ page }, info) => {
  test.skip(!["desktop", "phone-390"].includes(info.project.name), "1440 and the 390 phone");
  await page.emulateMedia({ reducedMotion: "reduce", colorScheme: "light" });
  await signIn(page, "/#/usage");
  await expect(page.getByRole("heading", { level: 1, name: "Usage" })).toBeVisible();
  const cards = page.locator(".usage-card");
  await expect(cards).toHaveCount(3);
  await expect(cards.nth(0).locator(".usage-card-label")).toHaveText("Cost to date");
  await expect(cards.nth(0).locator(".usage-card-note")).toHaveText("Claude Code's estimate");
  await expect(cards.nth(0).locator(".usage-card-value")).toContainText("$");
  await expect(cards.nth(1).locator(".usage-card-label")).toHaveText("Last 7 days");
  await expect(cards.nth(1)).toContainText(/against the 7 days before/); // the seed's weeks differ
  await expect(cards.nth(2).locator(".usage-card-label")).toHaveText("Cache efficiency");
  // A chart is never a picture alone: its figures as a table on request.
  const chart = page.locator(".usage-chart").first();
  await expect(chart.locator("svg[role=img]")).toBeVisible();
  const toggle = chart.getByRole("button", { name: "Show as table" });
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-pressed", "true");
  await expect(chart.locator("table")).toBeVisible();
  expect(await chart.locator("tbody tr").count()).toBeGreaterThan(1);
  // The conversations: a list on a phone, a table on a desktop; each row opens that conversation.
  const convs = page.locator("section.usage-convs");
  if (layoutOf(page) === "phone") {
    await expect(convs.locator("table")).toHaveCount(0);
    expect(await convs.locator("ul.usage-conv-list > li a.usage-conv").count()).toBeGreaterThan(1);
    await expect(convs.locator("a.usage-conv").first()).toHaveAttribute("href", /^#\/c\//);
  } else {
    expect(await convs.locator("table.usage-conv-table tbody tr").count()).toBeGreaterThan(1);
  }
  await expect(page.locator(".usage-without")).toBeVisible(); // atlas' backend: without usage, never 0
  // "≈ $42.11" is one unit: the sign never wraps onto its own line above the amount.
  for (const amount of await page.locator(".usage-card .usage-amount").all()) {
    const lines = await amount.evaluate((el) => {
      const r = document.createRange();
      r.selectNodeContents(el);
      return new Set([...r.getClientRects()].map((b) => Math.round(b.top))).size;
    });
    expect(lines).toBe(1);
  }
  await noOverflow(page);
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    await axeClean(page);
  }
});

test("008: the usage filters never overlap, from 360 to 2000 wide", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "one run walks every width");
  await signIn(page, "/#/usage");
  await expect(page.locator(".usage-filters .space-filter")).toBeVisible(); // the demo has spaces
  for (const width of [360, 390, 700, 768, 1024, 1280, 1440, 2000]) {
    await page.setViewportSize({ width, height: 900 });
    // Measured together, once the layout for this width has settled (two frames).
    const problems = await page.evaluate(async () => {
      await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
      const out: string[] = [];
      const fields = [...document.querySelectorAll(".usage-filters > *")].map((f) => ({ f, b: f.getBoundingClientRect() }));
      for (const { f, b } of fields)
        for (const c of f.querySelectorAll("select, input[type=search]")) {
          const cb = c.getBoundingClientRect();
          if (cb.left < b.left - 1 || cb.right > b.right + 1) out.push(`${f.className}: control outside its field`);
        }
      for (let i = 0; i < fields.length; i++)
        for (let j = i + 1; j < fields.length; j++) {
          const [a, b] = [fields[i].b, fields[j].b];
          const apart = a.right <= b.left + 1 || b.right <= a.left + 1 || a.bottom <= b.top + 1 || b.bottom <= a.top + 1;
          if (!apart) out.push(`${fields[i].f.className} overlaps ${fields[j].f.className}`);
        }
      return out;
    });
    expect(problems, `at ${width}`).toEqual([]);
    await noOverflow(page);
  }
});

// --- 004: following an agent's work (T212) --------------------------------------------------
// The demo's members answer with Markdown (a heading, a list, inline and fenced code, a table, a
// link, a raw <script> line, an Arabic sentence) naming out/promo.png and notes/summary.txt (in
// its folder: chips) and ../outside.txt and missing.png (no chips), after PreToolUse/PostToolUse
// for Read, Grep and Bash about half a second apart (tests/fixtures/demo_agent.py).

const PROGRESS = /^Last: .+ · .*\d.* tools? · /;
const agentLog = (page: Page) => page.getByRole("log", { name: `Conversation with ${iso("studio")}` });
const lastReply = (page: Page) => agentLog(page).locator(".message-agent").last();

/** Ask studio something and wait for its Markdown reply in the thread. */
async function markdownReply(page: Page, label: string): Promise<void> {
  const text = `Show me ${label} ${Date.now()}`;
  await compose(page, "studio", text);
  await expect(lastReply(page)).toContainText(text, { timeout: 15_000 });
  await expect(lastReply(page).locator("ul.file-chips")).toBeVisible();
  await settled(page, "studio");
}

/** studio's latest reply as stored, from the service. */
async function storedReply(page: Page): Promise<string> {
  const r = (await (await page.request.get("/api/v1/threads/studio?project=harbour")).json()) as { messages: { author: string; text: string }[] };
  return r.messages.filter((m) => m.author === "agent").at(-1)?.text ?? "";
}

test("004 F1: an agent's progress shows on its thread, rail row and tile while it works, then goes", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/studio");
  await expect(agentLog(page).or(page.getByText("No messages yet."))).toBeVisible();
  // The hooks Claude Code sends as a turn runs, through the real rub-hook path, held open here so
  // each place can be looked at.
  const turn = `e2e-progress-${Date.now()}`;
  hook("studio", { hook_event_name: "UserPromptSubmit", prompt_id: turn, prompt: "progress probe" });
  hook("studio", { hook_event_name: "PreToolUse", prompt_id: turn, tool_name: "Read" });
  hook("studio", { hook_event_name: "PostToolUse", prompt_id: turn, tool_name: "Read" });
  hook("studio", { hook_event_name: "PreToolUse", prompt_id: turn, tool_name: "Grep" });
  const line = head(page).locator(".thread-progress");
  await expect(line).toHaveText(PROGRESS, { timeout: 5000 });
  await expect(line.locator("bdi[dir=ltr]").first()).toHaveText("Grep"); // as reported, LTR
  if (!isPhone(page)) await expect(agentRow(page, "studio").locator(".thread-row-snippet")).toHaveText(PROGRESS);
  await page.goto("/#/p/harbour");
  await expect(tile(page, "studio").locator(".tile-last")).toHaveText(PROGRESS);
  hook("studio", { hook_event_name: "Stop", prompt_id: turn, last_assistant_message: "(e2e) progress probe done" });
  await expect(tile(page, "studio").locator(".tile-last")).not.toHaveText(/^Last: /, { timeout: 5000 });
  await page.goto("/#/p/harbour/t/studio");
  await expect(head(page).locator(".thread-progress")).toHaveCount(0);
  // The stand-in's own turn: progress while it runs its tools, gone once it has answered.
  await compose(page, "studio", `Progress ${Date.now()}`);
  await expect(head(page).locator(".thread-progress")).toHaveText(PROGRESS, { timeout: 5000 });
  await expect(head(page).locator(".thread-progress")).toHaveCount(0, { timeout: 15_000 });
  await settled(page, "studio");
});

test("004 F2: a reply's Markdown renders, raw HTML stays inert text, Copy copies it exactly", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  let dialogs = 0;
  page.on("dialog", (d) => {
    dialogs += 1;
    void d.dismiss();
  });
  await signIn(page, "/#/p/harbour/t/studio");
  await markdownReply(page, "markdown");
  const md = lastReply(page).locator(".markdown");
  await expect(md.locator("h5")).toHaveText("What a reply can hold"); // "##" under the thread's h1
  await expect(md.locator("ul li code").first()).toHaveText("inline code");
  await expect(md.locator("pre code")).toHaveText("uv run pytest");
  await expect(md.locator("pre")).toHaveAttribute("dir", "ltr");
  await expect(md.locator("table th").first()).toHaveText("Step");
  const link = md.getByRole("link", { name: "link", exact: true });
  await expect(link).toHaveAttribute("href", "https://example.com");
  await expect(link).toHaveAttribute("target", "_blank");
  await expect(md.getByText("<script>alert(1)</script>")).toBeVisible();
  await expect(page.locator(".markdown script")).toHaveCount(0);
  expect(dialogs).toBe(0);
  await lastReply(page).getByRole("button", { name: "Copy", exact: true }).click();
  await expect(lastReply(page).getByRole("status")).toHaveText("Copied");
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(await storedReply(page));
});

test("004 F3/F4: chips only for the reply's own files; the image and the text open in the viewer", async ({ page }, info) => {
  await signIn(page, "/#/p/harbour/t/studio");
  await markdownReply(page, "files");
  const chips = lastReply(page).getByRole("list", { name: "Files in this reply" }).locator("button.file-chip");
  await expect(chips.locator(".file-chip-name")).toHaveText(["promo.png", "summary.txt"]);
  await expect(lastReply(page)).toContainText("../outside.txt"); // named, but outside its folder
  await expect(lastReply(page)).toContainText("missing.png"); // named, but not there
  const layout = layoutOf(page);
  // Where the file opens: beside the thread at wide widths, a drawer from 768, a sheet on a phone.
  const viewer = layout === "wide" ? page.locator(".context-file .file-viewer") : page.locator(layout === "phone" ? "dialog.file-sheet" : "dialog.file-drawer");
  await chips.nth(0).click();
  await expect(viewer.locator("img.file-media")).toBeVisible();
  await expect(viewer.locator(".file-title")).toContainText("promo.png");
  expect(await viewer.locator("img.file-media").evaluate((img: HTMLImageElement) => img.naturalWidth)).toBe(1);
  if (layout === "phone") {
    // F4: the phone sheet covers the screen, with no sideways scroll.
    const box = await viewer.boundingBox();
    expect(box?.width ?? 0).toBeGreaterThanOrEqual((page.viewportSize()?.width ?? 0) - 1);
    await noOverflow(page);
  }
  await viewer.getByRole("button", { name: layout === "wide" ? "Back to live session" : "Close", exact: true }).click();
  await expect(viewer).toHaveCount(0);
  if (layout !== "wide") await expect(chips.nth(0)).toBeFocused(); // back to the chip that opened it
  await chips.nth(1).click();
  await expect(viewer.locator("pre.file-text")).toHaveText(/Demo summary: invented text/);
  await expect(viewer.locator("pre.file-text")).toHaveAttribute("dir", "auto");
  await noOverflow(page);
  // axe AA at 390, 1024 and 1440, light and dark: the thread with Markdown, chips and the viewer.
  if (["phone-390", "tablet", "desktop"].includes(info.project.name)) {
    for (const scheme of ["light", "dark"] as const) {
      await page.emulateMedia({ reducedMotion: "reduce", colorScheme: scheme });
      await axeClean(page);
    }
  }
  await page.keyboard.press("Escape");
});

// --- 007 T313: the workbench tools (specs/007-workbench/quickstart.md K1 to K5, K7, K8) ----------

type ToolCard = { id: string; name: string; tools?: string[]; terminal_available?: boolean };

/** The workbench tools a member's toolbar offers the owner, as the card lists them (toolsFor). */
async function workbenchTools(page: Page, project: string, member: string): Promise<string[]> {
  const cards = ((await (await page.request.get(`/api/v1/cards?project=${project}`)).json()) as { cards: ToolCard[] }).cards;
  const c = cards.find((x) => x.name === member);
  const on = c?.tools ?? [];
  return ["files", "prs", "memory", "partner"].filter((n) => on.includes(n) && (n !== "partner" || c?.terminal_available === true));
}

/** Open a workbench tool from the thread: its toolbar button, or on a phone the ⋯ menu. */
async function openWorkbench(page: Page, member: string, label: string, more = "More actions"): Promise<void> {
  if (isPhone(page)) {
    await head(page).getByRole("button", { name: more }).click();
    await head(page).locator(".menu-panel").getByRole("button", { name: label, exact: true }).click();
  } else {
    await page.getByRole("toolbar", { name: new RegExp(iso(member)) }).getByRole("button", { name: label, exact: true }).click();
  }
}

/** The tool pane: beside the thread at wide widths, else the sheet or drawer over the board. */
const toolPane = (page: Page, tool: "files" | "memory") => page.locator(tool === "files" ? ".files-pane:not(.tool-pane)" : ".tool-pane-memory");

test("007 K1: studio's Files lists promo.png as v2 of 2, with v1 missing", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "quickstart K1 is at 1440");
  await signIn(page, "/#/p/harbour/t/studio");
  await openWorkbench(page, "studio", "Files");
  const pane = page.getByRole("region", { name: `Files · ${iso("studio")}` });
  await expect(pane).toBeVisible();
  const promo = pane.getByRole("list", { name: "out/promo.png" });
  const rows = promo.locator(".files-row");
  await expect(rows).toHaveCount(2);
  await expect(rows.nth(0)).toContainText(say("en", "workbench.files.version", { n: "2", of: "2" }));
  await expect(rows.nth(0)).not.toContainText("missing");
  await expect(rows.nth(0)).toHaveJSProperty("tagName", "BUTTON"); // the one on disk now opens
  await expect(rows.nth(1)).toContainText(say("en", "workbench.files.version", { n: "1", of: "2" }));
  await expect(rows.nth(1).locator(".files-missing")).toHaveText("missing");
  await expect(rows.nth(1)).not.toHaveJSProperty("tagName", "BUTTON"); // never copied, so nothing to open
  await expect(promo.locator(".files-name bdi[dir=ltr]").first()).toHaveText(/promo\.png/);
  await axeClean(page);
});

test("007: a stopped member keeps Files, PRs & CI and Memory (the project's tools); Partner needs its terminal", async ({ page }, info) => {
  test.skip(!["desktop", "phone-390"].includes(info.project.name), "one wide and one phone width");
  await signIn(page, "/#/p/harbour/t/docs");
  await expect(head(page).getByRole("heading", { name: "docs" })).toBeVisible();
  const cards = ((await (await page.request.get("/api/v1/cards?project=harbour")).json()) as { cards: ToolCard[] }).cards;
  expect(cards.find((c) => c.name === "docs")).toBeUndefined(); // stopped by `rub down`: no card
  if (isPhone(page)) {
    await head(page).getByRole("button", { name: "More actions" }).click();
    const menu = head(page).locator(".menu-panel");
    for (const label of ["Files", "PRs & CI", "Memory"]) await expect(menu.getByRole("button", { name: label, exact: true })).toBeVisible();
    await expect(menu.getByRole("button", { name: "Partner", exact: true })).toHaveCount(0);
    await page.keyboard.press("Escape");
  } else {
    const bar = page.getByRole("toolbar", { name: new RegExp(iso("docs")) });
    for (const label of ["Files", "PRs & CI", "Memory"]) await expect(bar.getByRole("button", { name: label, exact: true })).toBeVisible();
    await expect(bar.getByRole("button", { name: "Partner", exact: true })).toHaveCount(0);
  }
  // Files reads the stopped session's conversation record; Memory the member's files.
  await openWorkbench(page, "docs", "Files");
  const files = page.getByRole("region", { name: `Files · ${iso("docs")}` });
  await expect(files.locator(".files-checked")).toBeVisible();
  await expect(files.getByRole("alert")).toHaveCount(0);
  await files.getByRole("button", { name: "Close" }).click();
  await openWorkbench(page, "docs", "Memory");
  const memory = page.getByRole("region", { name: `Memory · ${iso("docs")}` });
  await expect(memory.locator(".files-checked")).toBeVisible();
  await expect(memory.getByRole("alert")).toHaveCount(0);
  await axeClean(page);
});

test("007 K3: PRs & CI on a member that is not a GitHub repo explains there is no GitHub remote", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "quickstart K3 is at 1440");
  test.skip(!HAS_GH, "gh is not installed here: PRs & CI says so before looking for a remote");
  await signIn(page, "/#/p/harbour/t/app");
  await openWorkbench(page, "app", "PRs & CI");
  const pane = page.getByRole("region", { name: `PRs & CI · ${iso("app")}` });
  await expect(pane.getByRole("alert")).toHaveText(say("en", "workbench.prs.errors.no_github_remote", { name: "app" }), { timeout: 15_000 });
  await expect(pane).toContainText(say("en", "workbench.prs.footnote"));
  await axeClean(page);
});

test("007 K4: Memory lists CLAUDE.md with size and age, and nothing from the config folder but memory files", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "quickstart K4 is at 1440");
  await signIn(page, "/#/p/harbour/t/studio");
  await openWorkbench(page, "studio", "Memory");
  const pane = page.getByRole("region", { name: `Memory · ${iso("studio")}` });
  const claude = pane.locator(".files-row", { has: page.locator(".files-name", { hasText: exact("CLAUDE.md") }) });
  await expect(claude).toHaveCount(1);
  await expect(claude).toContainText("Instructions");
  const listed = (await (await page.request.get("/api/v1/projects/harbour/members/studio/memory")).json()) as { files: { label: string; size: number }[] };
  const size = listed.files.find((f) => f.label === "CLAUDE.md")?.size;
  expect(size).toBeGreaterThan(0);
  await expect(claude.locator(".files-facts")).toContainText(sizeText(size ?? 0, "en")); // its size, as the board says it
  await expect(claude.locator(".files-facts")).toContainText("Changed "); // and its age
  // From the config folder only memory files: no transcript, settings or credentials.
  const labels = await pane.locator(".files-name").allTextContents();
  for (const l of labels) expect(l).not.toMatch(/\.jsonl$|settings\.json|credentials/);
  const kinds = await pane.locator(".files-facts > span:first-child").allTextContents();
  for (const k of kinds) expect(["Instructions", "Memory"]).toContain(k);
  // An old memory file says it in words, not with the session "Stale".
  const old = pane.locator(".files-row", { has: page.locator(".files-name", { hasText: exact("old-notes.md") }) });
  await expect(old.locator(".memory-stale")).toHaveText(say("en", "workbench.memory.stale"));
  // The seed's linked.md is a symbolic link out of the memory folder: never opened. The service
  // lists a file with another name (a hard link) as refused "linked", and skips a symbolic link;
  // either way, nothing opens it, and a listed one says why.
  const linked = pane.locator(".files-row", { has: page.locator(".files-name", { hasText: exact("linked.md") }) });
  if ((await linked.count()) > 0) {
    await expect(linked).toContainText(say("en", "workbench.memory.refused.linked"));
    await expect(linked).not.toHaveJSProperty("tagName", "BUTTON");
  }
  // Tap shows the text, read-only, as it is.
  await claude.click();
  const text = pane.locator("pre.memory-text");
  await expect(text).toContainText("Use the brand palette");
  await expect(text).toHaveAttribute("dir", "auto");
  await expect(pane.getByRole("textbox")).toHaveCount(0);
  await axeClean(page);
  await pane.getByRole("button", { name: "Back to the list" }).click();
  await expect(claude).toBeFocused();
});

test("007 K5: Partner opens the owner's own shell in the member folder, labelled as not the agent's", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "quickstart K5 is at 1440");
  test.skip(!HAS_TTYD, "ttyd is not installed here");
  await signIn(page, "/#/p/harbour/t/studio");
  await openWorkbench(page, "studio", "Partner");
  const pane = page.getByRole("region", { name: say("en", "workbench.partner.title") });
  await expect(pane.getByRole("heading", { level: 2 })).toHaveText("Your shell, not the agent's");
  await expect(pane.locator("iframe")).toHaveCount(0); // only when asked
  await pane.getByRole("button", { name: "Open your shell" }).click();
  const frame = pane.locator("iframe.context-terminal");
  await expect(frame).toBeVisible({ timeout: 15_000 });
  await expect(frame).toHaveAttribute("dir", "ltr"); // the terminal is always LTR
  await expect(frame).toHaveAttribute("title", say("en", "workbench.partner.frame_title", { name: "studio" }));
  // A shell of its own, in studio's folder: never studio's session window.
  await expect.poll(() => paneFolder("rub_harbour_studio_partner", "shell", true), { timeout: 10_000 }).toMatch(/[/\\]ws[/\\]studio$/);
});

test("007 K7: with every tool off (atlas), no tool buttons, and each tool route answers 404", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "one run is enough: the routes do not depend on width");
  await signIn(page, "/#/p/atlas/t/mobile");
  await expect(page.getByRole("heading", { level: 1, name: "mobile" })).toBeVisible();
  const tools = page.getByRole("toolbar", { name: `Tools for ${iso("mobile")}` });
  await expect(tools.getByRole("link", { name: "Record" })).toBeVisible();
  for (const name of ["Files", "PRs & CI", "Memory", "Partner"]) await expect(tools.getByRole("button", { name, exact: true })).toHaveCount(0);
  const { csrf } = (await (await page.request.get("/api/v1/me")).json()) as { csrf: string };
  const headers = { "x-rubban-csrf": csrf };
  const { items } = (await (await page.request.get("/api/v1/projects/atlas/conversations")).json()) as { items: { id: string; member: string | null }[] };
  const conv = items.find((i) => i.member === "mobile")?.id;
  expect(conv).toBeTruthy();
  const routes = async (project: string, member: string, cid: string): Promise<[string, number][]> => {
    const m = `/api/v1/projects/${project}/members/${member}`;
    const c = `/api/v1/conversations/${cid}`;
    return [
      [`GET ${c}/files`, (await page.request.get(`${c}/files`)).status()],
      [`GET ${c}/notes`, (await page.request.get(`${c}/notes?rel=out%2Fpromo.png&version=x`)).status()],
      [`POST ${c}/notes`, (await page.request.post(`${c}/notes`, { headers, data: { version_id: "x", kind: "image", x_pct: 1, y_pct: 1, text: "k7" } })).status()],
      [`POST ${c}/notes/send`, (await page.request.post(`${c}/notes/send`, { headers, data: { version_id: "x" } })).status()],
      [`PUT ${c}/marks`, (await page.request.put(`${c}/marks`, { headers, data: { version_id: "x", mark: "approved" } })).status()],
      [`GET ${m}/prs`, (await page.request.get(`${m}/prs`)).status()],
      [`GET ${m}/memory`, (await page.request.get(`${m}/memory`)).status()],
      [`GET ${m}/memory/claude-md`, (await page.request.get(`${m}/memory/claude-md`)).status()],
      [`POST ${m}/partner`, (await page.request.post(`${m}/partner`, { headers })).status()],
    ];
  };
  for (const [route, status] of await routes("atlas", "mobile", conv as string)) expect(status, route).toBe(404);
  // The same reads on harbour, tools on, are served: the 404 above is the tool being off.
  const h = (await (await page.request.get("/api/v1/projects/harbour/conversations")).json()) as { items: { id: string; member: string | null; running: boolean }[] };
  const studio = h.items.find((i) => i.member === "studio" && i.running)?.id;
  expect(studio).toBeTruthy();
  expect((await page.request.get(`/api/v1/conversations/${studio}/files`)).status()).toBe(200);
  expect((await page.request.get("/api/v1/projects/harbour/members/studio/memory")).status()).toBe(200);
});

test("007 K8 and axe AA: the Files and Memory panes in English and Arabic, light and dark", async ({ page }, info) => {
  test.skip(!["phone-390", "desktop"].includes(info.project.name), "quickstart K8 at 390; axe at 390 and 1440");
  for (const code of ["en", "ar"] as const) {
    await prefer(page, code);
    await signIn(page, "/");
    await page.goto("/#/p/harbour/t/studio");
    await expect(page.getByRole("heading", { level: 1, name: "studio" })).toBeVisible();
    await expect(page.locator("html")).toHaveAttribute("dir", code === "ar" ? "rtl" : "ltr");
    for (const [tool, label] of [
      ["files", say(code, "toolbar.files")],
      ["memory", say(code, "toolbar.memory")],
    ] as const) {
      await openWorkbench(page, "studio", label, say(code, "thread.more"));
      const pane = toolPane(page, tool);
      if (isPhone(page)) await expect(page.locator("dialog.file-sheet[open]")).toBeVisible();
      await expect(pane.locator(".files-row").first()).toBeVisible();
      // Names are LTR islands in either direction.
      const name = (tool === "files" ? pane.getByRole("list", { name: "out/promo.png" }) : pane).locator(".files-name bdi").first();
      await expect(name).toHaveAttribute("dir", "ltr");
      await expect(name).toHaveText(tool === "files" ? /promo\.png$/ : /\.md$/);
      if (code === "ar") {
        // RTL layout: the row's icon sits at the start (right) edge.
        const row = await pane.locator(".files-row").first().boundingBox();
        const icon = await pane.locator(".files-row .files-icon").first().boundingBox();
        expect(row && icon && icon.x + icon.width > row.x + row.width / 2).toBe(true);
      }
      await noOverflow(page);
      for (const scheme of ["light", "dark"] as const) {
        await page.emulateMedia({ colorScheme: scheme, reducedMotion: "reduce" });
        await axeClean(page);
      }
      await page.emulateMedia({ colorScheme: null });
      await pane.getByRole("button", { name: say(code, "context.close"), exact: true }).click();
      await expect(pane).toHaveCount(0);
    }
    await page.context().clearCookies();
  }
});
