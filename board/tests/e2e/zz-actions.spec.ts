// Actions that change the shared demo state for good (an answered permission request, a resend).
// Named to run last, and only once (desktop, the last project in playwright.config.ts: the
// projects run one after another, in that order), so every other test sees the seeded state.
import { expect, test, type Page } from "@playwright/test";

import { axeClean, HAS_TMUX, hook, iso, paneText, PASSWORD, prefer, rewriteCards, say, sayCount, settled, signIn } from "./demo";

const tile = (page: Page, name: string) => page.locator("li.tile", { has: page.locator(`h3[id="tile-${name}"]`) });
type Card = { id: string; name: string; permission: { request: string; digest: string } | null };
const cardsOf = async (page: Page, project: string): Promise<Card[]> =>
  ((await (await page.request.get(`/api/v1/cards?project=${project}`)).json()) as { cards: Card[] }).cards;

test.beforeEach(async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "changes shared state: runs once, last");
  // In English, whatever language an earlier spec left the owner in.
  await prefer(page, "en");
});

// 007 K2 (T313): two notes pinned on studio's promo.png, then Send: one message in the thread lists
// both, with their positions; nothing reaches the session before the press. Runs first here,
// before anything restarts studio.
/** A session's facts, from its head's menu (016). */
async function openFacts(page: Page): Promise<void> {
  await page.locator(".thread-head").getByRole("button", { name: say("en", "thread.more") }).click();
  await page.getByRole("button", { name: say("en", "statusbar.label") }).click();
}

test("007 K2: two notes on the image go to studio as one message, only when Send is pressed", async ({ page }) => {
  const writes: string[] = [];
  page.on("request", (r) => {
    if (r.method() !== "GET" && /\/(compose|notes\/send)$/.test(new URL(r.url()).pathname)) writes.push(r.url());
  });
  await signIn(page, "/#/p/harbour/t/studio");
  await settled(page, "studio"); // signed in: the cards answer
  const log = page.getByRole("log", { name: `Conversation with ${iso("studio")}` });
  await expect(log).toBeVisible();
  const before = await log.locator(".message-mine").count();
  await page.locator(".thread-head").getByRole("button", { name: say("en", "thread.more") }).click();
  await page.locator(".thread-head .menu-panel").getByRole("button", { name: "Files", exact: true }).click();
  const pane = page.getByRole("region", { name: `Files · ${iso("studio")}` });
  await pane.getByRole("list", { name: "out/promo.png" }).locator("button.files-row").first().click();
  const notes = page.locator(".file-notes");
  await expect(notes.locator("img.pin-media")).toBeVisible();
  const stamp = String(Date.now());
  const texts = [`Logo bigger ${stamp}`, `Darker sky ${stamp}`];
  for (const [i, text] of texts.entries()) {
    await notes.getByRole("button", { name: "Add a note", exact: true }).click();
    const layer = notes.locator(".pin-layer");
    const box = await layer.boundingBox();
    if (!box) throw new Error("the pin layer is not laid out");
    // A quarter and three quarters across: physical positions, whatever the page direction.
    await layer.click({ position: { x: box.width * (i === 0 ? 0.25 : 0.75), y: box.height * 0.5 } });
    await notes.getByLabel("Note", { exact: true }).fill(text);
    await notes.getByRole("button", { name: "Save note" }).click();
    await expect(notes.getByRole("listitem").filter({ hasText: text })).toHaveCount(1);
  }
  // Nothing sent yet: not to the service, not into the session, not in the thread.
  expect(writes).toEqual([]);
  expect(paneText("studio")).not.toContain(stamp);
  await expect(log.locator(".message-mine")).toHaveCount(before);
  await notes.getByRole("button", { name: sayCount("en", "workbench.notes.send", 2, { name: "studio" }) }).click();
  await expect(notes.getByRole("status").filter({ hasText: sayCount("en", "workbench.notes.sent", 2, { name: "studio" }) })).toBeVisible();
  expect(writes).toHaveLength(1);
  // One message, both notes, each with where it is.
  const sent = log.locator(".message-mine", { hasText: stamp });
  await expect(sent).toHaveCount(1);
  await expect(sent).toContainText("out/promo.png");
  await expect(sent).toContainText(texts[0]);
  await expect(sent).toContainText(texts[1]);
  await expect(sent).toContainText(/1\. \d+% from the left, \d+% from the top/);
  await expect(sent).toContainText(/2\. \d+% from the left, \d+% from the top/);
  await expect.poll(() => paneText("studio"), { timeout: 10_000 }).toContain(stamp);
  await settled(page, "studio");
});

