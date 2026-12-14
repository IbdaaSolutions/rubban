// The board end to end: the deck, the rail and the thread (005 US2 to US4, US7; earlier 001/002
// behaviour kept). The demo's seeded states are in tests/fixtures/board_demo.py's docstring.
import { expect, test, type Locator, type Page } from "@playwright/test";

import {
  axeClean,
  compose,
  HAS_GH,
  HAS_TMUX,
  hook,
  iso,
  layoutOf,
  noOverflow,
  paneCursor,
  paneInMode,
  paneFolder,
  paneText,
  PASSWORD,
  prefer,
  rewriteCards,
  say,
  settled,
  signIn,
  terminalText,
} from "./demo";
import { sizeText } from "../../src/components/numbers";

const exact = (name: string) => new RegExp(`^${name}$`);
// The sidebar (016): a column from 768 px, a drawer on a phone (openSidebar).
const rail = (page: Page) => page.locator("nav.sidebar"); // in any language
const railNeeds = (page: Page) => rail(page).locator("section", { has: page.locator("#needs-you") });
const railAgents = (page: Page) => rail(page).locator("section", { has: page.locator("#side-agents") });
const agentRow = (page: Page, name: string) =>
  // Under its conversation when it runs in one, else among the agents; never the Needs you group.
  rail(page)
    .locator("section:not(.needs-pinned) li.side-row", { has: page.locator(".side-name", { hasText: exact(name) }) })
    .first();
// The deck at #/p/<project>: a tile per agent, and the Needs you band above them.
const tile = (page: Page, name: string) => page.locator("li.tile", { has: page.locator(`h3[id="tile-${name}"]`) });
const band = (page: Page) => page.locator("section.band");
const tileNames = (page: Page) => page.locator(".deck-grid .tile-name");
/** A state as glyph + word (StateBadge), never the decorative glyph beside it. */
const badge = (scope: Locator) => scope.locator(".state[data-state]");
const head = (page: Page) => page.locator("section.thread-full > .thread-head");
const MEMBERS = ["app", "site", "infra", "studio", "docs", "billing"];
/** 010 FR-018: the deck's order, read from each tile's state: needs you (0), working (1), the rest (2). */
const NEEDS = new Set(["waiting_on_me", "ready_to_review", "rate_limited", "failed", "stale", "unknown"]);
async function deckRanks(page: Page): Promise<number[]> {
  const states = await page.locator(".deck-grid li.tile").evaluateAll((els) => els.map((e) => e.getAttribute("data-state") ?? ""));
  return states.map((s) => (NEEDS.has(s) ? 0 : s === "working" ? 1 : 2));
}
const sorted = (xs: number[]) => xs.every((x, i) => i === 0 || (xs[i - 1] ?? 0) <= x);

/** Where the sidebar is a drawer, open it from the menu button with its badge. */
async function openSidebar(page: Page) {
  if (isPhone(page) && !(await rail(page).isVisible())) await page.locator(".sidebar-open").click();
  await expect(rail(page)).toBeVisible();
}

async function openAccount(page: Page) {
  await openSidebar(page);
  // The mouse rests where the last press was. A drawer opening under it hovers a row's state, whose
  // panel could cover the foot until the pointer moves: a person's next move closes it.
  await page.mouse.move(0, 0);
  await page.getByRole("button", { name: "Account and settings" }).click();
}

/** 019 US1: the Appearance page, from the account menu (its entry carries the summary too). */
async function openAppearance(page: Page): Promise<Locator> {
  await openAccount(page);
  await page.getByRole("button", { name: new RegExp(`^${say("en", "settings.appearance")}`) }).click();
  const region = page.getByRole("region", { name: say("en", "settings.appearance") });
  await expect(region).toBeVisible();
  await expect(page).toHaveURL(/\/-\/appearance/);
  return region;
}

/** Back from the Appearance page to where it was opened (019: Back, not Escape). */
async function closeAppearance(page: Page, region: Locator) {
  await page.goBack();
  await expect(region).toHaveCount(0);
}

const PALETTE_NAMES = ["Ember", "Slate", "Tide", "Candy", "Pop", "Matrix"];

/** One palette and mode from Appearance, then Back before the page is checked. */
async function choose(page: Page, palette: string, theme: string) {
  const region = await openAppearance(page);
  await region.getByRole("radio", { name: theme, exact: true }).check();
  await region.getByRole("button", { name: palette, exact: true }).click();
  await closeAppearance(page, region);
}

const isPhone = (page: Page) => layoutOf(page) === "phone";
/** A Lead's request among the Needs you rows (the catalogue's words before the agent's name). */
const REQUEST_ROW = say("en", "queue.title.agent_request").split("\u2068")[0]?.trim() ?? "";


/** ⋯ opened: its menu, or on a phone the bottom sheet it opens (010 FR-015). */
async function moreMenu(page: Page, more = "More actions"): Promise<Locator> {
  await head(page).getByRole("button", { name: more }).click();
  return isPhone(page) ? page.locator("dialog.thread-sheet .thread-sheet-menu") : head(page).locator(".menu-panel");
}

/** A session's action: in its head's ⋯ (a sheet on a phone), at every width (016 the audit). */
async function headerAction(page: Page, name: string): Promise<Locator> {
  return (await moreMenu(page)).getByRole("button", { name, exact: true });
}

/** A session's facts, each with its source on screen: its menu's Session facts (016). */
async function statusFacts(page: Page): Promise<Locator> {
  await (await moreMenu(page)).getByRole("button", { name: say("en", "statusbar.label") }).click();
  const sheet = page.locator("dialog.statusbar-sheet");
  await expect(sheet).toBeVisible();
  return sheet;
}

/** Word, source and age: the head's own line where there is room (FR-023), else the facts. */
async function threadFacts(page: Page): Promise<Locator> {
  if (!isPhone(page) && layoutOf(page) === "wide") return page.locator("section.thread-full");
  return statusFacts(page);
}

/** Close a phone's open sheet (Escape); nothing elsewhere. */
async function closeSheet(page: Page): Promise<void> {
  if (isPhone(page)) await page.keyboard.press("Escape");
}

/** The thread's "a record of replies" notice, in the head's menu on every layout (010 FR-017). */
async function recordNote(page: Page): Promise<Locator> {
  await (await moreMenu(page)).getByRole("button", { name: say("en", "thread.about") }).click();
  return page.locator("dialog.thread-sheet .thread-about-text");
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
  // 016: Needs you is the sidebar's first group, one line each; the card is over its session.
  await openSidebar(page);
  await expect(railNeeds(page)).toHaveClass(/needs-pinned/);
  await expect(rail(page).locator("section").first()).toHaveClass(/needs-pinned/); // first (FR-029)
  await expect(railNeeds(page).locator(".perm")).toHaveCount(0);
  const row = railNeeds(page).locator("li.side-row", { hasText: "billing" });
  await expect(row).toHaveAttribute("data-state", "rate_limited");
  await expect(railNeeds(page).locator("#needs-you .count")).toHaveText(/^\d+$/);
  await expect(page).toHaveTitle(/^\(⁨\d+⁩\) ⁨Rubban⁩$/);
});

test("agents keep workspace order and show state as shape + word (FR-088)", async ({ page }) => {
  await signIn(page);
  // The deck orders by need (010 FR-018); the rail keeps workspace order.
  await expect(tileNames(page)).toHaveCount(MEMBERS.length);
  expect((await tileNames(page).allTextContents()).sort()).toEqual([...MEMBERS].sort());
  expect(sorted(await deckRanks(page))).toBe(true);
  const app = badge(tile(page, "app"));
  await expect(app).toHaveAttribute("data-state", "working");
  await expect(app.locator("svg")).toBeAttached();
  await expect(app).toContainText("Working"); // the word, for screen readers too
  await openSidebar(page);
  // The lead first, then the agents in workspace order (FR-030).
  // Whoever runs in an open conversation is listed under it; the rest keep workspace order.
  const listed = await railAgents(page).locator(".side-name").allTextContents();
  expect(listed.length).toBeGreaterThan(0);
  expect(listed).toEqual(["Lead", ...MEMBERS].filter((m) => listed.includes(m)));
  const row = agentRow(page, "app");
  await expect(row).toHaveAttribute("data-state", "working");
  await expect(row.locator("svg").first()).toBeAttached();
  await expect(row).toContainText("Working");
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
    await expect(docs.locator(".tile-src")).toHaveText(/^⁨?rub command⁩?$/);
    await expect(docs.locator(".tile-age")).toHaveText(/^\d+ minutes ago$/);
    await expect(billing.locator(".tile-src")).toHaveText(/^Claude Code \(⁨?StopFailure⁩?\)$/);
  }
  await page.goto("/#/p/harbour/t/docs");
  // Two sentences side by side, never joined in code (XI): why it stopped, and where that was seen.
  let facts = await threadFacts(page);
  await expect(facts.locator(".thread-detail")).toHaveText("Stopped with a rub command");
  await expect(facts.locator(".thread-age")).toHaveText(/^⁨rub command⁩, ⁨\d+ minutes ago⁩$/);
  await page.goto("/#/p/harbour/t/billing");
  facts = await threadFacts(page);
  await expect(facts.locator(".thread-age")).toContainText("⁨Claude Code (StopFailure)⁩");
});

// 016 FR-020 to FR-024 (R9): showing less must not make the board untruthful. By real interaction,
// never by text hidden on the page: a row's word and age at rest, its source by touch, keyboard and
// hover, the age moving on with no new event, and what is wrong visible with nothing pressed.
test("sidebar rows: shape, word and age at rest; touch, keyboard and hover open source and age (FR-020, FR-021)", async ({ page }) => {
  await signIn(page, "/harbour/agents/app");
  await openSidebar(page);
  const touch = await page.evaluate(() => matchMedia("(pointer: coarse)").matches);
  const words: Record<string, RegExp> = { app: /^Working$/, site: /^Waiting$/, infra: /^Stale$/, docs: /^Not started$/, billing: /^Limited$/ }; // docs: as listed under HA-1
  for (const [name, word] of Object.entries(words)) {
    const row = agentRow(page, name);
    await expect(row.locator(".side-glyph svg"), name).toBeVisible();
    const press = row.getByRole("button");
    await expect(press.locator(".state-word"), name).toHaveText(word);
    await expect(press.locator(".state-age"), name).toHaveText(/^\S+$/);
    // The word and age are whole, however long the name: nothing clipped.
    expect(await press.evaluate((el) => el.scrollWidth <= el.clientWidth), name).toBe(true);
  }
  const press = agentRow(page, "site").getByRole("button");
  const panel = agentRow(page, "site").locator(".state-panel");
  await expect(panel).toHaveCount(0); // not on the page at rest: FR-024 is not hidden text
  // The keyboard: Enter opens it, Escape closes it and focus stays on the state. A panel closes when
  // the list scrolls, so the row is brought into view first, not by the focus's own scroll.
  await press.evaluate((el) => el.scrollIntoView({ block: "center", behavior: "instant" }));
  await press.focus();
  await page.keyboard.press("Enter");
  await expect(press).toHaveAttribute("aria-expanded", "true");
  await expect(panel).toBeVisible();
  await expect(panel).toContainText("Waiting on me");
  await expect(panel).toContainText(/Claude Code \(.+\).*ago/);
  await page.keyboard.press("Escape");
  await expect(panel).toHaveCount(0);
  await expect(press).toBeFocused();
  if (touch) {
    // Touch: a tap opens it, and a second tap closes it. Nothing is lost for want of a hover.
    await press.tap();
    await expect(panel).toBeVisible();
    await expect(panel).toContainText(/Claude Code \(.+\).*ago/);
    await press.tap();
    await expect(panel).toHaveCount(0);
  } else {
    // Hover: it opens, stays while the pointer reaches it, and goes when the pointer leaves.
    await press.hover();
    await expect(panel).toBeVisible();
    await panel.hover();
    await expect(panel).toBeVisible();
    await agentRow(page, "docs").locator(".side-link").hover();
    await expect(panel).toHaveCount(0);
  }
});

test("panes: another agent's terminal beside this one, its own session; closing it leaves the rest (016)", async ({ page }, info) => {
  test.skip(!["desktop", "wide"].includes(info.project.name), "the panes' chooser: one wide width");
  // Every user's layout on this browser, and the first form's, so the area starts as one pane.
  await page.addInitScript(() => {
    for (const key of Object.keys(localStorage)) if (key.startsWith("rubban.panes.") || key.startsWith("rubban.split.")) localStorage.removeItem(key);
  });
  await signIn(page, "/harbour/agents/app/terminal");
  const panes = page.locator(".thread-terminal .terminal-pane");
  await expect(panes).toHaveCount(1);
  // This service offers no pane shells (its hello names no "shells"), so the split button itself
  // opens the chooser of sessions, even with the partner tool on.
  await panes.first().getByRole("button", { name: say("en", "terminal.split_beside", { name: "app" }) }).click();
  await page.getByRole("button", { name: "studio", exact: true }).click();
  await expect(panes).toHaveCount(2);
  const pane = panes.filter({ hasText: "studio" });
  await expect(pane.locator(".terminal-state")).toHaveCount(0);
  // Two terminals, each the width of its half, and two different sessions.
  const keys = await page.locator(".thread-terminal [data-terminal]").evaluateAll((els) => els.map((el) => el.getAttribute("data-terminal")));
  expect(new Set(keys).size).toBe(2);
  await noOverflow(page);
  await axeClean(page);
  // Closing the pane closes only it, and the keyboard is left on the open session's pane.
  await pane.getByRole("button", { name: say("en", "terminal.split_close", { name: "studio" }) }).click();
  await expect(panes).toHaveCount(1);
  await expect(page.locator(".thread-terminal [data-terminal]")).toHaveCount(1);
  await expect(panes.first().locator(".terminal-pane-tools button").first()).toBeFocused();
});

test("a state's age moves on with no new event (FR-021)", async ({ page }, info) => {
  test.skip(!["desktop", "phone-390"].includes(info.project.name), "real time passes: one wide and one phone width");
  // The live feed's first cards pass, every later one is dropped: nothing new arrives.
  let seen = false;
  await page.routeWebSocket("**/api/v1/live", (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((m) => server.send(m));
    server.onMessage((m) => {
      if (typeof m === "string" && (JSON.parse(m) as { type?: string }).type === "cards") {
        if (seen) return;
        seen = true;
      }
      ws.send(m);
    });
  });
  await signIn(page, "/harbour/agents/app");
  await openSidebar(page);
  const age = agentRow(page, "docs").locator(".state-age");
  await expect(age).toHaveText(/^\S+$/);
  const app = agentRow(page, "app").locator(".state-age");
  const first = await app.textContent();
  await expect.poll(() => app.textContent(), { timeout: 70_000 }).not.toBe(first);
});

test("stale, unknown and missing are visible with no action (FR-022)", async ({ page }) => {
  await page.routeWebSocket("**/api/v1/live", (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((m) => server.send(m));
    server.onMessage((m) => {
      if (typeof m !== "string") return ws.send(m);
      const data = JSON.parse(m) as { type?: string; cards?: { name?: string; lane?: string; reason?: string | null }[] };
      if (data.type === "cards" && data.cards) {
        // studio's reading is unknown; billing has no session at all (missing).
        for (const c of data.cards) if (c.name === "studio") Object.assign(c, { lane: "unknown", reason: "unreadable" });
        data.cards = data.cards.filter((c) => c.name !== "billing");
      }
      ws.send(JSON.stringify(data));
    });
  });
  await signIn(page, "/harbour/agents/app");
  await openSidebar(page);
  await expect(agentRow(page, "infra").locator(".state-word")).toHaveText("Stale");
  await expect(agentRow(page, "studio").locator(".state-word")).toHaveText("Unknown");
  await expect(agentRow(page, "billing").locator(".state-word")).toHaveText(/^(Offline|Stopped)$/);
  for (const name of ["infra", "studio", "billing"]) await expect(agentRow(page, name).locator(".state-word")).toBeVisible();
});

