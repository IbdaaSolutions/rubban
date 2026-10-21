// Actions that change the shared demo state for good (an answered permission request, a resend).
// Named to run last, and only once (desktop, the last project in playwright.config.ts: the
// projects run one after another, in that order), so every other test sees the seeded state.
import { expect, test, type Page } from "@playwright/test";

import { axeClean, HAS_TTYD, iso, paneText, prefer, rewriteCards, say, signIn } from "./demo";

const tile = (page: Page, name: string) => page.locator("li.tile", { has: page.locator(`h3[id="tile-${name}"]`) });
type Card = { id: string; name: string; permission: { request: string; digest: string } | null };
const cardsOf = async (page: Page, project: string): Promise<Card[]> =>
  ((await (await page.request.get(`/api/v1/cards?project=${project}`)).json()) as { cards: Card[] }).cards;

test.beforeEach(async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "changes shared state: runs once, last");
  // In English, whatever language an earlier spec left the owner in.
  await prefer(page, "en");
});

// 005 T041: from each surface, one click reaches the real session.
test("Terminal from a tile, a queue item and the context pane opens that session (T041)", async ({ page }) => {
  test.skip(!HAS_TTYD, "ttyd is not installed here");
  await signIn(page, "/#/p/harbour");
  const ids = Object.fromEntries((await cardsOf(page, "harbour")).map((c) => [c.name, c.id]));
  await tile(page, "studio").getByRole("button", { name: `Terminal of ${iso("studio")}` }).click();
  await expect(page).toHaveURL(new RegExp(`#/p/harbour/t/studio/terminal\\?card=${ids.studio}$`));
  await expect(page.locator("iframe.terminal-frame")).toBeVisible();
  await page.getByRole("button", { name: "Close terminal" }).click();
  await page.goto("/#/");
  const infra = page.locator(".queue li.queue-item", { has: page.locator('a.queue-link[data-project="harbour"][data-thread="infra"]') });
  await infra.getByRole("button", { name: `Terminal of ${iso("infra")}` }).click();
  await expect(page).toHaveURL(new RegExp(`#/p/harbour/t/infra/terminal\\?card=${ids.infra}$`));
  await expect(page.locator("iframe.terminal-frame")).toBeVisible();
  await page.getByRole("button", { name: "Close terminal" }).click();
  // The context pane opens it in place, never by itself (research R7).
  await page.goto("/#/p/harbour/t/studio");
  const pane = page.locator("aside.context");
  await expect(pane.locator("iframe")).toHaveCount(0);
  await pane.getByRole("button", { name: "Terminal", exact: true }).click();
  await expect(pane.locator("iframe.context-terminal")).toHaveAttribute("src", `/term/${ids.studio}/`);
  await pane.getByRole("button", { name: "Close terminal" }).click();
  await expect(pane.locator("iframe")).toHaveCount(0);
});

test("each part of the session control says why it cannot open: terminal off, no Remote Control (T041)", async ({ page }) => {
  // studio as a session would be with the web terminal off and no Remote Control link.
  await rewriteCards(page, (c) => {
    if (c.name === "studio") Object.assign(c, { terminal_state: "off", terminal_available: false, remote_control: null });
  });
  await signIn(page, "/#/p/harbour");
  for (const [path, control] of [
    ["/#/p/harbour", () => tile(page, "studio").locator(".session-control")],
    ["/#/p/harbour/t/studio", () => page.locator(".thread-head .session-control")],
    ["/#/p/harbour/t/studio", () => page.locator("aside.context .session-control")],
  ] as const) {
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
  await page.getByRole("button", { name: "New conversation", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: /New conversation with/ });
  await dialog.getByRole("button", { name: "Start", exact: true }).click();
  // Refused: infra's current conversation holds the folder. Stop it (asked first) and retry.
  await dialog.getByRole("button", { name: "Stop it first" }).click({ timeout: 10_000 });
  await dialog.getByRole("button", { name: "Stop it and try again" }).click();
  await expect(dialog).toHaveCount(0, { timeout: 15_000 }); // started: the board went there
  // Its record while starting, then its live thread (with the message box) once it is seen.
  await expect(page).toHaveURL(/#\/p\/harbour\/t\/infra$/, { timeout: 15_000 });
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
  await expect(page).toHaveURL(new RegExp(`#/(p/harbour/t/infra|c/${related?.id})$`));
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
  await expect(page).toHaveURL(/#\/p\/harbour\/t\/app$/, { timeout: 15_000 });
  await expect.poll(async () => (await list()).find((c) => c.id === past?.id)?.running, { timeout: 15_000 }).toBe(true);
  await page.goto(`/#/c/${past?.id}`);
  await expect(page.locator(".conversation-sub")).toContainText("Running");
  await page.getByRole("link", { name: "Go to the live conversation" }).click();
  await expect(page).toHaveURL(/#\/p\/harbour\/t\/app$/);
  // Stop it again, then branch it: a new conversation from this one, which stays as it was.
  await page.goto(`/#/c/${past?.id}`);
  await page.getByRole("button", { name: "Stop the conversation", exact: true }).click();
  await page.getByRole("button", { name: "Stop the conversation", exact: true }).click();
  await expect(page.locator(".conversation-sub")).toContainText("Stopped", { timeout: 10_000 });
  await page.getByRole("button", { name: "Branch into a new conversation", exact: true }).click();
  await expect.poll(async () => (await list()).find((c) => c.origin === "branch")?.origin_id, { timeout: 15_000 }).toBe(past?.id);
  const branched = (await list()).find((c) => c.origin === "branch");
  await expect(page).toHaveURL(new RegExp(`#/(p/harbour/t/app|c/${branched?.id})$`), { timeout: 15_000 });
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
  await page.getByRole("button", { name: "New conversation", exact: true }).click();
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
  await expect(page).toHaveURL(/#\/p\/harbour\/t\/[^/]+$/, { timeout: 15_000 }); // on to its live thread once seen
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
  // listed, then stopped after one confirmation. studio's normal one is never stopped here: its
  // start is refused, reported on its own, without affecting billing.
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
      expect.objectContaining({ member: "studio", outcome: "start_failed", code: "folder_held" }),
    ]),
  );
  await expect(billingRow).toContainText("Started. Its message box holds the plan, not sent.");
  const studioRow = dialog.locator("li.plan-result", { hasText: "studio" });
  await expect(studioRow).toContainText("Not started: the new conversation couldn't be started.");
  await expect(studioRow).toContainText("Another conversation is running in this folder");
  await expect(studioRow.getByRole("link", { name: "Open that conversation" })).toBeVisible();
  await expect(dialog).toContainText("Nothing was sent.");

  // The box holds the plan as the service gave it; nothing reached the session.
  await billingRow.getByRole("link", { name: "Open its message box" }).click();
  await expect(page).toHaveURL(/#\/p\/harbour\/t\/billing$/);
  const box = page.getByLabel(`Message to ${iso("billing")}`);
  await expect(box).toHaveValue(draft);
  expect(draft).toContain("checkout");
  expect(paneText("billing")).not.toContain("new_checkout");
  await expect(page.getByRole("log").getByText("new_checkout")).toHaveCount(0);
});

test("a lead plan with two members: each starts its own linked plan conversation (FR-041)", async ({ page }) => {
  await signIn(page, "/#/p/harbour/history/room");
  // docs is stopped (005); studio needs a free folder: stop what runs there now (as a user
  // would, asked first elsewhere; here through the service).
  const me = (await (await page.request.get("/api/v1/me")).json()) as { csrf: string };
  for (const member of ["studio"]) {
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