// 008 (T117): turning Show cost off in Project settings hides every money figure for harbour: the
// status bar has no cost fact and the usage page leads with lines. Turned back on after.
test("Show cost off in Project settings hides the cost estimate everywhere (008 T117)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/settings");
  const toggle = page.getByRole("checkbox", { name: "Show Claude Code's cost estimate for this project's sessions" });
  const section = page.locator("section.settings-section", { has: toggle });
  const setTo = async (on: boolean) => {
    // A controlled switch: it shows what the service saved, so it changes only once the save lands.
    await toggle.click();
    await expect(section.getByRole("status")).toHaveText(say("en", "settings_project.saved"));
    await expect(toggle).toBeChecked({ checked: on });
  };
  await expect(toggle).toBeChecked();
  await setTo(false);
  try {
    await page.goto("/#/p/harbour/t/studio");
    await page.reload(); // a fresh live feed, so the cards carry the new setting
    await openFacts(page);
    const bar = page.locator("dialog.statusbar-sheet");
    await expect(bar.getByRole("meter", { name: "Context" })).toBeVisible();
    await expect(bar.locator("dt", { hasText: /^Claude Code's estimate$/ })).toHaveCount(0);
    await expect(bar).not.toContainText("$");
    await page.goto("/#/usage?range=30d&project=harbour");
    const cards = page.locator(".usage-card");
    await expect(cards.nth(0).locator(".usage-card-label")).toHaveText("Lines changed");
    await expect(cards.nth(1).locator(".usage-card-label")).toHaveText("Lines changed, last 7 days");
    await expect(page.locator("section.thread.usage")).not.toContainText("$");
    await expect(page.locator("table.usage-conv-table th", { hasText: "Cost" })).toHaveCount(0);
  } finally {
    await page.goto("/#/p/harbour/settings");
    await setTo(true);
  }
});

// 005 T041: from each surface, one click reaches the real session.
test("Terminal from a tile, a queue item and the context pane opens that session (T041)", async ({ page }) => {
  test.skip(!HAS_TMUX, "tmux is not installed here");
  await signIn(page, "/#/p/harbour");
  const ids = Object.fromEntries((await cardsOf(page, "harbour")).map((c) => [c.name, c.id]));
  await tile(page, "studio").getByRole("button", { name: `Terminal of ${iso("studio")}` }).click();
  await expect(page).toHaveURL(new RegExp(`/harbour/agents/studio/terminal\\?card=${ids.studio}$`));
  await expect(page.locator(".terminal-frame")).toBeVisible();
  await page.getByRole("button", { name: say("en", "session.conversation"), exact: true }).click();
  await page.goto("/#/");
  const infra = page.locator(".queue li.queue-item", { has: page.locator('a.queue-link[data-project="harbour"][data-thread="infra"]') });
  await infra.getByRole("button", { name: `Terminal of ${iso("infra")}` }).click();
  await expect(page).toHaveURL(new RegExp(`/harbour/agents/infra/terminal\\?card=${ids.infra}$`));
  await expect(page.locator(".terminal-frame")).toBeVisible();
  await page.getByRole("button", { name: say("en", "session.conversation"), exact: true }).click();
  // The head's switch opens that session's own, in the main area, never by itself (research R7).
  await page.goto("/#/p/harbour/t/studio");
  await expect(page.locator(".terminal-surface")).toHaveCount(0);
  await page.locator("#open-terminal").click();
  await expect(page.locator(".thread-terminal .terminal-surface")).toHaveAttribute("data-terminal", `card:${ids.studio}`);
});

test("each part of the session control says why it cannot open: terminal off, no Remote Control (T041)", async ({ page }) => {
  // studio as a session would be with the web terminal off and no Remote Control link.
  await rewriteCards(page, (c) => {
    if (c.name === "studio") Object.assign(c, { terminal_state: "off", terminal_available: false, remote_control: null });
  });
  await signIn(page, "/#/p/harbour");
  for (const [path, control] of [["/#/p/harbour", () => tile(page, "studio").locator(".session-control")]] as const) {
    await page.goto(path);
    const terminal = control().getByRole("button", { name: /Terminal/ });
    await expect(terminal).toHaveAttribute("aria-disabled", "true");
    await expect(terminal).toHaveAccessibleDescription(say("en", "terminal.off"));
    await terminal.click({ force: true }); // pressed anyway: aria-disabled keeps it focusable
    await expect(page).not.toHaveURL(/\/terminal/); // said, not opened
    const app = control().getByRole("button", { name: /Claude app/ });
    await expect(app).toHaveAttribute("aria-disabled", "true");
    await expect(app).toHaveAccessibleDescription(say("en", "session.no_app"));
    await expect(control().getByRole("link")).toHaveCount(0);
  }
});

// 006 (T032): saved prompts, Compact and Restart, an attached image, the session lock. studio has
// the saved prompts and a resumable conversation; infra's conversation is locked (board_demo.py).
const COMPACT = "/compact";
// A 1×1 PNG, made up for the test: an image the service accepts, never a real screenshot (X).
const PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==", "base64");

test("a saved prompt's chip fills the message box and sends nothing (006 US1)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/studio");
  const before = paneText("studio");
  // The box's ⚡ opens them as a sheet (010 FR-008); a press puts the text in and closes it.
  const pick = async (label: string) => {
    await page.locator("form.composer").getByRole("button", { name: say("en", "prompts.title") }).click();
    await page.locator("dialog.saved-prompts-sheet .saved-prompts-use", { has: page.locator(".saved-prompts-label", { hasText: label }) }).click();
  };
  await pick("Run the tests");
  const box = page.getByLabel(`Message to ${iso("studio")}`);
  await expect(box).toHaveValue("Run the tests and tell me what fails.");
  await pick("Open a PR"); // studio's own
  await expect(box).toHaveValue(/Open a pull request for this work\./);
  expect(paneText("studio")).toBe(before); // nothing reached the session
  await box.fill(""); // the draft would outlive the test
});