test("a lost connection is loud at once, with nothing pressed, and counts nothing (FR-022, FR-032)", async ({ page }) => {
  let close: (() => void) | null = null;
  await page.routeWebSocket("**/api/v1/live", (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((m) => server.send(m));
    server.onMessage((m) => ws.send(m));
    close = () => {
      void ws.close();
      void server.close();
    };
  });
  await signIn(page, "/harbour/agents/app");
  await expect(page.locator(".banner-loud")).toHaveCount(0);
  await page.routeWebSocket("**/api/v1/live", (ws) => void ws.close()); // and it stays lost
  (close as (() => void) | null)?.();
  await expect(page.getByRole("alert").filter({ hasText: say("en", "header.reconnecting") })).toBeVisible();
  if (!isPhone(page)) {
    await expect(page.locator(".connection-lost")).toBeVisible();
    await expect(railNeeds(page)).toHaveCount(0); // last known is not current
  }
});

test("an open session's head: word, source and age together on one thin line; the word survives a long name (FR-023, FR-027)", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "the 1440 line; a phone's is a press, tested above");
  await signIn(page, "/harbour/agents/docs");
  const line = head(page).locator(".head-state-line");
  await expect(line.locator(".state-word")).toHaveText("Stopped");
  await expect(line.locator(".thread-age")).toHaveText(/^⁨rub command⁩, ⁨\d+ minutes ago⁩$/);
  expect((await head(page).boundingBox())?.height).toBeLessThanOrEqual(44);
});

// 016 layout: what the session gets, and that a switch never reconnects (FR-008, FR-013, SC-003, SC-004).
test("1440: one sidebar, one 44 px head; the terminal gets ≥ 140 columns and ≥ 75%; the switch never reconnects", async ({ page }, info) => {
  test.skip(!HAS_TMUX, "tmux is not installed here");
  test.skip(info.project.name !== "desktop", "measured at 1440 × 900");
  let sockets = 0;
  page.on("websocket", (ws) => {
    if (ws.url().includes("/term/")) sockets += 1;
  });
  await signIn(page, "/harbour/agents/app");
  await expect(page.locator(".inav, footer.app-footer, header.header, aside.context")).toHaveCount(0);
  await page.locator("#open-terminal").click();
  await expect.poll(() => terminalText(page)).toContain("demo app");
  const view = page.locator(".thread-terminal");
  const box = await view.boundingBox();
  expect(((box?.width ?? 0) * (box?.height ?? 0)) / (1440 * 900)).toBeGreaterThanOrEqual(0.75);
  const cols = await page.evaluate(() => (document.querySelector(".terminal-host") as (Element & { rubbanTerm?: { cols: number } }) | null)?.rubbanTerm?.cols ?? 0);
  expect(cols).toBeGreaterThanOrEqual(140);
  await page.getByRole("button", { name: say("en", "session.conversation"), exact: true }).click();
  await expect(view).toBeHidden();
  await expect(page.locator(".message-box")).toBeVisible();
  await page.locator("#open-terminal").click();
  await expect(view).toBeVisible();
  expect(sockets).toBe(1); // one connection across both switches
  await expect.poll(() => terminalText(page)).toContain("demo app");
  // An old address lands on the same place, and the rest of the board stays reachable.
  await page.goto("/harbour/agents/app/terminal");
  await expect(view).toBeVisible();
  await page.goBack();
});

test("the sidebar collapses, and the choice is remembered on this device; the way back says what needs you (FR-025)", async ({ page }) => {
  test.skip(isPhone(page), "a phone's is a drawer");
  await signIn(page, "/harbour/agents/app");
  await expect(rail(page)).toBeVisible();
  await page.getByRole("button", { name: say("en", "sidebar.collapse") }).click();
  await expect(rail(page)).toHaveCount(0);
  await page.reload();
  await expect(head(page)).toBeVisible();
  await expect(rail(page)).toHaveCount(0);
  await expect(page.locator(".sidebar-badge")).toBeVisible();
  await page.locator(".sidebar-open").click();
  await expect(rail(page)).toBeVisible();
});

test("phone: the sidebar is a drawer from the head's menu button, with the count as its badge; the terminal has ≥ 80% of the height (FR-025, SC-004)", async ({ page }, info) => {
  test.skip(!["phone", "phone-390"].includes(info.project.name), "the phone widths");
  await signIn(page, "/harbour/agents/app");
  await expect(rail(page)).toHaveCount(0);
  await expect(page.locator(".sidebar-badge")).toHaveText(/^\d+$/);
  await page.locator(".sidebar-open").click();
  await expect(rail(page)).toBeVisible();
  await agentRow(page, "site").locator(".side-link").click();
  await expect(rail(page)).toHaveCount(0); // going somewhere closes it
  await expect(head(page).locator(".thread-title")).toHaveText("site");
  if (HAS_TMUX) {
    await page.goto("/harbour/agents/app");
    await page.locator("#open-terminal").click();
    await expect.poll(() => terminalText(page)).toContain("demo app");
    const box = await page.locator(".thread-terminal").boundingBox();
    expect((box?.height ?? 0) / (page.viewportSize()?.height ?? 1)).toBeGreaterThanOrEqual(0.8);
  }
  await noOverflow(page);
});

test("every moved place is within two actions: the foot's menu and the palette (FR-031)", async ({ page }) => {
  await signIn(page, "/harbour/agents/app");
  await openAccount(page);
  for (const key of ["inav.search", "inav.usage", "inav.projects", "users.title", "readiness.title", "server.title", "danger.title", "agents.title", "settings_project.title", "console.title", "auth.sign_out"])
    await expect(page.getByRole(key === "console.title" || key === "auth.sign_out" ? "button" : "link", { name: say("en", key), exact: true }), key).toBeVisible();
  await page.keyboard.press("Escape");
  await page.keyboard.press("Escape");
  await page.locator("body").press("Control+k");
  const palette = page.locator(".palette");
  await expect(palette).toBeVisible();
  for (const key of ["inav.usage", "users.title", "server.title", "console.open", "statusbar.label"])
    await expect(palette.locator(".palette-label", { hasText: say("en", key) }).first(), key).toBeAttached();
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
  await expect(tileNames(page)).toHaveCount(MEMBERS.length);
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
    // 010 FR-018: the age once, the source beside it in small type, on every layout (V).
    await expect(t.locator(".tile-src"), name).toHaveText(/^.+$/);
    await expect(t.locator(".tile-src"), name).not.toHaveText(/ago$|now$/);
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
test("a working agent: Interrupt and its own Open in Claude app link in the head's menu", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/app");
  await expect(await headerAction(page, "Interrupt")).toBeEnabled();
  const open = (isPhone(page) ? page.locator("dialog.thread-sheet") : head(page)).getByRole("link", { name: /^Open (in Claude app|⁨app⁩ in the Claude app)$/ });
  await expect(open).toBeVisible({ timeout: 15_000 }); // once the demo session's hook has come
  await expect(open).toHaveAttribute("href", "https://claude.ai/code/session_demoapp00000");
  await expect(open).toHaveAttribute("target", "_blank");
  await page.keyboard.press("Escape");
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
  const menu = await moreMenu(page);
  await expect(menu.getByRole("link", { name: /Claude app/ })).toHaveCount(0);
  const app = menu.getByRole("button", { name: /Claude app/ });
  await expect(app).toHaveAttribute("aria-disabled", "true");
  await expect(app).toContainText("The session isn't running.");
  await axeClean(page);
  await page.keyboard.press("Escape");
  // The new-conversation choice starts from what docs' next session would get by the settings: off.
  await (await headerAction(page, "New conversation")).click();
  await expect(page.getByRole("dialog").getByRole("checkbox", { name: /Reachable from the Claude app/ })).not.toBeChecked();
  await noOverflow(page);
  await page.keyboard.press("Escape"); // looked at, never started here
  await page.goto("/#/p/harbour/t/studio");
  // Started with it: the header says so, with the Claude Code hook that said it and how long ago
  // (Constitution V), read to assistive technology.
  await expect(page.locator(".menu-panel, dialog.thread-sheet")).toHaveCount(0);
  const facts = await statusFacts(page);
  await expect(facts.locator(".thread-rc")).toBeVisible({ timeout: 15_000 });
  await expect(facts.locator(".thread-rc-age")).toHaveText(/^⁨Claude Code \((Notification|Stop|UserPromptSubmit)\)⁩, ⁨(now|\d+ (seconds?|minutes?) ago)⁩$/);
  await page.keyboard.press("Escape");
  await (await headerAction(page, "New conversation")).click();
  await expect(page.getByRole("dialog").getByRole("checkbox", { name: /Reachable from the Claude app/ })).toBeChecked();
});

test("live: a session's state follows its hooks, and the deck keeps its order by need", async ({ page }) => {
  await signIn(page);
  const site = badge(tile(page, "site"));
  await expect(site).toHaveAttribute("data-state", "waiting_on_me");
  // Approving the dialog makes Claude Code run the tool: PreToolUse arrives through rub-hook.
  hook("site", { hook_event_name: "PreToolUse", prompt_id: "p2", tool_name: "Bash" });
  await expect(site).toHaveAttribute("data-state", "working", { timeout: 2000 }); // SC-005
  expect(sorted(await deckRanks(page))).toBe(true); // 010 FR-018: it moved to the working group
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
  // Elsewhere in the board and back (no reload: a draft lives in this page, FR-091).
  await page.evaluate(() => {
    window.history.pushState(null, "", "/harbour/agents/lead"); // as a link of the board does
    window.dispatchEvent(new PopStateEvent("popstate"));
  });
  await expect(page.getByRole("heading", { level: 1, name: "Lead" })).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(/\/harbour\/agents\/studio$/);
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

test("the terminal opens only on request, in the main area, and switches back to the thread (FR-092, FR-013)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/studio");
  const open = page.locator("#open-terminal"); // the head's switch, at every width
  test.skip(!HAS_TMUX, "tmux is not installed here");
  await expect(open).toBeVisible(); // after live data
  await expect(page.locator(".terminal-frame")).toHaveCount(0); // never attaches on its own
  await open.click();
  await expect(page).toHaveURL(/\/harbour\/agents\/studio\/terminal(\?card=[^/]+)?$/);
  const frame = page.locator(".thread-terminal .terminal-frame");
  await expect(frame).toBeVisible();
  await expect(open).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("button", { name: say("en", "session.conversation"), exact: true }).click();
  await expect(page).toHaveURL(/\/harbour\/agents\/studio$/);
  await expect(frame).toBeHidden();
  await expect(open).toBeFocused();
  // Switching steps back: Back now leaves the thread, it never reopens the terminal.
  await page.goBack();
  await expect(page.locator(".thread-terminal:visible")).toHaveCount(0);
  await page.goForward();
  await expect(page).toHaveURL(/\/harbour\/agents\/studio$/);
  // Back also switches it, and focus returns to the button.
  await open.click();
  await expect(frame).toBeVisible();
  await page.goBack();
  await expect(frame).toBeHidden();
  await expect(open).toBeFocused();
  // The menu's Close ends the connection too.
  await open.click();
  await (await moreMenu(page)).getByRole("button", { name: "Close terminal" }).click();
  await expect(page.locator(".terminal-frame")).toHaveCount(0);
});

test("phone: the team, then a conversation, one thin bar above each (SC-011)", async ({ page }) => {
  test.skip(!isPhone(page), "phone layout only");
  await signIn(page);
  const bar = await page.locator(".page-bar").boundingBox();
  expect(bar?.height ?? 999).toBeLessThanOrEqual(48);
  await expect(page.locator(".deck-grid")).toBeVisible();
  await expect(band(page)).toBeInViewport(); // what needs you is on the first screen
  await tile(page, "studio").getByRole("link", { name: "studio" }).first().click();
  await expect(page.getByRole("heading", { level: 1, name: "studio" })).toBeVisible();
  await expect(page.locator(".deck-grid")).toHaveCount(0);
  await page.goBack(); // the way back up
  await expect(page).toHaveURL(/\/harbour$/);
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

test("no accessibility violations (WCAG 2.1 AA), every palette, light and dark (010 SC-004)", async ({ page }) => {
  test.setTimeout(180_000);
  // Measure settled colours: with reduced motion the board has no transitions mid-switch.
  await page.emulateMedia({ reducedMotion: "reduce" });
  await signIn(page);
  for (const path of ["/#/p/harbour", "/#/p/harbour/t/site"]) {
    await page.goto(path);
    await expect(page.locator(".perm").first()).toBeVisible();
    for (const palette of PALETTE_NAMES) {
      for (const theme of ["Light", "Dark"]) {
        await choose(page, palette, theme);
        await axeClean(page);
      }
    }
  }
});

test("comic style: AA in every palette, light and dark, and it survives a reload", async ({ page }) => {
  test.setTimeout(180_000); // 016: each palette is chosen through the drawer on a phone
  await page.emulateMedia({ reducedMotion: "reduce" });
  await signIn(page, "/#/p/harbour/t/site");
  await expect(page.locator(".perm").first()).toBeVisible();
  // 014: Comic style is the board's Style, a radio in Appearance
  let dialog = await openAppearance(page);
  const style = dialog.getByRole("group", { name: say("en", "settings.style"), exact: true });
  await style.getByRole("radio", { name: new RegExp(`^${say("en", "settings.comic_style")}`) }).check();
  await expect(page.locator("html")).toHaveAttribute("data-comic", "on");
  await closeAppearance(page, dialog);
  for (const palette of PALETTE_NAMES) {
    for (const theme of ["Light", "Dark"]) {
      await choose(page, palette, theme);
      await axeClean(page);
    }
  }
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-comic", "on");
  expect(((await (await page.request.get("/api/v1/me")).json()) as { comic: boolean }).comic).toBe(true);
  dialog = await openAppearance(page);
  await dialog.getByRole("group", { name: say("en", "settings.style"), exact: true }).getByRole("radio", { name: new RegExp(`^${say("en", "settings.style_plain")}`) }).check(); // leave it off for the next test
  await expect(page.locator("html")).not.toHaveAttribute("data-comic", /.*/);
});

test("theme choice survives a reload (FR-095)", async ({ page }) => {
  await signIn(page);
  const dialog = await openAppearance(page);
  await dialog.getByRole("radio", { name: "Dark", exact: true }).check();
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
});

test("a palette applies at once, survives a reload and leaves light/dark alone (010 US2)", async ({ page }) => {
  await signIn(page);
  await expect(page.locator("html")).toHaveAttribute("data-palette", "ember"); // the default
  // a phone's account menu is a bottom sheet (FR-015); a desktop's a menu
  await openAccount(page);
  await expect(page.locator(".account-sheet")).toHaveCount(isPhone(page) ? 1 : 0);
  await page.keyboard.press("Escape");
  const dialog = await openAppearance(page);
  await dialog.getByRole("radio", { name: "Dark", exact: true }).check();
  const slate = dialog.getByRole("button", { name: "Slate", exact: true });
  await expect(dialog.getByRole("button", { name: "Ember", exact: true })).toHaveAttribute("aria-pressed", "true");
  await slate.click();
  // no reload: the board recolours now, and the swatch says it is chosen (not by colour alone)
  await expect(page.locator("html")).toHaveAttribute("data-palette", "slate");
  await expect(slate).toHaveAttribute("aria-pressed", "true");
  await expect(slate.locator(".swatch-check")).toBeVisible();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-palette", "slate");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  expect(((await (await page.request.get("/api/v1/me")).json()) as { palette: string }).palette).toBe("slate");
});

test("no horizontal scroll at this width, on every 005 surface (SC-003)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/room");
  await expect(head(page)).toBeVisible();
  await noOverflow(page);
  for (const [path, ready] of [
    ["/#/", "#queue-needs"],
    ["/#/p/harbour", ".deck-grid"],
    ["/#/p/harbour/t/site", ".perm"],
    ["/#/p/harbour/t/app", ".thread-head"],
  ] as const) {
    await page.goto(path);
    await expect(page.locator(ready).first()).toBeVisible();
    await noOverflow(page);
  }
});

test("a long Remote Control name never widens the page; its whole name is in the session's facts", async ({ page }) => {
  const long = "Harbour release review for the billing and site migration, with the whole team!!";
  expect(long).toHaveLength(80);
  await rewriteCards(page, (c) => {
    if (c.name === "app")
      Object.assign(c, { remote_control: { url: "https://claude.ai/code/session_demoapp00000", kind: "session" }, remote_control_name: long });
  });
  await signIn(page, "/#/p/harbour/t/app");
  const word = head(page).locator(".state-word");
  await expect(word).toBeVisible();
  await noOverflow(page);
  expect(await word.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true); // the state word never gives way
  const said = `Remote Control on. Its name on claude.ai and in the Claude app: ${iso(long)}`;
  await expect((await statusFacts(page)).getByText(said)).toBeVisible();
});

test("Arabic: right-to-left, no English UI text, names stay left-to-right", async ({ page }) => {
  await signIn(page);
  await openAccount(page);
  await page.locator("#lang").selectOption("ar");
  await page.keyboard.press("Escape");
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  if (isPhone(page)) await page.keyboard.press("Escape"); // the account sheet, then the drawer
  await expect(rail(page).locator(".wordmark").or(page.locator(".page-bar .wordmark")).first()).toBeVisible();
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
  const surfaces = "header, nav, .deck, .thread-head, .composer, .thread-record-note";
  for (const path of ["/#/p/harbour", "/#/p/harbour/t/studio"]) {
    await page.goto(path);
    await expect(page.locator(".sidebar, .sidebar-open").first()).toBeVisible();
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
  await expect.poll(bg).toBe("rgb(27, 29, 33)"); // Ember --bg, dark (#1b1d21)
  await page.emulateMedia({ colorScheme: "light" });
  await expect.poll(bg).toBe("rgb(228, 225, 220)"); // Ember --bg, light (#e4e1dc)
});

test("removing a user asks first", async ({ page }, info) => {
  const name = `remove-me-${info.project.name}`;
  const r = await page.request.post("/api/v1/auth/login", { data: { username: "owner", password: PASSWORD } });
  const { csrf } = (await r.json()) as { csrf: string };
  await page.request.post("/api/v1/users", { data: { username: name, password: PASSWORD }, headers: { "x-rubban-csrf": csrf } });
  await page.request.post("/api/v1/auth/logout", { headers: { "x-rubban-csrf": csrf } });
  await signIn(page);
  await openAccount(page);
  await page.getByRole("link", { name: "Users" }).click();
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
  // An address that cannot be read is just an unknown place: Home, never a blank board.
  await expect(page.getByRole("heading", { level: 1, name: "Overview" })).toBeVisible();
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
  await expect(await recordNote(page)).toContainText("as Claude Code reports them"); // kept
  await noOverflow(page);
  await axeClean(page);
});

test("every thread is labelled as a record, phones included (Constitution VI)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/studio");
  const note = await recordNote(page); // on a phone, behind the head's ⓘ (010 FR-007)
  await expect(note).toBeVisible();
  await expect(note).toContainText("as Claude Code reports them");
});

