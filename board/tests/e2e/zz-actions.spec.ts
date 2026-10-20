// Actions that change the shared demo state for good (an answered permission request, a resend).
// Named to run last, and only once (desktop), so every other test sees the seeded state.
import { expect, test, type Page } from "@playwright/test";

import { iso, paneText } from "./demo";

const PASSWORD = "demo-password-123"; // test-only, from tests/fixtures/board_demo.py

async function signIn(page: Page, path: string) {
  await page.goto(path);
  await page.getByLabel("Username").fill("owner");
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.locator("header.header")).toBeVisible();
}

test.beforeEach(async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "changes shared state: runs once, last");
  // In English, whatever language an earlier spec left the owner in.
  await page.goto("/");
  const r = await page.request.post("/api/v1/auth/login", { data: { username: "owner", password: PASSWORD } });
  const { csrf } = (await r.json()) as { csrf: string };
  await page.request.patch("/api/v1/me", { data: { locale: "en" }, headers: { "x-rubban-csrf": csrf } });
  await page.request.post("/api/v1/auth/logout", { headers: { "x-rubban-csrf": csrf } });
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