test("Restart asks first, and warns that a working session's turn is cut off (006 US4)", async ({ page }) => {
  // studio (resumable) as it would be mid-turn.
  await rewriteCards(page, (c) => {
    if (c.name === "studio") Object.assign(c, { lane: "working", compact_block_reason: "working" });
  });
  await signIn(page, "/#/p/harbour/t/studio");
  await openFacts(page); // its facts: Compact and Restart
  const bar = page.locator("dialog.statusbar-sheet");
  const compact = bar.getByRole("button", { name: "Compact", exact: true });
  await expect(compact).toHaveAttribute("aria-disabled", "true");
  await expect(compact).toHaveAccessibleDescription(say("en", "statusbar.compact_blocked.working"));
  await bar.getByRole("button", { name: "Restart", exact: true }).click();
  const ask = page.getByRole("dialog", { name: "Restart" });
  await expect(ask).toContainText(say("en", "statusbar.restart_confirm", { name: "studio" }));
  await expect(ask).toContainText(say("en", "statusbar.restart_cut"));
  await axeClean(page);
  await ask.getByRole("button", { name: "Cancel" }).click(); // nothing restarted
  await expect(ask).toHaveCount(0);
  await expect(bar.getByRole("button", { name: "Restart", exact: true })).toBeFocused();
});

test("Compact asks first, then says it was sent (006 US4)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/studio"); // its turn ended: Compact may be pressed
  await openFacts(page);
  const bar = page.locator("dialog.statusbar-sheet");
  await bar.getByRole("button", { name: "Compact", exact: true }).click();
  const confirm = page.getByRole("dialog", { name: "Compact" });
  await expect(confirm).toContainText(say("en", "statusbar.compact_confirm", { name: "studio", command: COMPACT }));
  await confirm.getByRole("button", { name: say("en", "statusbar.compact_go", { command: COMPACT }), exact: true }).click();
  await expect(bar.locator(".statusbar-result")).toHaveText(say("en", "statusbar.compact_sent", { name: "studio" }), { timeout: 15_000 });
  await expect.poll(() => paneText("studio")).toContain(COMPACT);
});

test("attach an image, then send: the record shows its thumbnail (006 US2)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/studio");
  const composer = page.locator("form.composer");
  // Attaching follows the card: after the Restart and Compact above, wait until it is offered.
  await expect(composer.getByRole("button", { name: say("en", "attach.button") })).toBeEnabled({ timeout: 20_000 });
  await composer.locator("input[type=file]").setInputFiles({ name: "e2e-shot.png", mimeType: "image/png", buffer: PNG });
  await expect(composer.getByRole("list", { name: say("en", "attach.list_label") })).toContainText("e2e-shot.png");
  const text = `Look at this ${Date.now()}`;
  await page.getByLabel(`Message to ${iso("studio")}`).fill(text);
  await composer.getByRole("button", { name: "Send", exact: true }).click({ timeout: 20_000 }); // once studio's turn ends
  const log = page.getByRole("log", { name: `Conversation with ${iso("studio")}` });
  const mine = log.locator(".message-mine", { hasText: text });
  await expect(mine.getByRole("list", { name: say("en", "attach.sent_label") }).locator("img")).toBeVisible({ timeout: 15_000 });
  await expect(mine.getByRole("link", { name: /e2e-shot\.png/ })).toBeVisible();
});

test("a locked conversation's message box is off, says who locked it, and Unlock opens it (006 US5)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/infra");
  const composer = page.locator("form.composer");
  const line = composer.locator(".lock-line");
  await expect(line).toContainText(/^Locked from the board by owner at ⁨.+⁩/) // the user an LTR island;
  await expect(page.getByLabel(`Message to ${iso("infra")}`)).toBeDisabled();
  await expect(composer.getByRole("button", { name: "Send", exact: true })).toBeDisabled();
  await expect(composer.getByRole("button", { name: say("en", "attach.button") })).toHaveAttribute("aria-disabled", "true");
  await composer.getByRole("button", { name: "Unlock", exact: true }).click();
  await expect(line).toHaveCount(0, { timeout: 10_000 });
  await page.locator(".thread-head").getByRole("button", { name: say("en", "thread.more") }).click();
  await expect(page.locator(".thread-head .menu-panel").getByRole("button", { name: "Lock", exact: true })).toHaveAttribute("aria-pressed", "false");
  await page.keyboard.press("Escape");
});