test("Esc closes the topmost layer only: the @ picker, not the floating terminal", async ({ page }, info) => {
  test.skip(!["desktop", "wide"].includes(info.project.name), "the floating window, once");
  await signIn(page, "/#/p/harbour/t/room");
  const open = page.locator("#open-terminal");
  test.skip(!HAS_TMUX, "tmux is not installed here");
  await expect(open).toBeVisible(); // after live data
  await open.click();
  await (await moreMenu(page)).getByRole("button", { name: "Overlay" }).click();
  await expect(page.locator("aside.terminal-window")).toBeVisible();
  const box = page.getByPlaceholder(/Message the lead/);
  await box.fill("@");
  await expect(page.getByRole("listbox")).toBeVisible();
  await box.press("Escape");
  await expect(page.getByRole("listbox")).toHaveCount(0);
  await expect(page.locator("aside.terminal-window")).toBeVisible(); // still open
  await box.fill("");
  await page.locator("aside.terminal-window").getByRole("button", { name: "Docked" }).click();
  await page.getByRole("button", { name: say("en", "session.conversation"), exact: true }).click();
});

test("a session with no signal needs you too; one Rubban stopped does not (FR-104)", async ({ page }) => {
  await signIn(page);
  const infra = band(page).locator(".band-item", { hasText: "infra" });
  await expect(badge(infra)).toHaveAttribute("data-state", "stale");
  await expect(band(page).locator(".band-item", { hasText: "docs" })).toHaveCount(0); // its own stop, said on its tile
  await openSidebar(page);
  await expect(railNeeds(page).locator("li.side-row", { hasText: "infra" })).toBeVisible();
  await expect(railNeeds(page).locator("li.side-row", { hasText: "docs" })).toHaveCount(0);
});

test("a thread says where its state comes from, and how old it is, phones included (Constitution V)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/site");
  const observed = (await threadFacts(page)).locator(".thread-age");
  await expect(observed).toBeVisible();
  await expect(observed).toHaveText(/^⁨Claude Code \(.+\)⁩, ⁨.+⁩$/);
  await page.goto("/#/p/harbour/t/docs");
  await expect((await threadFacts(page)).locator(".thread-age")).toHaveText(/⁨rub command⁩, ⁨.+⁩$/);
});

test("sign-in puts the cursor in Username", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByLabel("Username")).toBeFocused();
});

test("message snippets read from their own start in either direction", async ({ page }) => {
  await signIn(page);
  await expect(tile(page, "studio").locator(".tile-last")).toHaveAttribute("dir", "auto");
});

test("Ctrl+] leaves the terminal for the head's switch; touch screens get the key bar", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/studio");
  const open = page.locator("#open-terminal");
  test.skip(!HAS_TMUX, "tmux is not installed here");
  await expect(open).toBeVisible(); // after live data
  await open.click();
  const frame = page.locator(".terminal-frame");
  await expect(frame).toBeVisible();
  await expect(frame).toHaveAttribute("aria-label", `Terminal of ${iso("studio")}`); // one sentence (XI)
  await expect(page.locator(".terminal-state")).toHaveCount(0, { timeout: 15_000 }); // live
  await page.locator(".terminal-frame .xterm-screen").click();
  await page.keyboard.press("Control+BracketRight");
  await expect(open).toBeFocused();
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
  // 014: the panel names what was not saved and offers Try again; the menu keeps the short note
  const dialog = await openAppearance(page);
  await dialog.getByRole("radio", { name: "Dark", exact: true }).check();
  await expect(dialog.getByRole("status").filter({ hasText: "Not saved" })).toBeVisible();
  await expect(dialog.getByRole("button", { name: say("en", "wizard.try_again") })).toBeVisible();
  await closeAppearance(page, dialog);
  await openAccount(page);
  await expect(page.getByRole("status").filter({ hasText: say("en", "settings.not_saved") })).toBeVisible();
});

test("offline, the board says Reconnecting and never last-known counts (akhiq T090 cycle 5)", async ({ page }) => {
  // The feed is cut mid-session, with cards already on screen, and refused while reconnecting.
  let live = true;
  const feeds: { close: () => Promise<void> }[] = [];
  await page.routeWebSocket("**/api/v1/live", (ws) => {
    if (!live) return void ws.close();
    feeds.push(ws);
    ws.connectToServer();
  });
  await signIn(page);
  await expect(page).toHaveTitle(/^\(⁨\d+⁩\)/); // live: counted
  live = false;
  for (const ws of feeds) await ws.close();
  await expect(page.locator(".banners").getByText("Reconnecting…")).toBeVisible();
  await expect(page.locator("#needs-you")).toHaveCount(0);
  await expect(page).toHaveTitle("Rubban"); // the tab title drops the count too (cycle 6)
  // The menu button's badge drops its count with it.
  await expect(page.locator(".sidebar-badge")).toHaveCount(0);
});

test("failures read as sentences: terminal and users list (akhiq T090 cycle 5)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/studio");
  // A terminal that cannot start: a sentence, not a raw error body in a frame.
  await page.routeWebSocket(/\/term\//, (ws) => void ws.close({ code: 1011 }));
  const open = page.locator("#open-terminal");
  test.skip(!HAS_TMUX, "tmux is not installed here");
  await expect(open).toBeVisible(); // after live data
  await open.click();
  await expect(page.getByRole("alert").filter({ hasText: "The terminal could not start" })).toBeVisible();
  await page.getByRole("button", { name: say("en", "session.conversation"), exact: true }).click();
  // A users list that cannot load says so, never an empty table.
  await page.route("**/api/v1/users", (r) => (r.request().method() === "GET" ? r.fulfill({ status: 500, body: "{}" }) : r.fallback()));
  await page.goto("/#/users");
  await expect(page.getByRole("status").filter({ hasText: "Something went wrong" })).toBeVisible();
});

// --- 005 T039: a thread that uses the screen (016: the sidebar and one line) ----------------

test("1440: the sidebar and the thread side by side, the head on one row (T039)", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "the 1440 layout");
  await signIn(page, "/#/p/harbour/t/app");
  const [r, t] = await Promise.all([rail(page), page.locator("section.thread-full")].map((l) => l.boundingBox()));
  expect(r && t).toBeTruthy();
  if (!r || !t) return;
  expect(r.x + r.width).toBeLessThanOrEqual(t.x + 1);
  expect(t.x + t.width).toBeLessThanOrEqual(1440);
  // The head is one row: title, state and every action share it.
  const title = await head(page).locator(".thread-title").boundingBox();
  for (const action of await head(page).locator(".thread-actions > *:visible").all()) {
    const box = await action.boundingBox();
    expect(box && title && box.y < title.y + title.height && title.y < box.y + box.height).toBe(true);
  }
  await expect(head(page).locator(".head-state-line .state[data-state=working]")).toBeVisible();
});

test("1280: a /terminal address lands in the main area, beside the sidebar, nothing scrolls sideways (T039, FR-013)", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "the first wide width");
  await page.setViewportSize({ width: 1280, height: 800 });
  await signIn(page, "/#/p/harbour/t/studio/terminal");
  await expect(page.locator(".shell")).toHaveAttribute("data-layout", "wide");
  await expect(page.locator(".thread-terminal")).toBeVisible();
  await expect(page.locator("dialog.terminal-sheet")).toHaveCount(0);
  await expect(rail(page)).toBeVisible();
  await noOverflow(page);
});