test("Allow once answers that one request in the real session, once (FR-101, FR-102)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/site");
  const card = page.getByRole("region", { name: /\u2068site\u2069 wants permission to use \u2068Bash\u2069/ });
  await card.getByRole("button", { name: "Allow once" }).click();
  await expect(page.locator(".thread-result, .action-result").first()).toContainText("Allowed once");
  await expect.poll(() => paneText("site")).toContain("Allowed once: the command would run now.");
  // The stand-in session carries on and reports back through its hooks.
  const log = page.getByRole("log", { name: `Conversation with ${iso("site")}` });
  await expect(log.locator(".message-agent").last()).toContainText("You allowed Bash once", { timeout: 10_000 });
  await expect(page.getByRole("region", { name: /wants permission/ })).toHaveCount(0);
});

test("a failed turn offers to send your last message again (FR-103)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/t/billing");
  const card = page.getByRole("region", { name: /Rate limit reached/ }); // said plainly
  await card.getByRole("button", { name: "Send it again" }).click();
  await expect(page.locator(".thread-result, .action-result").first()).toHaveText("Sent again.");
  const log = page.getByRole("log", { name: `Conversation with ${iso("billing")}` });
  await expect(log.locator(".message-agent").last()).toContainText("Re-run the invoice export", { timeout: 20_000 });
});

// 006 US3 (T032): after the resend above, billing hits the usage limit again (as Claude Code
// reports it, through rub-hook); Retry sends "continue" and says so.
test("Retry on a rate-limited session says what the press did (006 US3)", async ({ page }) => {
  hook("billing", { hook_event_name: "StopFailure", prompt_id: "e2e-retry", error: "rate_limit" });
  await signIn(page, "/#/p/harbour/t/billing");
  const card = page.getByRole("region", { name: /Rate limit reached/ });
  await card.getByRole("button", { name: "Retry", exact: true }).click({ timeout: 15_000 });
  await expect(page.locator(".thread-result, .retry-result").first()).toHaveText(say("en", "retry.result.delivered", { name: "billing" }));
  await expect.poll(() => paneText("billing")).toContain("continue");
});

// 002 US2 (T051): start, stop and a related conversation through the demo's stand-in `claude`
// (tests/fixtures/fake_claude.py, first on the demo's PATH: never the real one).
test("start after stopping the holder, stop it, and a related one for what cannot resume (US2)", async ({ page }) => {
  // Running or still starting: a launch is first "starting", then running once its session is seen.
  const running = async () => {
    const r = await page.request.get("/api/v1/projects/harbour/conversations?member=infra");
    type I = { id: string; running: boolean; starting: boolean };
    return ((await r.json()) as { items: I[] }).items.filter((i) => i.running || i.starting);
  };
  await signIn(page, "/#/p/harbour/history/infra"); // the History view offers it too
  const [first] = await running();
  expect(first).toBeTruthy();
  await page.getByRole("main").getByRole("button", { name: "New conversation", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: /New conversation with/ });
  await dialog.getByRole("button", { name: "Start", exact: true }).click();
  // 011 FR-020: infra already runs (its seeded conversation): switch it here, which stops that
  // one (its record kept) and starts this one.
  await page.getByRole("button", { name: say("en", "choice.switch") }).click({ timeout: 10_000 }); // its own dialog
  await expect(dialog).toHaveCount(0, { timeout: 15_000 }); // started: the board went there
  // Its record while starting, then its conversation (with the message box) once it is seen.
  await expect(page).toHaveURL(/\/harbour\/HA-\d+(-infra)?$/, { timeout: 15_000 });
  await expect.poll(async () => (await running()).map((c) => c.id), { timeout: 15_000 }).not.toContain(first?.id);
  const [started] = await running();
  expect(started).toBeTruthy();
  // Stop it from its record: asked first, then shown as stopped, with why it can't be resumed.
  await page.goto(`/#/c/${started?.id}`);
  await expect(page.locator(".conversation-sub")).toContainText("Running", { timeout: 15_000 }); // seen
  await page.getByRole("button", { name: "Stop the conversation", exact: true }).click();
  await page.getByRole("button", { name: "Stop the conversation", exact: true }).click(); // the confirmation's
  await expect(page.locator(".conversation-sub")).toContainText("Stopped", { timeout: 10_000 });
  // Started by the board, so Claude Code keeps it: probably resumable (Resume/Branch, not related).
  await expect(page.locator(".conversation-resumable")).toContainText("Can probably be resumed");
  expect(await running()).toHaveLength(0);
  // The seeded one it replaced has nothing to resume: a related conversation instead, linked to it.
  await page.goto(`/#/c/${first?.id}`);
  await expect(page.locator(".conversation-resumable")).toContainText("Can't be resumed");
  await page.getByRole("button", { name: "Start a related conversation" }).click();
  await expect.poll(async () => (await running()).length, { timeout: 15_000 }).toBe(1);
  const [related] = await running();
  await expect(page).toHaveURL(new RegExp(`/(harbour/HA-\\d+(-infra)?|-/record/${related?.id})$`));
  const r = await page.request.get(`/api/v1/conversations/${related?.id}`);
  const { conversation } = (await r.json()) as { conversation: { origin: string; origin_id: string } };
  expect(conversation).toMatchObject({ origin: "related", origin_id: first?.id });
});

// 002 US2 (T051): Resume and Branch end to end. app's running conversation holds its folder, so it
// is stopped first; "Rate limiting for the public API" has a transcript where Claude Code keeps it.
test("resume a stopped conversation into the live thread, then branch it (US2)", async ({ page }) => {
  type Item = { id: string; title: string; running: boolean; origin: string; origin_id: string | null };
  const list = async () => {
    const r = await page.request.get("/api/v1/projects/harbour/conversations?member=app");
    return ((await r.json()) as { items: Item[] }).items;
  };
  await signIn(page, "/#/p/harbour/history/app");
  const holder = (await list()).find((c) => c.running);
  const past = (await list()).find((c) => c.title === "Rate limiting for the public API");
  expect(holder && past).toBeTruthy();
  // Stop the holder from its record (asked first).
  await page.goto(`/#/c/${holder?.id}`);
  await page.getByRole("button", { name: "Stop the conversation", exact: true }).click();
  await page.getByRole("button", { name: "Stop the conversation", exact: true }).click();
  await expect(page.locator(".conversation-sub")).toContainText("Stopped", { timeout: 10_000 });
  // Resume: the same conversation comes back, and the board opens its live thread.
  await page.goto(`/#/c/${past?.id}`);
  await expect(page.locator(".conversation-resumable")).toContainText("Can probably be resumed");
  await page.getByRole("button", { name: "Resume", exact: true }).click();
  // Its record while starting, then its live thread once the session is seen.
  await expect(page).toHaveURL(/\/harbour\/agents\/app$/, { timeout: 15_000 });
  await expect.poll(async () => (await list()).find((c) => c.id === past?.id)?.running, { timeout: 15_000 }).toBe(true);
  await page.goto(`/#/c/${past?.id}`);
  await expect(page.locator(".conversation-sub")).toContainText("Running");
  await page.getByRole("link", { name: "Go to the live conversation" }).click();
  await expect(page).toHaveURL(/\/harbour\/agents\/app$/);
  // Stop it again, then branch it: a new conversation from this one, which stays as it was.
  await page.goto(`/#/c/${past?.id}`);
  await page.getByRole("button", { name: "Stop the conversation", exact: true }).click();
  await page.getByRole("button", { name: "Stop the conversation", exact: true }).click();
  await expect(page.locator(".conversation-sub")).toContainText("Stopped", { timeout: 10_000 });
  await page.getByRole("button", { name: "Branch into a new conversation", exact: true }).click();
  await expect.poll(async () => (await list()).find((c) => c.origin === "branch")?.origin_id, { timeout: 15_000 }).toBe(past?.id);
  const branched = (await list()).find((c) => c.origin === "branch");
  await expect(page).toHaveURL(new RegExp(`/(harbour/agents/app|-/record/${branched?.id})$`), { timeout: 15_000 });
  expect((await list()).find((c) => c.id === past?.id)?.running).toBe(false);
});

// 005 T027: answering takes a deliberate press, and a request answered elsewhere leaves at once.
test("a permission answered elsewhere while its item is open: the command leaves the page (T027, Principle VI)", async ({ page }) => {
  await signIn(page, "/");
  const backend = (await cardsOf(page, "atlas")).find((c) => c.name === "backend");
  expect(backend?.permission).toBeTruthy();
  await page.goto(`/#/q/atlas/${backend?.id}`);
  const command = page.locator(".queue-detail .action-command");
  await expect(command).toHaveText('echo "demo command" > demo.txt');
  // Answered somewhere else: here, straight through the API.
  const { csrf } = (await (await page.request.get("/api/v1/me")).json()) as { csrf: string };
  const r = await page.request.post(`/api/v1/cards/${backend?.id}/permission`, {
    data: { request: backend?.permission?.request, digest: backend?.permission?.digest, decision: "deny" },
    headers: { "x-rubban-csrf": csrf },
  });
  expect(r.ok(), await r.text()).toBe(true);
  await expect(command).toHaveCount(0, { timeout: 15_000 }); // one summary update (at most 10 s)
  await expect(page.locator(".queue-detail .perm-allow")).toHaveCount(0);
  // What the item shows now is what the summary says: gone, or the reply that followed the answer.
  await expect(page.getByText("This no longer needs you.").or(page.getByRole("heading", { level: 1, name: `${iso("backend")} replied to you` }))).toBeVisible();
});