// At wide widths the live session pane is hidden unless shown: its facts are the session strip's,
// so the thread keeps the width. The header's "Live session" shows it, its › hides it, and the
// choice holds for every thread on this device.
test("2000: messages keep their measure, the sidebar stays its size (T039, SC-002)", async ({ page }, info) => {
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
  expect((await rail(page).boundingBox())?.width ?? 1e9).toBeLessThanOrEqual(16 * rem); // the sidebar stays quiet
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

test("1024: the session's facts open as a sheet, Escape closes it and focus returns (T039)", async ({ page }, info) => {
  test.skip(info.project.name !== "tablet", "the split layout at 1024");
  await signIn(page, "/#/p/harbour/t/app");
  const facts = await statusFacts(page);
  await expect(facts).toContainText(say("en", "context.session"));
  await axeClean(page);
  await page.keyboard.press("Escape");
  await expect(facts).toHaveCount(0);
  await expect(head(page).getByRole("button", { name: "More actions" })).toBeFocused();
});

test("768 to 1279: the thread header fits beside the rail, nothing scrolls sideways (T039, SC-003)", async ({ page }, info) => {
  test.skip(info.project.name !== "tablet", "split widths, set here one by one");
  await signIn(page, "/#/p/harbour/t/infra");
  for (const width of [768, 900, 1100, 1279]) {
    await page.setViewportSize({ width, height: 800 });
    await page.reload();
    await expect(page.locator(".shell")).toHaveAttribute("data-layout", "split");
    await expect(head(page).getByRole("group", { name: say("en", "session.view") })).toBeVisible();
    // The name is never clipped to nothing, and the page never scrolls sideways.
    expect(await page.locator("#thread-title").evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
    await noOverflow(page);
  }
});

test("360 and 390: the head holds the menu button, the name and state, the switch and ⋯ (T039, FR-027)", async ({ page }, info) => {
  test.skip(!["phone", "phone-390"].includes(info.project.name), "the phone widths");
  await signIn(page, "/#/p/harbour/t/app"); // working: Interrupt is offered, from ⋯
  await expect(head(page).locator(".sidebar-open")).toBeVisible();
  const shown = head(page).locator(".thread-actions > *:visible");
  await expect(shown).toHaveCount(2);
  await expect(shown.nth(0)).toHaveClass(/view-switch/);
  await expect(shown.nth(1)).toHaveClass(/thread-more/);
  expect((await head(page).boundingBox())?.height ?? 99).toBeLessThanOrEqual(48);
  const menu = await moreMenu(page);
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
  await expect(tabs).toHaveCount(0); // FR-028: only with two or more open
  await expect(page).toHaveURL(/\/harbour\/agents\/app$/);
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
  // The row that holds the key: the fixture's app runs in HA-2 and its lead in HA-3, and an agent is
  // listed under its conversation (no sidebar on a phone: its own page).
  await page.keyboard.press("Alt+Digit1");
  await expect(page).toHaveURL(/\/harbour\/(agents\/app|HA-2)$/);
  await page.keyboard.press("Alt+Digit0");
  await expect(page).toHaveURL(/\/harbour\/(agents\/lead|HA-3)$/);
  await page.goto("/#/p/harbour/t/studio");
  const box = page.getByPlaceholder(`Message ${iso("studio")}`);
  await box.fill("draft");
  await box.press("Alt+Digit1");
  await expect(page).toHaveURL(/\/harbour\/agents\/studio$/);
  await expect(box).toHaveValue("draft"); // typed nothing
  await box.fill("");
});

test("the session's menu has History and Lock; its facts, 008's usage facts, and 006's Compact and Restart (T051, SC-007)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/app");
  // The tool strip's are in the head's menu; 007: each workbench tool the card lists as on.
  const tools = await moreMenu(page);
  await expect(tools.getByRole("link", { name: "History" })).toBeVisible();
  await expect(tools.getByRole("button", { name: "Lock" })).toBeVisible();
  for (const tool of await workbenchTools(page, "harbour", "app")) await expect(tools.getByRole("button", { name: say("en", `toolbar.${tool}`), exact: true })).toBeVisible();
  await page.keyboard.press("Escape");
  let bar = await statusFacts(page);
  // Where a reading comes from: a line on screen under it, unfolded or in the phone's sheet (010 FR-006).
  const whyText = async (fact: Locator, re: RegExp) => expect(fact.locator(".fact-why")).toHaveText(re);
  await expect(bar.locator(".statusbar-facts dt").first()).toHaveText("Model");
  await expect(bar.locator(".statusbar-facts dt").last()).toHaveText("Conversation");
  // The model Claude Code reports wins over the launch's --model=opus, with its source and age.
  await expect(bar.locator("dd").first()).toHaveText("claude-opus-5-5");
  await whyText(bar.locator(".statusbar-facts > div").first(), /^From Claude Code's status line, /);
  // 008: effort, context and lines from Claude Code's status line (a value, or "—" with why).
  for (const term of ["Effort", "Context", "Lines"]) await expect(bar.locator("dt", { hasText: new RegExp(`^${term}$`) })).toHaveCount(1);
  await expect(bar.locator(".statusbar-facts")).not.toContainText(/token|plan/i); // no token totals, no plan windows here
  await expect(bar.locator(".statusbar-actions").getByRole("button")).toHaveText(["Compact", "Restart"]); // 006 US4
  await expect(bar.locator(".facts dt")).toHaveText(["This turn", "Started", "Session", "Path"]); // what the live session pane held
  // infra started without a model choice; Claude Code still reports one (the demo's reading is
  // hours old), so that shows, with its source. A dash with why is proved in the unit tests.
  await page.goto("/#/p/harbour/t/infra");
  bar = await statusFacts(page);
  await expect(bar.locator("dd").first()).toHaveText("claude-opus-5-5");
  await whyText(bar.locator(".statusbar-facts > div").first(), /^From Claude Code's status line, /);
});

test("the foot's menu says the connection and both versions; the connection's quiet mark is at rest (T051, FR-024)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/app");
  await openAccount(page);
  const facts = page.locator(".menu-facts");
  await expect(facts).toContainText("Board connected");
  await expect(facts).toContainText(/Rubban ⁨\S+⁩/);
  await expect(facts).toContainText(/Claude Code ⁨2\.1\.306⁩ · (meets|below) ⁨\S+⁩/); // the demo's stand-in
  await page.keyboard.press("Escape");
  await expect(page.locator(".connection-mark svg")).toBeVisible();
});

test("phones: the drawer holds every section, each a 44px target (T051, FR-025, FR-031)", async ({ page }) => {
  test.skip(!isPhone(page), "the phone layout");
  await signIn(page, "/#/p/harbour");
  const button = page.locator(".sidebar-open");
  expect((await button.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(44);
  await expect(button).toContainText(/\u2068\d+\u2069 needs? you/); // the count, said
  await openSidebar(page);
  for (const row of await rail(page).locator(".side-link, .side-foot-link").all()) expect((await row.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(44);
  await agentRow(page, "Lead").locator(".side-link").click(); // the Lead runs in HA-3: it opens there
  await expect(page).toHaveURL(/\/harbour\/HA-3$/);
  await expect(rail(page)).toHaveCount(0); // going somewhere closed it
  await openSidebar(page);
  await rail(page).getByRole("link", { name: say("en", "sidebar.overview") }).click();
  await expect(page).toHaveURL(/:\d+\/$/);
  await expect(page.locator("#queue-needs")).toBeVisible();
  await page.goto("/-/more"); // an old link
  await expect(page.locator("#queue-needs")).toBeVisible();
  // A thread waiting on you is the longest screen: the menu button stays on top of it, tappable.
  await page.goto("/#/p/harbour/t/site");
  await expect(page.locator(".perm[data-form=full]")).toBeVisible();
  await button.click({ timeout: 5_000 });
  await expect(rail(page)).toBeVisible();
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
  if (!isPhone(page)) {
    // A phone's rows are text only (010 FR-013): their session controls are in the opened item.
    await expect(page.locator(".queue-item .session-part").first()).toBeVisible();
    await tall(".queue-item .session-part");
  }
  await noOverflow(page);
  await page.goto("/#/p/harbour");
  await expect(page.locator(".deck-grid li.tile")).toHaveCount(6);
  await tall(".tile .session-control-icon .session-part");
  await tall(".band .perm[data-form=compact] .action-buttons .button");
  await noOverflow(page);
  await page.goto("/#/p/harbour/t/room");
  await tall(".view-switch-part");
  await tall(".sidebar-open, .sidebar .side-link");
  await noOverflow(page);
});

// 008 (T117): Claude Code's own figures from its status line, seeded over 14 days for harbour
// (tests/fixtures/board_demo.py seed_usage). harbour shows cost; atlas does not.
// The session's facts, in their sheet (016: on demand, from its menu).
const fact = (page: Page, term: string | RegExp) =>
  page
    .locator("dialog.statusbar-sheet .statusbar-facts > div")
    .filter({ has: page.locator("dt", { hasText: typeof term === "string" ? exact(term) : term }) });
/** Where a fact comes from: the line under it, unfolded or in the phone's sheet (010). */
const factWhy = async (_page: Page, f: Locator, re: RegExp) => expect(f.locator(".fact-why")).toHaveText(re);

test("008: studio's status bar shows effort, a context meter, lines and cost as Claude Code's estimate (T117)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/studio");
  await statusFacts(page);
  await expect(fact(page, "Effort").locator("dd").first()).toHaveText("high");
  const meter = fact(page, "Context").getByRole("meter", { name: "Context" });
  await expect(meter).toHaveAttribute("aria-valuenow", "61");
  await expect(fact(page, "Context").locator(".ctx-text")).toHaveText(/61%.*122K.*200K/); // the % as text too
  const lines = fact(page, "Lines");
  await expect(lines.locator("dd").first()).toContainText("+412");
  await expect(lines.locator("dd").first()).toContainText(/[-−]96/);
  await factWhy(page, lines, /^Claude Code's count of this session's edits/);
  // harbour shows cost: one fact, labelled as Claude Code's estimate, an LTR island.
  const cost = fact(page, "Claude Code's estimate");
  await expect(cost).toHaveCount(1);
  await expect(cost.locator("dd").first()).toContainText("$14.86");
  await expect(cost.locator("dd bdi[dir=ltr]").first()).toBeVisible();
  await factWhy(page, cost, /^Claude Code's estimate at list price, not a bill/);
});

test("008: a Rate-limited session says when its full 5-hour window resets (T117)", async ({ page }) => {
  hook("billing", { hook_event_name: "StopFailure", prompt_id: "p4", error: "rate_limit" });
  await signIn(page, "/#/p/harbour/t/billing");
  await expect((await threadFacts(page)).locator(".thread-detail")).toHaveText(/^Claude Code reported a usage limit · resets ⁨.+⁩$/);
});

test("008: the foot's menu shows the plan windows with their reset times (T117)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/app");
  await openAccount(page);
  const plan = page.getByRole("group", { name: "Plan usage" });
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
    await expect(convs.locator("a.usage-conv").first()).toHaveAttribute("href", /^\/-\/record\//);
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

test("004 F1: an agent's progress shows on its thread and tile while it works, then goes", async ({ page }) => {
  await signIn(page, "/harbour/agents/studio");
  await expect(agentLog(page).or(page.getByText("No messages yet."))).toBeVisible();
  // The hooks Claude Code sends as a turn runs, through the real rub-hook path, held open here so
  // each place can be looked at.
  const turn = `e2e-progress-${Date.now()}`;
  hook("studio", { hook_event_name: "UserPromptSubmit", prompt_id: turn, prompt: "progress probe" });
  hook("studio", { hook_event_name: "PreToolUse", prompt_id: turn, tool_name: "Read" });
  hook("studio", { hook_event_name: "PostToolUse", prompt_id: turn, tool_name: "Read" });
  hook("studio", { hook_event_name: "PreToolUse", prompt_id: turn, tool_name: "Grep" });
  const line = page.locator(".thread-activity .thread-progress");
  await expect(line).toHaveText(PROGRESS, { timeout: 5000 });
  await expect(line.locator("bdi[dir=ltr]").first()).toHaveText("Grep"); // as reported, LTR
  await page.goto("/#/p/harbour");
  await expect(tile(page, "studio").locator(".tile-last")).toHaveText(PROGRESS);
  hook("studio", { hook_event_name: "Stop", prompt_id: turn, last_assistant_message: "(e2e) progress probe done" });
  await expect(tile(page, "studio").locator(".tile-last")).not.toHaveText(/^Last: /, { timeout: 5000 });
  await page.goto("/#/p/harbour/t/studio");
  await expect(line).toHaveCount(0);
  // The stand-in's own turn: progress while it runs its tools, gone once it has answered.
  await compose(page, "studio", `Progress ${Date.now()}`);
  await expect(line).toHaveText(PROGRESS, { timeout: 5000 });
  await expect(line).toHaveCount(0, { timeout: 15_000 });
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
  await expect(lastReply(page).locator(".message-actions").getByRole("status")).toHaveText("Copied"); // 019: code blocks have their own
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
  // Where the file opens: a drawer from 768, a sheet on a phone (016: never a column).
  const viewer = page.locator(layout === "phone" ? "dialog.file-sheet" : "dialog.file-drawer");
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
  await viewer.getByRole("button", { name: "Close", exact: true }).click();
  await expect(viewer).toHaveCount(0);
  await expect(chips.nth(0)).toBeFocused(); // back to the chip that opened it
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

/** Open a workbench tool from the thread: its button on the session strip, or on a phone the ⋯ menu. */
async function openWorkbench(page: Page, _member: string, label: string, more = "More actions"): Promise<void> {
  await (await moreMenu(page, more)).getByRole("button", { name: label, exact: true }).click();
}

/** The tool pane: the sheet or drawer over the board. */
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
  const menu = await moreMenu(page);
  for (const label of ["Files", "PRs & CI", "Memory"]) await expect(menu.getByRole("button", { name: label, exact: true })).toBeVisible();
  await expect(menu.getByRole("button", { name: "Partner", exact: true })).toHaveCount(0);
  await page.keyboard.press("Escape");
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
  test.skip(!HAS_TMUX, "tmux is not installed here");
  await signIn(page, "/#/p/harbour/t/studio");
  await openWorkbench(page, "studio", "Partner");
  const pane = page.getByRole("region", { name: say("en", "workbench.partner.title") });
  await expect(pane.getByRole("heading", { level: 2 })).toHaveText("Your shell, not the agent's");
  await expect(pane.locator(".context-terminal")).toHaveCount(0); // only when asked
  await pane.getByRole("button", { name: "Open your shell" }).click();
  const frame = pane.locator(".context-terminal");
  await expect(frame).toBeVisible({ timeout: 15_000 });
  await expect(frame.locator(".terminal-host")).toHaveAttribute("dir", "ltr"); // the terminal is always LTR
  await expect(frame).toHaveAttribute("aria-label", say("en", "workbench.partner.frame_title", { name: "studio" }));
  // A shell of its own, in studio's folder: never studio's session window.
  await expect.poll(() => paneFolder("rub_harbour_studio_partner", "shell", true), { timeout: 10_000 }).toMatch(/[/\\]ws[/\\]studio$/);
});

test("007 K7: with every tool off (atlas), no tool buttons, and each tool route answers 404", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "one run is enough: the routes do not depend on width");
  await signIn(page, "/#/p/atlas/t/mobile");
  await expect(page.getByRole("heading", { level: 1, name: "mobile" })).toBeVisible();
  const tools = await moreMenu(page);
  await expect(tools.getByRole("link", { name: "History" })).toBeVisible();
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

// --- 010: the phone board (spec US3 to US5, SC-001 to SC-003, SC-005) ----------------------------

/** The share of the visible height the message list gets (the empty note where there are none). */
const messagesShare = (page: Page) =>
  page.evaluate(() => {
    const el = document.querySelector(".messages") ?? document.querySelector(".thread-empty-note");
    if (!el) return 0;
    const r = el.getBoundingClientRect();
    const vh = window.visualViewport?.height ?? window.innerHeight;
    return Math.max(0, Math.min(vh, r.bottom) - Math.max(0, r.top)) / vh;
  });

test("390 × 844: a thread is mostly conversation, the lead's too (010 SC-001)", async ({ page }, info) => {
  test.skip(info.project.name !== "phone-390", "measured at 390 × 844");
  await signIn(page, "/#/p/harbour/t/app");
  await expect(page.locator(".messages-list > li").first()).toBeVisible();
  expect(await messagesShare(page)).toBeGreaterThanOrEqual(0.6);
  await page.goto("/#/p/harbour/t/room");
  await expect(page.locator(".messages-list > li").first()).toBeVisible();
  expect(await messagesShare(page)).toBeGreaterThanOrEqual(0.6);
  // One thin head, the record's notice in its menu, no subtitle, one row for the box.
  await expect(page.locator(".thread-record-note")).toHaveCount(0);
  await expect(page.locator(".thread-sub")).toHaveCount(0);
  await expect(page.locator(".composer-hint")).toHaveCount(0);
});

test("390 × 500, focus in the box: the last message and the box stay on screen under the one thin head (010 SC-002, FR-009)", async ({ page }, info) => {
  test.skip(info.project.name !== "phone-390", "a phone with its keyboard open");
  await page.setViewportSize({ width: 390, height: 500 });
  await signIn(page, "/#/p/harbour/t/app");
  for (const thread of ["app", "room"]) {
    await page.goto(`/#/p/harbour/t/${thread}`);
    const box = page.locator(".message-box");
    const last = page.locator(".messages-list > li").last();
    await expect(last).toBeVisible();
    await box.focus();
    const onScreen = async (height: number) => {
      const b = await box.boundingBox();
      const m = await last.boundingBox();
      expect(b && b.y >= 0 && b.y + b.height <= height).toBe(true);
      expect(m && m.y + m.height > 0 && m.y < (b?.y ?? 0)).toBe(true); // above the box, not covered
    };
    await onScreen(500);
    // The keyboard: the visual viewport shrinks below the layout viewport (iOS Safari, Chrome Android).
    await page.evaluate(() => {
      const vv = window.visualViewport as VisualViewport;
      Object.defineProperty(vv, "height", { configurable: true, get: () => 300 });
      vv.dispatchEvent(new Event("resize"));
    });
    await expect(page.locator("html")).toHaveAttribute("data-keyboard", "open");
    await expect(head(page)).toBeVisible();
    await onScreen(300);
    await box.blur();
    await expect(page.locator("html")).not.toHaveAttribute("data-keyboard", "open");
    await page.evaluate(() => delete (window.visualViewport as unknown as Record<string, unknown>).height);
  }
});

test("844 × 390, a phone in landscape: the same folding, and the box never covers the messages (010 edge case)", async ({ page }, info) => {
  test.skip(info.project.name !== "phone-390", "a phone turned sideways");
  await page.setViewportSize({ width: 844, height: 390 });
  await signIn(page, "/#/p/harbour/t/app");
  await expect(head(page)).toBeVisible();
  const list = await page.locator(".messages").boundingBox();
  const form = await page.locator("form.composer").boundingBox();
  expect(list && form && list.height >= 80 && list.y + list.height <= form.y + 1).toBe(true);
  await noOverflow(page);
  // A very short screen: the sidebar a drawer, every other action once, in ⋯.
  await expect(page.locator(".sidebar-open")).toBeVisible();
  await head(page).getByRole("button", { name: "More actions" }).click();
  const visible = (role: "link" | "button", name: string) =>
    page.getByRole(role, { name, exact: true }).filter({ visible: true });
  await expect(visible("link", "History")).toHaveCount(1);
  await expect(visible("button", "New conversation")).toHaveCount(1);
  await expect(visible("button", "Interrupt")).toHaveCount(1); // app is working: offered
  await expect(visible("button", say("en", "statusbar.label"))).toHaveCount(1); // its session's facts
});

test("phone: Session facts opens every reading with its source and age, and ⋯ opens as a sheet (010 FR-006, FR-015)", async ({ page }) => {
  test.skip(layoutOf(page) !== "phone", "phone layout only");
  await signIn(page, "/#/p/harbour/t/app");
  const sheet = await statusFacts(page);
  await expect(sheet.locator(".fact-why").first()).toBeVisible();
  await expect(sheet.locator(".fact-why", { hasText: /status line.*ago/ }).first()).toBeVisible();
  await expect(sheet.getByRole("button", { name: say("en", "statusbar.compact") })).toBeVisible();
  await axeClean(page);
  await sheet.getByRole("button", { name: say("en", "context.close") }).click();
  await expect(sheet).toHaveCount(0);
  await page.getByRole("button", { name: say("en", "thread.more") }).click();
  const more = page.locator("dialog.thread-sheet");
  await expect(more).toBeVisible();
  const box = await more.boundingBox();
  const vh = page.viewportSize()?.height ?? 0;
  expect(box && box.y >= 0 && box.y + box.height <= vh + 1 && box.height <= vh * 0.86).toBe(true); // never runs off screen
  await axeClean(page);
  await page.keyboard.press("Escape");
  await expect(more).toHaveCount(0);
  await expect(page.getByRole("button", { name: say("en", "thread.more") })).toBeFocused();
});

test("phone: a pending permission keeps the one-row box off, with its reason above it (010 US3-5, Constitution IV)", async ({ page }) => {
  test.skip(layoutOf(page) !== "phone", "phone layout only");
  await signIn(page, "/#/p/harbour/t/site");
  const form = page.locator("form.composer.is-one-row");
  await expect(form.locator(".message-box")).toBeDisabled();
  await expect(form.locator("button[type=submit]")).toBeDisabled();
  await expect(form.locator(".composer-status")).toHaveText(say("en", "composer.blocked.waiting_on_me"));
});

test("phone: a press on an unavailable Terminal shows why on screen (010 SC-003, FR-011)", async ({ page }) => {
  test.skip(layoutOf(page) !== "phone", "phone layout only");
  await rewriteCards(page, (c) => {
    if (c.name === "app") Object.assign(c, { terminal_state: "off", terminal_available: false });
  });
  await signIn(page, "/#/p/harbour/t/app");
  const terminal = page.locator("#open-terminal");
  await expect(terminal).toHaveAttribute("aria-disabled", "true");
  await terminal.click({ force: true }); // a finger presses it; Playwright waits for aria-disabled
  await expect(page).not.toHaveURL(/terminal$/);
  await expect(page.locator(".why-note")).toContainText(say("en", "terminal.off"));
  await noOverflow(page);
});

test("phone terminal: the key bar sends exactly one key per press into that session; the text size changes and is kept (010 US4)", async ({ page }) => {
  test.skip(!HAS_TMUX, "tmux is not installed here");
  test.skip(layoutOf(page) !== "phone", "phone layout only");
  await signIn(page, "/#/p/harbour/t/app");
  test.skip(!(await page.evaluate(() => matchMedia("(pointer: coarse)").matches)), "the key bar is for touch screens");
  // At its prompt (the stand-in's "❯"): the keys land in its input line.
  await expect.poll(() => paneText("app").trimEnd().endsWith("\u276f"), { timeout: 15_000 }).toBe(true);
  await page.locator("#open-terminal").click();
  const keys = page.getByRole("toolbar", { name: say("en", "terminal.keys") });
  await expect(keys).toBeVisible({ timeout: 15_000 });
  await expect(keys.getByRole("button")).toHaveCount(10); // with ⇧Tab (D-36) and Select (016)
  await expect(page.locator(".terminal-state")).toHaveCount(0, { timeout: 15_000 }); // live
  // Every key's label whole, at 360 too (none clipped: Ctrl+C is the longest).
  for (const key of await keys.getByRole("button").all()) {
    expect(await key.evaluate((b) => b.scrollWidth <= b.clientWidth), await key.textContent() ?? "").toBe(true);
  }
  // One Tab moves the session's cursor to the next tab stop: exactly one, never two.
  const before = paneCursor("app");
  await keys.getByRole("button", { name: say("en", "terminal.key.tab"), exact: true }).click();
  await expect.poll(() => paneCursor("app")).toBe((Math.floor(before / 8) + 1) * 8);
  await keys.getByRole("button", { name: say("en", "terminal.key.enter"), exact: true }).click();
  await expect.poll(() => paneCursor("app")).toBe(0); // an empty line: nothing was sent as a turn
  // Text size: the terminal's own option, in the head's menu, remembered on this device.
  await moreMenu(page);
  const now = page.locator(".terminal-size-now");
  const size = Number(await now.textContent());
  await page.getByRole("button", { name: say("en", "terminal.size_up") }).click();
  await expect(now).toHaveText(String(size + 1));
  expect(await page.locator(".terminal-host").evaluate((h) => (h as unknown as { rubbanTerm: { options: { fontSize: number } } }).rubbanTerm.options.fontSize)).toBe(size + 1);
  expect(await page.evaluate(() => localStorage.getItem("rubban.terminal.font_size"))).toBe(String(size + 1));
  await page.getByRole("button", { name: say("en", "terminal.size_down") }).click();
  await expect(now).toHaveText(String(size));
  await expect(page.locator(".terminal-host")).toHaveCSS("direction", "ltr");
  await page.keyboard.press("Escape");
  await noOverflow(page);
});

// 010 FR-019: Docked or Overlay on split and wide. Docked is the layout's own place: the drawer
// beside the thread from 1280, the thread's column between 768 and 1279. Overlay is a floating
// window, not modal: the board around it stays usable.
test("split and wide: Docked is the main area; Overlay floats, not modal, remembered (010 FR-019, 016 FR-013)", async ({ page }, info) => {
  test.skip(!HAS_TMUX, "tmux is not installed here");
  test.skip(info.project.name !== "wide" && info.project.name !== "tablet", "measured at 2000 and 1024 wide");
  await signIn(page, "/#/p/harbour/t/app");
  await page.evaluate(() => localStorage.removeItem("rubban.terminal.place"));
  await page.locator("#open-terminal").click();
  const inLayout = page.locator(".thread-terminal");
  const floating = page.locator("aside.terminal-window");
  await expect(inLayout).toBeVisible();
  const menu = await moreMenu(page);
  const place = menu.getByRole("group", { name: say("en", "terminal.place") });
  await expect(place.getByRole("button", { name: say("en", "terminal.place_docked") })).toHaveAttribute("aria-pressed", "true"); // the default
  await place.getByRole("button", { name: say("en", "terminal.place_overlay") }).click();
  await expect(floating).toBeVisible();
  await expect(inLayout).toBeHidden();
  const overlay = floating.getByRole("button", { name: say("en", "terminal.place_overlay") });
  await expect(overlay).toHaveAttribute("aria-pressed", "true");
  // A box that floats over the board, not the whole screen.
  const box = await floating.boundingBox();
  const width = page.viewportSize()?.width ?? 0;
  expect(box && box.x > 0 && box.x + box.width < width).toBe(true);
  await expect(page.locator(".terminal-frame")).toBeVisible();
  await axeClean(page);
  // Not modal: the board beside it still takes a press (its menus open over the window), and it stays.
  await page.getByRole("button", { name: say("en", "account.menu") }).click();
  await expect(page.locator(".menu-item", { hasText: say("en", "console.title") })).toBeVisible();
  await page.keyboard.press("Escape"); // the menu's, first
  await expect(floating).toBeVisible();
  // Remembered on this device: it opens as an Overlay next time; Docked brings its place back.
  await page.reload(); // the address still opens the terminal
  await expect(floating).toBeVisible();
  await floating.getByRole("button", { name: say("en", "terminal.place_docked") }).click();
  await expect(inLayout).toBeVisible();
  await expect(floating).toHaveCount(0);
  expect(await page.evaluate(() => localStorage.getItem("rubban.terminal.place"))).toBe("docked");
  await page.getByRole("button", { name: say("en", "session.conversation"), exact: true }).click();
});

test("the floating terminal moves by its head, resizes from its corner, by keyboard too; remembered and kept on screen (010 FR-019)", async ({ page }, info) => {
  test.skip(!HAS_TMUX, "tmux is not installed here");
  test.skip(info.project.name !== "wide", "measured at 2000 wide");
  await signIn(page, "/#/p/harbour/t/app");
  await page.evaluate(() => {
    localStorage.setItem("rubban.terminal.place", "overlay");
    localStorage.removeItem("rubban.terminal.window");
  });
  await page.locator("#open-terminal").click();
  const win = page.locator("aside.terminal-window");
  await expect(win).toBeVisible();
  const at = async () => {
    const b = await win.boundingBox();
    expect(b).not.toBeNull();
    return b ?? { x: 0, y: 0, width: 0, height: 0 };
  };
  const near = (a: number, b: number) => expect(Math.abs(a - b)).toBeLessThanOrEqual(2);
  const first = await at();
  near(first.x, (2000 - first.width) / 2); // centred the first time
  // Dragged by its head (its title, not a control).
  const title = await win.locator(".terminal-title").boundingBox();
  if (!title) throw new Error("no title");
  await page.mouse.move(title.x + 5, title.y + 5);
  await page.mouse.down();
  await page.mouse.move(title.x + 5 - 200, title.y + 5 - 100, { steps: 5 });
  await page.mouse.up();
  const moved = await at();
  near(moved.x, first.x - 200);
  near(moved.y, first.y - 100);
  // Resized from its end corner.
  const corner = await win.locator(".terminal-resize").boundingBox();
  if (!corner) throw new Error("no corner");
  await page.mouse.move(corner.x + corner.width / 2, corner.y + corner.height / 2);
  await page.mouse.down();
  await page.mouse.move(corner.x + corner.width / 2 - 150, corner.y + corner.height / 2 - 80, { steps: 5 });
  await page.mouse.up();
  const sized = await at();
  near(sized.width, moved.width - 150);
  near(sized.height, moved.height - 80);
  near(sized.x, moved.x);
  // The keyboard: arrows on its grip move it, Shift+arrows resize it.
  const grip = win.getByRole("button", { name: say("en", "terminal.window_move") });
  await grip.focus();
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("Shift+ArrowDown");
  const keyed = await at();
  near(keyed.x, sized.x + 16);
  near(keyed.height, sized.height + 16);
  // Remembered on this device; kept fully on a smaller screen.
  await page.reload();
  await expect(win).toBeVisible();
  const again = await at();
  near(again.x, keyed.x);
  near(again.width, keyed.width);
  await page.setViewportSize({ width: 900, height: 600 });
  await expect.poll(async () => {
    const b = await at();
    return b.x >= 0 && b.y >= 0 && b.x + b.width <= 901 && b.y + b.height <= 601;
  }).toBe(true);
  await page.setViewportSize({ width: 2000, height: 1140 });
  await page.evaluate(() => {
    localStorage.removeItem("rubban.terminal.place");
    localStorage.removeItem("rubban.terminal.window");
  });
});

// 016 FR-003, FR-004: a wheel is xterm's own history, tmux is not involved, and the first key after
// it reaches the session as pressed.
test("a wheel stays in the board's terminal, and the first key after it reaches the session (016)", async ({ page }, info) => {
  test.skip(!HAS_TMUX, "tmux is not installed here");
  test.skip(info.project.name !== "wide", "a wheel: once, at 2000 wide");
  await signIn(page, "/#/p/harbour/t/app");
  await page.locator("#open-terminal").click();
  await expect(page.locator(".xterm-screen")).toBeVisible({ timeout: 15_000 });
  await expect(page.locator(".terminal-state")).toHaveCount(0, { timeout: 15_000 }); // live
  const before = paneText("app").trimEnd();
  const box = await page.locator(".xterm-screen").boundingBox();
  expect(box).not.toBeNull();
  if (!box) return;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.wheel(0, -240);
  await page.waitForTimeout(200);
  expect(paneInMode("app")).toBe(false);
  await page.locator(".xterm-helper-textarea").focus();
  await page.keyboard.press("z");
  await expect.poll(() => paneText("app").trimEnd(), { timeout: 10_000 }).toMatch(/[^z]z$/);
  expect(paneText("app").trimEnd().slice(0, -1).trimEnd()).toBe(before);
  await expect.poll(() => terminalText(page)).toMatch(/z\s*$/);
  await page.keyboard.press("Backspace");
  await expect.poll(() => paneText("app").trimEnd(), { timeout: 10_000 }).toBe(before);
  await page.getByRole("button", { name: say("en", "session.conversation"), exact: true }).click();
});

test("phone: Home's rows are full-width text, Retry on its own line (010 FR-013)", async ({ page }) => {
  test.skip(layoutOf(page) !== "phone", "phone layout only");
  await signIn(page, "/#/");
  const rows = page.locator("li.queue-item");
  await expect(rows.first()).toBeVisible();
  await expect(page.locator("li.queue-item .session-control")).toHaveCount(0);
  for (const row of await rows.all()) {
    const r = await row.boundingBox();
    const text = await row.locator(".queue-link").boundingBox();
    expect(r && text && text.width / r.width >= 0.6).toBe(true);
  }
  const retry = page.locator("li.queue-item .retry");
  if ((await retry.count()) > 0) {
    const link = await retry.first().locator("xpath=..").locator(".queue-link").boundingBox();
    const button = await retry.first().boundingBox();
    expect(link && button && button.y >= link.y + link.height - 1).toBe(true); // below the text
  }
});

test("phone: the menu button's badge and the drawer's Needs you are the same number (010 FR-014)", async ({ page }) => {
  test.skip(layoutOf(page) !== "phone", "phone layout only");
  await signIn(page, "/#/");
  const badge = page.locator(".sidebar-badge");
  await expect(badge).toBeVisible();
  const count = (await badge.textContent()) ?? "";
  await openSidebar(page);
  await expect(railNeeds(page).locator("#needs-you .count")).toHaveText(count);
});

// 010 FR-017 (the maintainer's unfolded foldable): touch at a split width folds the same chrome.
test.describe("touch at split widths (010 FR-017)", () => {
  test.use({ hasTouch: true, isMobile: true });

  test("an unfolded foldable or a tablet, by touch: messages take ≥ 60% of the thread column", async ({ page }, info) => {
    test.skip(!["foldable", "tablet"].includes(info.project.name), "the foldable and tablet widths, with touch");
    // Unfolded, as the maintainer's device: split by width, tall, touch (only the pointer folds it).
    if (info.project.name === "foldable") await page.setViewportSize({ width: 900, height: 1000 });
    await signIn(page, "/#/p/harbour/t/room");
    for (const thread of ["room", "app"]) {
      await page.goto(`/#/p/harbour/t/${thread}`);
      await expect(page.locator(".messages-list > li").first()).toBeVisible();
      await expect(page.locator("form.composer.is-one-row")).toBeVisible();
      await expect(page.locator(".thread-record-note")).toHaveCount(0); // in the head's menu
      const share = await page.evaluate(() => {
        const column = document.querySelector("section.thread")?.getBoundingClientRect();
        const list = document.querySelector(".messages")?.getBoundingClientRect();
        return column && list ? list.height / column.height : 0;
      });
      expect(share, thread).toBeGreaterThanOrEqual(0.6);
      await noOverflow(page);
    }
    await axeClean(page);
  });
});

test("a desktop keeps the conversation's room: one head, a one-row box; the notice is in the menu (010 FR-017)", async ({ page }, info) => {
  test.skip(!["desktop", "wide"].includes(info.project.name), "fine pointer, tall enough");
  await signIn(page, "/#/p/harbour/t/app");
  await expect(page.locator(".session-strip, .session-panel")).toHaveCount(0); // no strip: the head is all
  const [h, log] = await Promise.all([head(page).boundingBox(), page.locator(".messages").boundingBox()]);
  expect((h?.y ?? 0) + (h?.height ?? 0)).toBeLessThanOrEqual((log?.y ?? 0) + 1);
  await expect(page.locator("form.composer.is-one-row")).toBeVisible();
  await expect(page.locator(".composer-hint")).toHaveCount(0); // the shortcut is Send's hover
  await expect(page.locator("form.composer button[type=submit]")).toHaveAttribute("title", say("en", "composer.hint"));
  await expect(page.locator(".thread-record-note")).toHaveCount(0);
  await expect(await recordNote(page)).toContainText("as Claude Code reports them");
});

// 010 T062 (FR-018, US6): a tile is one link to its thread, with Terminal and the Claude app
// beside it; one state line with the age once; agents that need you, then working ones, first.
const SHOTS = process.env.RUBBAN_E2E_SHOTS; // a folder for review screenshots, when set

test("010 deck: each tile is one link with nothing inside it, its controls beside it, its age once (T062)", async ({ page }, info) => {
  await signIn(page);
  await expect(page.locator(".deck-grid li.tile")).toHaveCount(6);
  for (const t of await page.locator(".deck-grid li.tile").all()) {
    const name = (await t.locator(".tile-name").textContent()) ?? "";
    await expect(t.locator("a.tile-link"), name).toHaveCount(1);
    await expect(t.locator("a.tile-link").locator("a[href], button, input, select, textarea, [tabindex]"), name).toHaveCount(0);
    await expect(t.locator(".tile-tools .session-control"), name).toHaveCount(1);
    expect(await t.locator(".tile-tools").evaluate((el) => el.closest("a") === null), name).toBe(true);
    const age = ((await t.locator(".tile-age").textContent()) ?? "").trim();
    expect(age, name).toMatch(/ago$|^now$/);
    // On screen once: hidden text for assistive tech (a reading's own source and age) aside.
    const seen = await t.evaluate((el) => {
      const copy = el.cloneNode(true) as HTMLElement;
      copy.querySelectorAll(".visually-hidden").forEach((h) => h.remove());
      return copy.textContent ?? "";
    });
    expect(seen.split(age).length - 1, name).toBe(1);
  }
  expect(sorted(await deckRanks(page))).toBe(true);
  // Pressing the tile's body opens its thread.
  await tile(page, "docs").locator(".tile-state").click();
  await expect(page).toHaveURL(/\/harbour\/agents\/docs$/);
  await page.goto("/#/p/harbour");
  await expect(page.locator(".deck-grid li.tile")).toHaveCount(6);
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/deck-${info.project.name}.png`, fullPage: true });
  await noOverflow(page);
  await axeClean(page);
});

/** The live feed with these members' sessions started and idle, no turn yet, their threads empty. */
async function freshAgents(page: Page, names: string[]): Promise<void> {
  await page.routeWebSocket("**/api/v1/live", (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((m) => server.send(m));
    server.onMessage((m) => {
      if (typeof m !== "string") return ws.send(m);
      const data = JSON.parse(m) as { type?: string; cards?: Record<string, unknown>[]; threads?: Record<string, unknown[]> };
      if (data.type === "cards")
        for (const c of data.cards ?? [])
          if (names.includes(String(c.name)))
            Object.assign(c, { lane: "idle", reason: "no_turn_yet", error: false, progress: null, tool: null, permission: null, source: "hook:SessionStart", turn_from: null });
      if (data.type === "threads" && data.threads) for (const n of names) if (n in data.threads) data.threads[n] = [];
      ws.send(JSON.stringify(data));
    });
  });
}

test("010 deck: idle agents with nothing to show fold into one roster row of links (T062)", async ({ page }, info) => {
  await freshAgents(page, ["app", "infra", "studio", "billing"]);
  await signIn(page);
  const roster = page.locator(".deck-roster");
  await expect(roster.locator(".roster-h")).toContainText(`${iso("4")} idle · waiting for their first instruction`);
  await expect(roster.locator(".roster-h .roster-src")).toHaveText(/^Claude Code \(⁨?SessionStart⁩?\)$/); // once (V)
  await expect(roster.locator(".roster-name .roster-src")).toHaveCount(0);
  await expect(roster.getByRole("link")).toHaveCount(4);
  // Needs you and the rest stay tiles, needs you first: site (waiting), then docs (stopped).
  await expect(tileNames(page)).toHaveText(["site", "docs"]);
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/roster-${info.project.name}.png`, fullPage: true });
  await noOverflow(page);
  await axeClean(page);
  const target = roster.getByRole("link", { name: /studio/ });
  if (await page.evaluate(() => matchMedia("(pointer: coarse)").matches))
    expect((await target.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(44);
  await target.click();
  await expect(page).toHaveURL(/\/harbour\/agents\/studio$/);
});

// 010 T061 (FR-021, US8): a mode set in Claude Code beyond default or plan shows as a badge, with
// its source and age, on the tile, the thread head and the queue row. Rubban never acts on it.
test("010 permission mode: Auto mode on the tile, the thread head and the queue; default shows nothing (T061)", async ({ page }, info) => {
  const at = new Date(Date.now() - 90_000).toISOString();
  await rewriteCards(page, (c) => {
    if (c.name === "site") c.permission_mode = { value: "auto", source: "hook", at, age_seconds: 90 };
    if (c.name === "app") c.permission_mode = { value: "default", source: "hook", at, age_seconds: 90 };
    if (c.name === "studio") c.permission_mode = { value: "plan", source: "hook", at, age_seconds: 90 };
  });
  await signIn(page);
  const flag = tile(page, "site").locator(".mode-flag");
  await expect(flag.locator(".mode-flag-word")).toHaveText("Auto mode");
  await expect(flag.locator(".mode-flag-src")).toHaveText(/Claude Code.*(minute|second)s? ago/);
  await expect(tile(page, "app").locator(".mode-flag")).toHaveCount(0);
  await expect(tile(page, "studio").locator(".mode-flag")).toHaveCount(0);
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/mode-deck-${info.project.name}.png`, fullPage: true });
  await axeClean(page);
  await page.goto("/#/p/harbour/t/site");
  if (layoutOf(page) !== "wide") {
    // The line with no room: the word, and a press says where it came from and how old it is.
    const press = head(page).getByRole("button", { name: /Auto mode/ });
    await press.click();
    await expect(page.locator(".why-note")).toContainText(/Auto mode.*Claude Code.*ago.*never changes it/);
  } else {
    await expect(head(page).locator(".mode-flag-word")).toHaveText("Auto mode");
    await expect(head(page).locator(".mode-flag-src")).toHaveText(/Claude Code.*ago/);
  }
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/mode-thread-${info.project.name}.png` });
  await axeClean(page);
  await page.goto("/");
  const row = page.locator(".queue-item", { hasText: "site" }).first();
  await expect(row.locator(".mode-flag-word")).toHaveText("Auto mode");
  await expect(row.locator("a.queue-link .mode-flag")).toHaveCount(1);
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/mode-queue-${info.project.name}.png` });
  await noOverflow(page);
  await axeClean(page);
});

// --- 011 US1: a conversation (a ticket) lists only its agents ----------------------------------
// The demo's tickets (tests/fixtures/board_demo.py): HA-3 (Lead + site, newest), HA-2 (on app),
// HA-1 "Release plan for version 2" (Lead's stopped thread; docs not started; infra busy elsewhere).

// 016: the open conversation's agents, grouped under the lead in the sidebar (FR-030).
const roster = (page: Page) => page.locator(".sidebar-scroll"); // the open conversation's, and the other agents
const rosterRow = (page: Page, name: string) =>
  roster(page)
    .locator(".side-conversation-group.is-current > .side-rows > li.side-row, section:has(#side-agents) li.side-row")
    .filter({ has: page.locator(".side-name", { hasText: exact(name) }) });
const rosterNames = (page: Page) => roster(page).locator(".side-conversation-group.is-current li.side-row .side-name");

test("a conversation's agents are grouped under the lead, with their real states (011 FR-011, FR-016; 016 FR-030)", async ({ page }) => {
  await signIn(page, "/harbour/HA-1?pane=open"); // an old address: the conversation it names
  await openSidebar(page);
  await expect(rosterNames(page)).toHaveText(["Lead", "docs", "infra"]);
  await expect(rosterRow(page, "docs")).toHaveClass(/is-sub/);
  await expect(rosterRow(page, "Lead").locator(".state-word")).toHaveText(say("en", "roster.state.stopped"));
  await expect(rosterRow(page, "infra")).toContainText("Busy in another conversation");
  await expect(rosterRow(page, "docs")).toContainText("Not started");
  // An agent running in another open conversation is listed there; the rest stay apart from the
  // group. Asked for, every other agent is here, each with Add.
  for (const m of ["studio", "billing"]) {
    await expect(rosterRow(page, m)).not.toHaveClass(/is-sub/);
    await expect(rosterRow(page, m).getByRole("button", { name: `Add ${iso(m)} to this conversation` })).toHaveCount(0);
  }
  await expect(rosterRow(page, "app")).toHaveCount(0);
  await roster(page).getByRole("button", { name: "Show all agents" }).click();
  await expect(roster(page).getByRole("button", { name: "Show all agents" })).toHaveAttribute("aria-pressed", "true");
  for (const m of ["app", "site", "studio", "billing"]) await expect(rosterRow(page, m).getByRole("button", { name: `Add ${iso(m)} to this conversation` })).toBeVisible();
  await expect(rosterNames(page)).toHaveText(["Lead", "docs", "infra"]);
  await noOverflow(page);
  await axeClean(page);
  // Where a thread stands in it: its session's facts.
  await page.goto("/harbour/HA-1");
  const facts = await statusFacts(page);
  await expect(facts.locator(".ticket-line .ticket-ref bdi[dir='ltr']")).toHaveText("HA-1");
  await expect(facts.locator(".roster-first")).toHaveText(say("en", "roster.started_here"));
  await expect(facts).toContainText(say("en", "roster.state.stopped"));
  await page.keyboard.press("Escape");
  // Opening an agent outside it starts nothing (FR-017): by its address it says so and offers Add.
  await page.goto("/harbour/HA-1?agent=app");
  await expect(page.locator("main")).toContainText(say("en", "roster.not_in", { name: "app", ref: "HA-1" }));
  const t = (await (await page.request.get("/api/v1/projects/harbour/tickets")).json()) as { items: { ref: string; roster: unknown[] }[] };
  expect(t.items.find((x) => x.ref === "HA-1")?.roster).toHaveLength(3);
  await noOverflow(page);
  await axeClean(page);
});

test("a thread shows which conversation it is in: reference in its head; title and where it came from in its facts (FR-035)", async ({ page }) => {
  await signIn(page, "/harbour/HA-3-site");
  await expect(page.getByRole("heading", { level: 1, name: "site" })).toBeVisible();
  await expect(head(page).locator(".ticket-ref bdi[dir='ltr']")).toHaveText("HA-3");
  // Its session is the one running for this conversation: site waits on you here.
  await expect(head(page).locator("[data-state]").first()).toHaveAttribute("data-state", "waiting_on_me");
  await openSidebar(page);
  await expect(rosterNames(page)).toHaveText(["Lead", "site"]);
  await expect(rosterRow(page, "site").locator("a.side-link")).toHaveAttribute("aria-current", "page");
  if (isPhone(page)) await page.keyboard.press("Escape");
  const line = (await statusFacts(page)).locator(".ticket-line");
  await expect(line.locator(".ticket-title")).toHaveText("Where are we with the pricing page?");
  await expect(line.locator(".ticket-title-source")).toHaveText(say("en", "roster.title_source.first_message"));
  await page.keyboard.press("Escape");
  await noOverflow(page);
  await axeClean(page);
});

test("a reference opens its conversation; the project reopens the one last open here (FR-005, FR-011a)", async ({ page }) => {
  await signIn(page, "/harbour/ha-3-site"); // a thread's own reference, as typed: written as shown
  await expect(page).toHaveURL(/\/harbour\/HA-3-site$/);
  await page.goto("/harbour/2"); // a bare number, within the project
  await expect(page).toHaveURL(/\/harbour\/HA-2$/);
  await expect(page.getByRole("heading", { level: 1, name: "app" })).toBeVisible(); // the agent it started on
  await page.goto("/harbour/HA-1?pane=open");
  await expect(page.locator("#thread-title")).toBeVisible();
  await openSidebar(page);
  await expect(rosterNames(page)).toHaveText(["Lead", "docs", "infra"]);
  await page.goto("/harbour/continue"); // the last one open on this device, for this user
  await expect(page).toHaveURL(/\/harbour\/HA-1$/);
  await page.reload();
  await expect(page.getByRole("heading", { level: 1, name: "Lead" })).toBeVisible();
  // Without one remembered: the most recently active.
  await page.evaluate(() => localStorage.clear());
  await page.goto("/harbour/continue");
  await expect(page).toHaveURL(/\/harbour\/HA-3$/);
  // Every way into the project's threads opens it there: Home's project link, for one.
  await page.goto("/");
  await page.locator("li.project-card", { has: page.locator("#project-harbour") }).getByRole("link", { name: "harbour" }).click();
  await expect(page).toHaveURL(/\/harbour\/HA-3$/);
  await page.goto("/#/p/harbour/c/HA-99"); // an old address, still read
  await expect(page.locator("main")).toContainText(say("en", "roster.not_found", { ref: "HA-99" }));
});

test("Arabic: the conversation's agents read right to left; references and names stay left to right", async ({ page }) => {
  await prefer(page, "ar");
  await signIn(page, "/harbour/HA-1?pane=open");
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  await openSidebar(page);
  await expect(rosterRow(page, "infra")).toContainText(say("ar", "roster.state.busy_elsewhere"));
  await expect(rosterRow(page, "docs").locator(".side-name bdi[dir='ltr']")).toHaveText("docs");
  await roster(page).getByRole("button", { name: say("ar", "roster.show_all") }).click();
  await expect(rosterRow(page, "app").getByRole("button", { name: say("ar", "roster.add_label", { name: "app" }) })).toBeVisible();
  // The row's start is the reading start: on the right in Arabic.
  const row = await rosterRow(page, "docs").locator("a.side-link").boundingBox();
  const glyph = await rosterRow(page, "docs").locator(".side-glyph").boundingBox();
  expect((glyph?.x ?? 0) + (glyph?.width ?? 0)).toBeGreaterThan((row?.x ?? 0) + (row?.width ?? 0) / 2);
  await noOverflow(page);
  await axeClean(page);
});

test("removing an agent asks first, keeps its records and lists it with the others (FR-012)", async ({ page }) => {
  await signIn(page, "/harbour/HA-1?agent=docs"); // from its own head's ⋯ (016)
  const menu = await moreMenu(page);
  await menu.getByRole("button", { name: "Remove from this conversation" }).click();
  const confirm = menu.locator(".confirm");
  await expect(confirm.locator(".confirm-text")).toHaveText(say("en", "roster.remove_confirm", { name: "docs" }));
  await confirm.getByRole("button", { name: "Remove from this conversation" }).click();
  await openSidebar(page);
  await expect(rosterNames(page)).toHaveText(["Lead", "infra"]); // docs left
  await roster(page).getByRole("button", { name: "Show all agents" }).click();
  await expect(rosterRow(page, "docs").getByRole("button", { name: `Add ${iso("docs")} to this conversation` })).toBeVisible();
});

// --- 011 US2/US4/US5: a busy agent's choice, the Lead's requests, the conversation's own actions --

test("adding a busy agent offers switch or run alongside, naming where it runs; nothing starts (FR-020)", async ({ page }) => {
  await signIn(page, "/harbour/HA-1?pane=open");
  await openSidebar(page);
  await roster(page).getByRole("button", { name: "Show all agents" }).click();
  await rosterRow(page, "app").getByRole("button", { name: `Add ${iso("app")} to this conversation` }).click();
  const dialog = page.getByRole("dialog", { name: say("en", "choice.title", { name: "app" }) });
  await expect(dialog).toContainText(say("en", "choice.busy_elsewhere", { name: "app", refs: "HA-2" }));
  await expect(dialog.getByRole("list", { name: say("en", "choice.holders") }).locator("bdi[dir='ltr']")).toHaveText("HA-2");
  await expect(dialog.getByRole("button", { name: say("en", "choice.switch") })).toBeVisible();
  await expect(dialog.getByRole("button", { name: say("en", "choice.alongside") })).toBeVisible();
  await expect(dialog).toContainText(say("en", "choice.alongside_hint", { name: "app" })); // be careful asking for changes
  await noOverflow(page);
  await axeClean(page);
  // Running alongside is confirmed in its own dialog, naming what already runs there (FR-023).
  await dialog.getByRole("button", { name: say("en", "choice.alongside") }).click();
  const shared = page.getByRole("dialog", { name: say("en", "shared_start.title", { name: "app" }) });
  await expect(shared.locator(".busy-holders bdi[dir='ltr']")).toHaveText("HA-2");
  await expect(shared.locator(".shared-write")).toHaveText(/./); // what Rubban knows of it, or "not known"
  await expect(shared.getByRole("button", { name: "Cancel" })).toBeFocused(); // the safe choice first
  await axeClean(page);
  await shared.getByRole("button", { name: "Cancel" }).click();
  await expect(shared).toHaveCount(0);
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(dialog).toHaveCount(0);
  const t = (await (await page.request.get("/api/v1/projects/harbour/tickets")).json()) as { items: { ref: string; roster: { agent: string }[] }[] };
  expect(t.items.find((x) => x.ref === "HA-1")?.roster.map((a) => a.agent)).not.toContain("app");
});

test("a mention of an agent busy elsewhere opens the same choice and pastes nothing (FR-020)", async ({ page }) => {
  await signIn(page, "/harbour/HA-3"); // the Lead: the thread it started on
  const text = `Ask app ${Date.now()}`;
  await page.locator("form.composer").getByRole("button", { name: say("en", "composer.mention") }).click();
  await page.getByRole("option", { name: "@app" }).click();
  await page.getByLabel(say("en", "room.message_label")).fill(text);
  await page.getByRole("button", { name: say("en", "room.send"), exact: true }).click();
  const dialog = page.getByRole("dialog", { name: say("en", "choice.title", { name: "app" }) });
  await expect(dialog).toContainText(say("en", "choice.busy_elsewhere", { name: "app", refs: "HA-2" }), { timeout: 15_000 });
  await axeClean(page);
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByLabel(say("en", "room.message_label"))).toHaveValue(text); // still in the box
  await expect(page.getByRole("log")).not.toContainText(text); // never sent
});

test("the Lead's request waits in Needs you; deciding it is its own action (FR-014)", async ({ page }) => {
  // The demo's Lead never asks: one request is shown to the board as the service would send it.
  const item = {
    kind: "agent_request", request: "rq-e2e", ticket: "t-e2e", ref: "HA-3", title: "Where are we with the pricing page?",
    agent: "docs", requested_at: new Date(Date.now() - 60_000).toISOString(), holders: [],
  };
  await page.routeWebSocket("**/api/v1/live", (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((m) => server.send(m));
    server.onMessage((m) => {
      if (typeof m !== "string") return ws.send(m);
      const data = JSON.parse(m) as { type?: string; projects?: { project: string; needs_you: number; needs_you_items: unknown[] }[] };
      if (data.type === "summary")
        for (const p of data.projects ?? [])
          if (p.project === "harbour") {
            p.needs_you_items = [...p.needs_you_items, item];
            p.needs_you += 1;
          }
      ws.send(JSON.stringify(data));
    });
  });
  let decided: unknown = null;
  await page.route("**/api/v1/agent-requests/rq-e2e", async (route) => {
    decided = route.request().postDataJSON();
    await route.fulfill({ status: 202, contentType: "application/json", body: JSON.stringify({ request: "rq-e2e", decision: "decline" }) });
  });
  await signIn(page, "/");
  const row = page.locator("li.queue-item", { hasText: say("en", "queue.title.agent_request", { agent: "docs" }) });
  await expect(row).toContainText(say("en", "queue.kind.agent_request"));
  await expect(row.locator(".queue-ref bdi")).toHaveText("HA-3");
  await row.locator("a.queue-link").click();
  await expect(page).toHaveURL(/\/-\/queue\/harbour\/rq-e2e$/);
  const detail = page.locator(".request-detail");
  await expect(detail.getByRole("heading", { level: 1 })).toHaveText(say("en", "queue.title.agent_request", { agent: "docs" }));
  await expect(detail).toContainText(say("en", "request.what", { agent: "docs", ref: "HA-3" }));
  await expect(detail.getByRole("button", { name: say("en", "request.approve"), exact: true })).toBeVisible();
  await noOverflow(page);
  await axeClean(page);
  await detail.getByRole("button", { name: say("en", "request.decline") }).click();
  await expect.poll(() => decided).toEqual({ decision: "decline", choice: "start" });
});

// --- 012 US9: what needs you, answered where you are (SC-011) ---------------------------------

/** The Lead's requests shown to the board as the service would send them (the demo's Lead never
 *  asks): one per agent in `agents`, in the same conversation, the first the oldest. Each stays
 *  until answered: the next summary leaves it out, as after an answer anywhere. One agent's
 *  request has the id `id`; several have `<id>-<agent>`. */
async function leadRequest(page: Page, id: string, ref: string, alone = false, agents: readonly string[] = ["docs"]) {
  const items = agents.map((agent, i) => ({
    kind: "agent_request", request: agents.length === 1 ? id : `${id}-${agent}`, ticket: `t-${id}`, ref,
    title: "Where are we with the pricing page?", agent,
    requested_at: new Date(Date.now() - 60_000 * (agents.length + 1 - i)).toISOString(), holders: [],
  }));
  const present = new Set(items.map((i) => i.request));
  let last: string | null = null;
  let send: ((m: string) => void) | null = null;
  const shape = (m: string) => {
    const data = JSON.parse(m) as { type?: string; projects?: { project: string; needs_you: number; needs_you_items: unknown[] }[] };
    if (data.type === "summary")
      for (const p of data.projects ?? []) {
        if (alone) [p.needs_you_items, p.needs_you] = [[], 0]; // only these requests: answered, the overlay closes
        const shown = items.filter((i) => present.has(i.request));
        if (p.project === "harbour") [p.needs_you_items, p.needs_you] = [[...p.needs_you_items, ...shown], p.needs_you + shown.length];
      }
    return JSON.stringify(data);
  };
  await page.routeWebSocket("**/api/v1/live", (ws) => {
    const server = ws.connectToServer();
    send = (m) => ws.send(m);
    ws.onMessage((m) => server.send(m));
    server.onMessage((m) => {
      if (typeof m !== "string") return ws.send(m);
      if ((JSON.parse(m) as { type?: string }).type === "summary") last = m;
      ws.send(shape(m));
    });
  });
  const decided: unknown[] = [];
  /** Which requests were answered, in order. */
  const answered: string[] = [];
  for (const { request } of items)
    await page.route(`**/api/v1/agent-requests/${request}`, async (route) => {
      const body = route.request().postDataJSON() as { decision: string };
      decided.push(body);
      answered.push(request);
      await route.fulfill({ status: 202, contentType: "application/json", body: JSON.stringify({ request, decision: body.decision }) });
      present.delete(request); // answered: the next summary leaves it out
      if (last && send) send(shape(last)); // the summary again, without it
    });
  /** The Lead asks again (the same requests shown anew). */
  const again = () => {
    for (const i of items) present.add(i.request);
    if (last && send) send(shape(last));
  };
  return { decided, answered, again };
}

/** What must not move when an item is answered in place (FR-041): the address, the draft, the scroll. */
async function place(page: Page) {
  const log = page.getByRole("log").first();
  return {
    url: page.url(),
    draft: await page.locator("textarea.message-box").inputValue(),
    scroll: await log.evaluate((el) => el.scrollTop),
  };
}

test("SC-011: a request approved from Needs you leaves the same page and draft; Back closes the overlay (Arabic)", async ({ page }) => {
  await prefer(page, "ar");
  const rq = await leadRequest(page, "rq-over", "HA-1");
  await signIn(page, "/harbour/HA-3"); // another conversation, its box open
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  await page.locator("textarea.message-box").fill("Draft kept");
  const before = await place(page);
  const title = say("ar", "queue.title.agent_request", { agent: "docs" });
  const open = async () => {
    await page.keyboard.press("ControlOrMeta+k");
    await page.getByRole("option", { name: say("ar", "palette.open_request", { agent: "docs", ref: "HA-1", project: "harbour" }) }).click();
  };
  const overlay = page.getByRole("dialog", { name: title });
  await open();
  await expect(overlay).toBeVisible();
  await expect(page).toHaveURL(/\/harbour\/HA-3\?item=rq-over$/);
  await expect(overlay.locator(".ticket-ref bdi")).toHaveText("HA-1");
  await expect(overlay.locator(".queue-position")).toBeVisible(); // its place among what waits
  await noOverflow(page);
  await axeClean(page);
  // Back closes it: the conversation under it unchanged.
  await page.goBack();
  await expect(overlay).toHaveCount(0);
  expect(await place(page)).toEqual(before);
  // Approved here: it moves on to the next item, or closes; the page under it is the same.
  await open();
  await overlay.getByRole("button", { name: say("ar", "request.approve"), exact: true }).click();
  await expect.poll(() => rq.decided).toEqual([{ decision: "approve", choice: "start" }]);
  await expect(overlay).toHaveCount(0);
  const next = page.getByRole("dialog");
  // The next item opens a moment after this one closes: wait until it has, or the address says none.
  await expect.poll(async () => (await next.count()) > 0 || !page.url().includes("?item=")).toBe(true);
  if (await next.count()) {
    await expect(next.locator(".needs-overlay-head .queue-position")).toBeVisible(); // the next one, "1 of N" (FR-044)
    await page.keyboard.press("Escape");
    await expect(next).toHaveCount(0);
  }
  await expect(page).toHaveURL(/\/harbour\/HA-3$/);
  expect(await place(page)).toEqual(before);
});

test("FR-040: in its own conversation, the Lead's request shows above the message box unasked, and is answered there; approved from Needs you or inline, the owner stays put (SC-011)", async ({ page }) => {
  const rq = await leadRequest(page, "rq-inline", "HA-3", true);
  const approve = say("en", "request.approve");
  // Where the owner is: its address, the left pane's tab, what the conversation shows, the draft.
  const where = async () => ({
    url: page.url(),
    title: await page.locator("#thread-title").innerText(),
    draft: await page.locator("textarea.message-box").inputValue(),
  });
  // Reached from the Agents tab's list, as people do: a step back too many lands there.
  await signIn(page, "/harbour/agents");
  // The Lead's live session, opened as the agent (not by the conversation's address): its thread
  // is HA-3's, so the request for HA-3 shows above its box all the same.
  await page.goto("/harbour/agents/lead");
  const inline = page.locator("section.needs-inline");
  const card = inline.getByRole("group", { name: say("en", "queue.title.agent_request", { agent: "docs" }) });
  await expect(card).toBeVisible(); // nothing clicked
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.locator("textarea.message-box").fill("Draft kept");
  let before = await where();
  await card.getByRole("button", { name: approve, exact: true }).click();
  await expect.poll(() => rq.decided).toEqual([{ decision: "approve", choice: "start" }]);
  await expect(card).toHaveCount(0);
  await expect(page).toHaveURL(/\/harbour\/agents\/lead$/); // answered in place
  expect(await where()).toEqual(before);
  // The conversation's own page: the same request opened over it from Needs you (the left pane's
  // row; a phone's header count), approved there; the overlay closes and the page stays.
  rq.again();
  await page.goto("/harbour/HA-3");
  await page.locator("textarea.message-box").fill("Draft kept");
  before = await where();
  await openSidebar(page);
  await railNeeds(page).locator("li.side-row", { hasText: REQUEST_ROW }).locator("a.side-link").click();
  const overlay = page.getByRole("dialog", { name: say("en", "queue.title.agent_request", { agent: "docs" }) });
  await overlay.getByRole("button", { name: approve, exact: true }).click();
  await expect.poll(() => rq.decided.length).toBe(2);
  await expect(overlay).toHaveCount(0);
  await expect(page).toHaveURL(/\/harbour\/HA-3$/);
  expect(await where()).toEqual(before);
  await page.goBack(); // the step before is the Lead's session, never skipped to
  await expect(page).toHaveURL(/\/harbour\/agents\/lead$/);
});

test("FR-040: four requests from one Lead turn show the first above the box and a button for the rest, each answered alone; the overlay counts them down (SC-011)", async ({ page }) => {
  // The Lead ran `rub ticket request-agent <member>` for four members in one turn: four pending
  // requests in HA-3 (one per agent: asking for the same agent twice is one request, repo unit test).
  const agents = ["docs", "site", "infra", "billing"];
  const rq = await leadRequest(page, "rq-four", "HA-3", true, agents);
  const titled = (agent: string) => say("en", "queue.title.agent_request", { agent });
  const approve = say("en", "request.approve");
  const position = (n: number, total: number) => say("en", "queue.position", { n: String(n), total: String(total) });
  const box = page.locator("textarea.message-box");
  const cards = page.locator("section.needs-inline .needs-inline-card");
  const more = page.locator("section.needs-inline .needs-inline-more");
  const where = async () => ({
    url: page.url(),
    title: await page.locator("#thread-title").innerText(),
    draft: await box.inputValue(),
  });
  // The box stays on screen above the stack, above a phone's bottom tabs, nothing sideways.
  const boxInView = async () => {
    const b = await box.boundingBox();
    const floor = page.viewportSize()?.height ?? 0;
    expect(b).not.toBeNull();
    expect((b?.y ?? 0) + (b?.height ?? 0)).toBeLessThanOrEqual(floor);
    await noOverflow(page);
  };
  await signIn(page, "/harbour/agents");
  for (const path of ["/harbour/agents/lead", "/harbour/HA-3"]) {
    await page.goto(path);
    await expect(cards).toHaveCount(1);
    await expect(more).toHaveText(say("en", "in_place.inline_more_other", { count: "3" }));
    const card = cards.first();
    await expect(card).toContainText(titled("docs"));
    await expect(card.getByRole("button", { name: approve, exact: true })).toHaveCount(1);
    await expect(card.getByRole("button", { name: say("en", "request.decline"), exact: true })).toHaveCount(1);
    await boxInView();
  }
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await axeClean(page);
  if (isPhone(page)) await expect(page.locator(".sidebar-badge")).toHaveText("4");
  else await expect(railNeeds(page).locator("li.side-row", { hasText: REQUEST_ROW })).toHaveCount(4);
  // Approving the first leaves the other three as they were, and the page as it was.
  await box.fill("Draft kept");
  const before = await where();
  await cards.first().getByRole("button", { name: approve, exact: true }).click();
  await expect.poll(() => rq.answered).toEqual(["rq-four-docs"]);
  await expect(cards.first()).toContainText(titled("site"));
  await expect(more).toHaveText(say("en", "in_place.inline_more_other", { count: "2" }));
  expect(await where()).toEqual(before);
  await boxInView();
  // From Needs you: "1 of 4"; Back closes it; each answer counts down; the last closes it.
  rq.again();
  await expect(more).toHaveText(say("en", "in_place.inline_more_other", { count: "3" }));
  await more.click();
  await expect(page.getByRole("dialog").locator(".needs-overlay-head .queue-position")).toHaveText(position(2, 4));
  await page.goBack();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  const open = async () => {
    await openSidebar(page);
    await railNeeds(page).locator("li.side-row", { hasText: REQUEST_ROW }).first().locator("a.side-link").click();
  };
  const overlay = page.getByRole("dialog");
  const pos = overlay.locator(".needs-overlay-head .queue-position");
  await open();
  await expect(pos).toHaveText(position(1, 4));
  await noOverflow(page);
  await page.goBack();
  await expect(overlay).toHaveCount(0);
  expect(await where()).toEqual(before);
  await open();
  await expect(pos).toHaveText(position(1, 4));
  await overlay.getByRole("button", { name: say("en", "request.decline"), exact: true }).click();
  await expect(pos).toHaveText(position(1, 3));
  for (const left of [2, 1]) {
    await overlay.getByRole("button", { name: approve, exact: true }).click();
    await expect(pos).toHaveText(position(1, left));
  }
  await overlay.getByRole("button", { name: approve, exact: true }).click();
  await expect(overlay).toHaveCount(0);
  expect(rq.decided.slice(1).map((d) => (d as { decision: string }).decision)).toEqual(["decline", "approve", "approve", "approve"]);
  await expect(cards).toHaveCount(0);
  expect(await where()).toEqual(before);
});

test("a conversation's ⋯: rename it everywhere, close it as Done and reopen it, and who may bring agents in (T028, T034, FR-014a, 013)", async ({ page }) => {
  await signIn(page, "/harbour/HA-1");
  const more = async () => {
    if (isPhone(page)) {
      await head(page).getByRole("button", { name: "More actions" }).click();
      return page.locator("dialog.thread-sheet .thread-sheet-menu");
    }
    await head(page).getByRole("button", { name: "More actions" }).click();
    return head(page).locator(".menu-panel");
  };
  // Rename: the header follows at once (the live conversation message).
  await (await more()).getByRole("button", { name: say("en", "ticket_menu.rename") }).click();
  const rename = page.getByRole("dialog", { name: say("en", "ticket_menu.rename_title", { ref: "HA-1" }) });
  await rename.getByLabel(say("en", "organise.title_label")).fill("Release plan, version 2");
  await rename.getByRole("button", { name: say("en", "organise.save") }).click();
  await expect(head(page).locator(".ticket-ref")).toHaveAttribute("title", "Release plan, version 2");
  await (await more()).getByRole("button", { name: say("en", "ticket_menu.rename") }).click();
  await rename.getByLabel(say("en", "organise.title_label")).fill("Release plan for version 2"); // as the history specs know it
  await rename.getByRole("button", { name: say("en", "organise.save") }).click();
  await expect(head(page).locator(".ticket-ref")).toHaveAttribute("title", "Release plan for version 2");
  const facts = await statusFacts(page);
  await expect(facts.locator(".ticket-title")).toHaveText("Release plan for version 2");
  await expect(facts.locator(".ticket-title-source")).toHaveText(say("en", "roster.title_source.user"));
  await page.keyboard.press("Escape");
  // Close: nothing runs in it, and it says so; then it reads as closed.
  await (await more()).getByRole("button", { name: say("en", "ticket_menu.close") }).click();
  const close = page.getByRole("dialog", { name: say("en", "ticket_menu.close_title", { ref: "HA-1" }) });
  await expect(close).toContainText(say("en", "ticket_menu.close_none"));
  // 013 FR-001: how it ended is asked; Close is off until it is chosen. The head then says both.
  const confirm = close.getByRole("button", { name: say("en", "ticket_menu.close_confirm") });
  await expect(confirm).toBeDisabled();
  await close.getByRole("radio", { name: new RegExp(`^${say("en", "outcome.choice.done")}`) }).check();
  await axeClean(page);
  await noOverflow(page);
  await confirm.click();
  await expect(head(page).locator(".ticket-state")).toHaveText(
    say("en", "outcome.state_line", { state: say("en", "roster.ticket_state.closed"), outcome: say("en", "outcome.value.done") }),
  );
  // Reopen alone starts nothing.
  await (await more()).getByRole("button", { name: say("en", "ticket_menu.reopen_open") }).click();
  const reopen = page.getByRole("dialog", { name: say("en", "ticket_menu.reopen_title", { ref: "HA-1" }) });
  await expect(reopen.getByRole("button", { name: say("en", "ticket_menu.reopen_resume") })).toBeVisible();
  await reopen.getByRole("button", { name: say("en", "ticket_menu.reopen"), exact: true }).click();
  await expect(head(page).locator(".ticket-state")).toHaveCount(0);
  // The Lead's switch: never in Claude Code's mode words; the choice shows what it now is.
  await (await more()).getByRole("button", { name: say("en", "lead_add.open") }).click();
  const lead = page.getByRole("dialog", { name: say("en", "lead_add.title") });
  expect(await lead.innerText()).not.toMatch(/\b(auto|accept edits|plan mode|bypass)\b/i);
  await expect(lead.locator(".mode-flag, .permission-mode, .mode-badge")).toHaveCount(0); // no mode badge, of either kind
  await lead.getByRole("radio", { name: say("en", "settings_project.lead_may_add") }).check();
  await axeClean(page);
  await lead.getByRole("button", { name: say("en", "organise.save") }).click();
  await expect((await more()).locator(".menu-note", { hasText: say("en", "lead_add.state_on") })).toBeVisible();
  await page.keyboard.press("Escape");
  // ⌘K: a reference opens its conversation, first of all.
  await page.goto("/#/p/harbour/t/room");
  await expect(head(page)).toBeVisible(); // the board is up before its keys are pressed
  await page.keyboard.press("Control+k");
  await page.getByRole("combobox", { name: say("en", "palette.label") }).fill("ha-2");
  await expect(page.getByRole("option").first()).toContainText(say("en", "palette.open_ref", { ref: "ha-2" }));
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/harbour\/HA-2$/);
});

test("project settings: who may bring agents in and conversations per folder (FR-014, FR-020a)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/settings");
  const section = page.locator("section.settings-section", { has: page.getByRole("heading", { name: say("en", "settings_project.conversations") }) });
  await expect(section.getByLabel(say("en", "settings_project.lead_may_add"))).toBeVisible();
  await expect(section.getByLabel(say("en", "settings_project.folder_limit"))).toBeVisible();
  expect(await section.innerText()).not.toMatch(/\b(auto|accept edits|plan mode|bypass)\b/i);
  await noOverflow(page);
  await axeClean(page);
});

test("in a conversation a stopped agent's state says where it comes from and how old it is (Constitution V)", async ({ page }) => {
  await signIn(page, "/harbour/HA-1");
  // HA-1's Lead thread was stopped by `rub` six days ago: said as on the Lead's own thread.
  const facts = await threadFacts(page);
  await expect(facts).toContainText(say("en", "display.stopped_by.cli"));
  await expect(facts).toContainText(/rub command.*days? ago/);
  await closeSheet(page);
  await page.keyboard.press("Escape");
  await openSidebar(page);
  await expect(rosterRow(page, "Lead").locator(".state-age")).toHaveText(/^\S+$/);
  // An agent with no thread here says when it joined, from the conversation's agents.
  await expect(rosterRow(page, "infra").locator(".state-age")).toHaveText(/^\S+$/);
});

// --- 011 T041/T042: clean addresses, and the left pane drawn from them (FR-005a, FR-011b) ---------

test("a deep link opens the same conversation and thread, and so does a refresh (FR-005a)", async ({ page }) => {
  await signIn(page, "/harbour/HA-3-site");
  for (const pass of ["first", "refresh"]) {
    if (pass === "refresh") await page.reload();
    await expect(page).toHaveURL(/\/harbour\/HA-3-site$/);
    await expect(page.getByRole("heading", { level: 1, name: "site" })).toBeVisible();
    await openSidebar(page);
    await expect(rosterNames(page)).toHaveText(["Lead", "site"]);
    await expect(rosterRow(page, "site").locator("a.side-link")).toHaveAttribute("aria-current", "page");
    if (isPhone(page)) await page.keyboard.press("Escape");
  }
  await noOverflow(page);
  await axeClean(page);
});

test("an old #/ address is replaced once by its clean form (FR-005a)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/c/HA-3/site");
  await expect(page).toHaveURL(/\/harbour\/HA-3-site$/);
  expect(new URL(page.url()).hash).toBe("");
  await page.goto("/#/p/harbour/t/room");
  await expect(page).toHaveURL(/\/harbour\/agents\/lead$/);
  await page.goto("/#/search?q=prices");
  await expect(page).toHaveURL(/\/-\/search\?q=prices$/);
});

test("the history control: conversations with their agents and what needs you; an agent's threads in its facts (FR-011b)", async ({ page }) => {
  await signIn(page, "/harbour/HA-3?pane=conversations"); // an old address lands on the list
  const list = page.locator("main section.pane-list");
  const ha3 = list.locator("a.conv-pick", { has: page.locator(".ticket-ref", { hasText: "HA-3" }) });
  await expect(ha3).toContainText("Where are we with the pricing page?");
  await expect(ha3.locator(".pane-chip")).toHaveCount(2); // the Lead and site
  await expect(ha3.locator(".pane-needs")).toBeVisible(); // site waits on you there, said in words
  await expect(list.locator("a.conv-pick .ticket-ref")).toContainText(["HA-3", "HA-2"]);
  await noOverflow(page);
  await axeClean(page);
  // Choosing one opens it, its agents grouped in the sidebar.
  await ha3.click();
  await expect(page).toHaveURL(/\/harbour\/HA-3(\?pane=open)?$/);
  await openSidebar(page);
  await expect(rosterNames(page)).toHaveText(["Lead", "site"]);
  // The open conversations stay in the sidebar, the current one marked; its control leads to them all.
  const inSidebar = rail(page).locator(".side-conversation");
  await expect(inSidebar.locator(".ticket-ref")).toContainText(["HA-3", "HA-2"]);
  await expect(inSidebar.filter({ hasText: "HA-3" }).locator("a")).toHaveAttribute("aria-current", "page");
  await inSidebar.filter({ hasText: "HA-2" }).locator("a").click();
  await expect(page).toHaveURL(/\/harbour\/HA-2$/);
  if (isPhone(page)) await expect(rail(page)).toHaveCount(0); // choosing closes the drawer
  await openSidebar(page);
  await rail(page).getByRole("button", { name: say("en", "new.open") }).click();
  await expect(page.getByRole("dialog", { name: say("en", "new.open") })).toBeVisible();
  await page.keyboard.press("Escape");
  await openSidebar(page);
  await rail(page).locator(".side-history").click();
  await expect(page).toHaveURL(/\/harbour\/history$/);
  if (isPhone(page)) await expect(rail(page)).toHaveCount(0); // going somewhere closed it
  await openSidebar(page);
  await expect(rail(page).locator(".side-history")).toHaveAttribute("aria-current", "page");
  if (isPhone(page)) await page.keyboard.press("Escape");
  // An agent's threads: its session's facts.
  await page.goto("/harbour/agents/site");
  const facts = await statusFacts(page);
  await expect(facts.locator("section.pane-list .ticket-ref", { hasText: "HA-3-site" })).toBeVisible();
  await noOverflow(page);
  await axeClean(page);
});

test("Needs you is first in the sidebar and folds to one line, kept on this device (FR-018a)", async ({ page }) => {
  await signIn(page, "/harbour/HA-3?pane=conversations");
  await openSidebar(page);
  const toggle = page.locator("nav.sidebar .needs-toggle");
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await expect(page.locator("#needs-rows")).toBeVisible();
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await expect(page.locator("#needs-rows")).toHaveCount(0);
  await expect(toggle).toContainText(/Needs you\s*\d+/); // the one line: its count
  await page.reload();
  await openSidebar(page);
  await expect(page.locator("nav.sidebar .needs-toggle")).toHaveAttribute("aria-expanded", "false");
  await page.locator("nav.sidebar .needs-toggle").click(); // opened again for the specs after this one
  await expect(page.locator("#needs-rows")).toBeVisible();
  await axeClean(page);
});

test("Arabic: the conversations list reads right to left; references stay left to right", async ({ page }) => {
  await prefer(page, "ar");
  await signIn(page, "/harbour/HA-3?pane=conversations");
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  await expect(page.locator("main a.conv-pick .ticket-ref bdi[dir='ltr']").first()).toBeVisible();
  await noOverflow(page);
  await axeClean(page);
  await prefer(page, "en"); // the specs after this file start in English
});

test("your own messages sit at the inline end, replies at the start, in either direction", async ({ page }) => {
  for (const locale of ["en", "ar"]) {
    await prefer(page, locale);
    await signIn(page, "/harbour/agents/studio");
    const mine = page.locator(".message-mine").first();
    const reply = page.locator(".message-agent").first();
    await expect(mine).toBeVisible();
    await expect(reply).toBeVisible();
    const [m, r] = await Promise.all([mine.locator(".message-body").boundingBox(), reply.locator(".message-body").boundingBox()]);
    const end = (b: typeof m) => (b?.x ?? 0) + (b?.width ?? 0);
    // Left to right: yours starts further right, at the end; right to left: the mirror.
    if (locale === "en") expect(m?.x ?? 0).toBeGreaterThan((r?.x ?? 0) + 1);
    else expect(end(m)).toBeLessThan(end(r) - 1);
    await expect(mine.locator(".message-meta")).toHaveCSS("justify-content", "flex-end"); // its author line goes with it
  }
  await prefer(page, "en");
});