test("focusing Allow once and pressing Enter answers: a deliberate press (T027, FR-023)", async ({ page }) => {
  await signIn(page, "/");
  const mobile = (await cardsOf(page, "atlas")).find((c) => c.name === "mobile");
  await page.goto(`/#/q/atlas/${mobile?.id}`);
  const allow = page.locator(".queue-detail .perm[data-form=full]").getByRole("button", { name: "Allow once" });
  await allow.focus();
  const answered = page.waitForResponse((res) => res.url().endsWith(`/cards/${mobile?.id}/permission`) && res.request().method() === "POST");
  await page.keyboard.press("Enter");
  const res = await answered;
  expect(res.ok(), await res.text()).toBe(true);
  expect((res.request().postDataJSON() as { decision: string }).decision).toBe("allow");
  await expect(page.locator(".queue-detail .action-command")).toHaveCount(0, { timeout: 15_000 });
});

// 002 US3 (T059): stop and start a whole project from Home, each after a confirmation. atlas is
// the demo's second project; nothing after this test relies on it.
test("stop and start a project from Home, each asked first (FR-023)", async ({ page }) => {
  const state = async () => {
    const r = await page.request.get("/api/v1/projects");
    return ((await r.json()) as { projects: { project: string; state: string }[] }).projects.find((p) => p.project === "atlas")?.state;
  };
  await signIn(page, "/");
  const atlas = page.locator("li.project-card", { has: page.locator("#project-atlas") });
  await atlas.getByRole("button", { name: "More actions" }).click();
  await atlas.getByRole("button", { name: "Stop project" }).click();
  await atlas.getByRole("button", { name: "Stop project" }).click(); // the confirmation's
  await expect.poll(state, { timeout: 15_000 }).toBe("stopped");
  await expect(atlas.locator(".status")).toContainText("Stopped"); // from the live summary
  await atlas.getByRole("button", { name: "Start project" }).click();
  await atlas.getByRole("button", { name: "Start project" }).click();
  await expect.poll(state, { timeout: 15_000 }).not.toBe("stopped");
  await expect(atlas.locator(".status")).not.toContainText("Stopped", { timeout: 15_000 });
});

// 002 US8 (T090; FR-071 to FR-073): studio's copies are allowed (board_demo.py "002 US8"). A copy
// is its own folder, so it starts beside studio's running conversation; stopping it says the copy
// is the user's, and Rubban leaves it where it is.
test("start in its own copy beside the running one, then stop it: the copy is yours (US8)", async ({ page }) => {
  type Item = { id: string; worktree: string | null; running: boolean; starting: boolean };
  const items = async () => {
    const r = await page.request.get("/api/v1/projects/harbour/conversations?member=studio");
    return ((await r.json()) as { items: Item[] }).items;
  };
  await signIn(page, "/#/p/harbour/history/studio");
  const main = (await items()).find((i) => i.running && i.worktree === null);
  expect(main).toBeTruthy(); // studio's own folder stays held by its running conversation
  await page.getByRole("main").getByRole("button", { name: "New conversation", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: /New conversation with/ });
  await dialog.getByRole("radio", { name: /In its own copy/ }).check();
  await dialog.getByLabel("Copy name").fill("e2e-copy");
  await dialog.getByRole("button", { name: "Start", exact: true }).click();
  // Not made yet: where Claude Code will create it is shown, and nothing starts until confirmed.
  const where = dialog.getByRole("group", { name: /Claude Code will create the copy here/ });
  await expect(where.locator("bdi")).toHaveAttribute("dir", "ltr");
  await expect(where.locator("bdi")).toHaveText(/\/studio\/\.claude\/worktrees\/e2e-copy$/);
  expect((await items()).some((i) => i.worktree === "e2e-copy")).toBe(false);
  await where.getByRole("button", { name: "Let Claude Code create it and start" }).click();
  await expect(dialog).toHaveCount(0, { timeout: 15_000 });
  // On to its live thread once seen: 011, in its conversation (HA-n), on its agent's row.
  await expect(page).toHaveURL(/\/harbour\/HA-\d+(-studio)?$/, { timeout: 15_000 });
  await expect.poll(async () => (await items()).find((i) => i.worktree === "e2e-copy" && (i.running || i.starting))?.id, { timeout: 15_000 }).toBeTruthy();
  const copy = (await items()).find((i) => i.worktree === "e2e-copy");
  expect((await items()).find((i) => i.id === main?.id)?.running).toBe(true); // untouched
  await page.goto(`/#/c/${copy?.id}`);
  await expect(page.locator(".conversation-sub .copy-tag")).toHaveText(`In its own copy: ${iso("e2e-copy")}`);
  await expect(page.locator(".conversation-sub")).toContainText("Running", { timeout: 15_000 });
  await page.getByRole("button", { name: "Stop the conversation", exact: true }).click();
  await expect(page.locator(".confirm .copy-yours")).toContainText("The copy is yours"); // said before stopping
  await page.getByRole("button", { name: "Stop the conversation", exact: true }).click();
  await expect(page.locator(".conversation-sub")).toContainText("Stopped", { timeout: 10_000 });
  await expect(page.locator(".copy-yours")).toContainText("Rubban never deletes, merges or cleans it");
});

// 011 FR-020, FR-023: app runs in HA-2; brought into HA-1 alongside it, both threads work in its
// folder, and each says so in the roster and above its message box, naming the other.
test("run an agent alongside its thread in another conversation: the shared folder is said (011)", async ({ page }) => {
  await signIn(page, "/harbour/HA-1?pane=open");
  const roster = page.locator(".sidebar-scroll .side-conversation-group.is-current, .sidebar-scroll section:has(#side-agents)");
  await roster.getByRole("button", { name: "Show all agents" }).click();
  await roster.locator("li.side-row", { hasText: "app" }).getByRole("button", { name: `Add ${iso("app")} to this conversation` }).click();
  const dialog = page.getByRole("dialog", { name: say("en", "choice.title", { name: "app" }) });
  await dialog.getByRole("button", { name: say("en", "choice.alongside") }).click();
  // Before it starts: the threads already there, and a confirmation (FR-023).
  const shared = page.getByRole("dialog", { name: say("en", "shared_start.title", { name: "app" }) });
  await expect(shared).toContainText(say("en", "shared_start.body"));
  await shared.getByRole("button", { name: say("en", "shared_start.confirm") }).click();
  await expect(dialog).toHaveCount(0, { timeout: 20_000 });
  const row = roster.locator("li.side-row.is-sub", { hasText: "app" });
  await expect(row).toBeVisible({ timeout: 15_000 });
  await expect(row.locator("a.side-link")).toHaveAttribute("href", /HA-1-app/, { timeout: 15_000 });
  await row.locator("a.side-link").click();
  const note = page.locator("form.composer .shared-full");
  await expect(note).toContainText(/HA-\d+/, { timeout: 15_000 }); // app's thread in its other conversation
  await expect(note.locator("bdi").first()).not.toHaveText("HA-1-app");
  await expect(note.locator(".shared-write").first()).not.toBeEmpty();
  await axeClean(page);
  // Dismissed for this thread on this device: gone, and still gone after a reload.
  await note.getByRole("button", { name: say("en", "shared.dismiss") }).click();
  await expect(page.locator("form.composer .shared-full")).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole("heading", { level: 1, name: "app" })).toBeVisible();
  await expect(page.locator("form.composer .shared-full")).toHaveCount(0);
});

// 002 US5 (T078; FR-041, FR-042, FR-044), from plan.spec.ts: last of all, since they replace
// billing's and the members' running conversations.
type Listed = { id: string; title: string; running: boolean };
async function conversationId(page: Page, query: string, pick: (i: Listed) => boolean): Promise<string> {
  const r = await page.request.get(`/api/v1/projects/harbour/conversations?${query}`);
  const { items } = (await r.json()) as { items: Listed[] };
  const found = items.find(pick);
  expect(found, query).toBeTruthy();
  return (found as Listed).id;
}

test("review the exact plan, then start implementation: the plan fills the box, unsent (FR-042, FR-044)", async ({ page }) => {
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

  // Start implementation for billing and studio. billing's plan conversation holds its folder:
  // listed, then stopped after one confirmation. studio's normal one is never stopped here, and
  // studio is busy in it, so studio is not started beside it (011 FR-020: only the user's own
  // switch / run-alongside choice does that): busy_elsewhere, reported on its own row.
  await start.click();
  const dialog = page.getByRole("dialog", { name: "Start implementation" });
  await dialog.getByRole("checkbox", { name: "billing" }).check();
  await dialog.getByRole("checkbox", { name: "studio" }).check();
  await dialog.getByRole("button", { name: "Continue" }).click();
  const billingRow = dialog.locator("li.plan-result", { hasText: "billing" });
  await expect(billingRow).toContainText("Its plan conversation is running in its folder");
  await expect(dialog.locator("li.plan-result", { hasText: "studio" })).toContainText("Only plan conversations are stopped here");
  await axeClean(page);
  const implemented = page.waitForResponse((r) => r.url().endsWith("/implement") && r.request().method() === "POST" && r.status() === 202);
  await dialog.getByRole("button", { name: "Stop them and start" }).click();
  const { draft, results } = (await (await implemented).json()) as { draft: string; results: { member: string; outcome: string }[] };
  expect(results).toHaveLength(2);
  expect(results).toEqual(
    expect.arrayContaining([
      expect.objectContaining({ member: "billing", outcome: "started" }),
      expect.objectContaining({ member: "studio", outcome: "start_failed", code: "busy_elsewhere" }),
    ]),
  );
  await expect(billingRow).toContainText("Started. Its message box holds the plan, not sent.");
  const studioRow = dialog.locator("li.plan-result", { hasText: "studio" });
  await expect(studioRow).toContainText("Not started: the new conversation couldn't be started.");

  // The box holds the plan as the service gave it; nothing reached the session.
  await billingRow.getByRole("link", { name: "Open its message box" }).click();
  await expect(page).toHaveURL(/\/harbour\/agents\/billing$/);
  const box = page.getByLabel(`Message to ${iso("billing")}`);
  await expect(box).toHaveValue(draft);
  expect(draft).toContain("checkout");
  expect(paneText("billing")).not.toContain("new_checkout");
  await expect(page.getByRole("log").getByText("new_checkout")).toHaveCount(0);
});

test("a lead plan with two members: each starts its own linked plan conversation (FR-041)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/history/room");
  // docs is stopped (005); studio must not be busy: stop what runs there now (as a user would,
  // asked first elsewhere; here through the service).
  const me = (await (await page.request.get("/api/v1/me")).json()) as { csrf: string };
  // Since 011 studio may run more than one thread (the implementation above started one beside
  // its own): every one of them is stopped.
  for (const member of ["studio"]) {
    const r0 = await page.request.get(`/api/v1/projects/harbour/conversations?member=${member}`);
    const ids = ((await r0.json()) as { items: Listed[] }).items.filter((i) => i.running).map((i) => i.id);
    expect(ids.length, member).toBeGreaterThan(0);
    for (const id of ids) {
      const r = await page.request.post(`/api/v1/conversations/${id}/stop`, { headers: { "x-rubban-csrf": me.csrf } });
      expect(r.status(), member).toBe(202);
    }
  }
  await page.getByRole("main").getByRole("button", { name: "New conversation", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "New conversation with the lead" });
  await expect(dialog.getByRole("checkbox")).toHaveCount(0); // Normal: no members to name
  await dialog.getByRole("radio", { name: /Plan first/ }).check();
  await dialog.getByRole("checkbox", { name: "docs" }).check();
  await dialog.getByRole("checkbox", { name: "studio" }).check();
  const started = page.waitForResponse(
    (r) => r.url().endsWith("/projects/harbour/conversations") && r.request().method() === "POST" && r.status() === 202,
  );
  await dialog.getByRole("button", { name: "Start", exact: true }).click();
  // 011: the Lead's new conversation starts beside its thread in HA-3 (its folder holds up to three).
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
    `/-/record/${docsPlan}`,
  );
  // Each member's conversation is a plan conversation linked back to the lead's.
  await results.locator("li", { hasText: "docs" }).getByRole("link", { name: "Open its conversation" }).click();
  await expect(page).toHaveURL(new RegExp(`/-/record/${docsPlan}$`));
  await expect(page.getByRole("region", { name: "Plan", exact: true })).toBeVisible();
  const back = page.getByRole("link", { name: "Part of the lead's plan conversation: open it" });
  await expect(back).toHaveAttribute("href", `/-/record/${body.conversation.id}`);
  const r = await page.request.get(`/api/v1/conversations/${docsPlan}`);
  const { conversation } = (await r.json()) as { conversation: { origin: string; origin_id: string; start_mode: string } };
  expect(conversation).toMatchObject({ origin: "plan_member", origin_id: body.conversation.id, start_mode: "plan" });
});

// 012 US8 (T041, FR-031 to FR-033): the danger zone goes ahead only with the owner's password and
// the word the page asks for; a wrong one deletes nothing. A reset would end the shared demo, so
// only its gate is tested here; Delete removed records now runs and says what it deleted.
test("012: the danger zone deletes nothing on a wrong word or password; delete removed records says how many", async ({ page }) => {
  await signIn(page, "/-/danger");
  const main = page.locator("main");
  await expect(main.getByRole("heading", { level: 1, name: say("en", "danger.title") })).toBeVisible();
  for (const action of ["purge", "reset"] as const) {
    const section = main.getByRole("region", { name: say("en", `danger.${action}.title`) });
    await expect(section).toContainText(say("en", `danger.${action}.deletes`));
    await expect(section).toContainText(say("en", `danger.${action}.keeps`));
    const go = section.getByRole("button", { name: say("en", `danger.${action}.go`), exact: true });
    // The word is not the page's: the button stays off, nothing is sent.
    await section.getByLabel(say("en", "danger.password")).fill(PASSWORD);
    await section.getByLabel(say("en", "danger.type_word", { word: say("en", "danger.confirm_word") })).fill("nope");
    await expect(go).toBeDisabled();
    // The word is right but the password is not: the service refuses and deletes nothing.
    await section.getByLabel(say("en", "danger.type_word", { word: say("en", "danger.confirm_word") })).fill(say("en", "danger.confirm_word"));
    await section.getByLabel(say("en", "danger.password")).fill("not-the-password");
    const answer = page.waitForResponse((r) => r.url().includes("/api/v1/danger/"));
    await go.click();
    expect((await answer).status()).toBe(403);
    await expect(section.getByRole("alert")).toHaveText(say("en", "errors.bad_password"));
  }
  await expect(page.locator(".sidebar")).toBeVisible(); // still signed in: nothing was reset
  const purge = main.getByRole("region", { name: say("en", "danger.purge.title") });
  await purge.getByLabel(say("en", "danger.password")).fill(PASSWORD);
  await purge.getByLabel(say("en", "danger.type_word", { word: say("en", "danger.confirm_word") })).fill(say("en", "danger.confirm_word"));
  await purge.getByRole("button", { name: say("en", "danger.purge.go"), exact: true }).click();
  await expect(purge.getByRole("status")).toContainText(/./);
  await axeClean(page);
});
