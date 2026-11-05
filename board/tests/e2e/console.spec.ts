// 009: the rub console on the board (US1, US3; FR-003, FR-010, FR-011, FR-012). The demo runs
// with the console on (playwright.config.ts --console); its program is the real ``rub console``.
import { expect, type Page, test } from "@playwright/test";

import { axeClean, HAS_TMUX, layoutOf, noOverflow, prefer, say, signIn, terminalText } from "./demo";

/** The foot's menu: where the console's entry is, at every width (016), the drawer first on a phone. */
async function openMenu(page: Page, code = "en"): Promise<void> {
  if (layoutOf(page) === "phone") await page.locator(".sidebar-open").click();
  await page.getByRole("button", { name: say(code, "account.menu") }).click();
}

async function openFromLayout(page: Page): Promise<void> {
  await openMenu(page);
  await page.locator(".menu-item", { hasText: say("en", "console.title") }).click();
}

const exactTerminal = new RegExp(`^${say("en", "thread.terminal")}`);
const screen = terminalText;

test("the owner opens the rub console, runs a command, and is refused anything else (US1, US2)", async ({ page }) => {
  test.skip(!HAS_TMUX, "the console's terminal needs tmux");
  await signIn(page, "/#/p/harbour");
  const pressed = Date.now();
  await openFromLayout(page);
  await expect.poll(() => screen(page), { timeout: 10_000 }).toContain("rub (harbour)>");
  // The first console starts the terminal server too: the spec allows it longer (US1 scenario 1).
  expect(Date.now() - pressed).toBeLessThan(5_000);
  await page.locator(".xterm-helper-textarea").focus();
  await page.keyboard.type("ls -la");
  await page.keyboard.press("Enter");
  await expect.poll(() => screen(page)).toContain("Only rub commands run here");
  await page.keyboard.type("status");
  await page.keyboard.press("Enter");
  await expect.poll(() => screen(page)).toContain("harbour · service");
  await noOverflow(page);
  // The head keeps Close and End on screen at every width (review W6).
  const width = page.viewportSize()?.width ?? 0;
  for (const name of [say("en", "terminal.close"), say("en", "console.end")]) {
    const box = await page.getByRole("button", { name }).boundingBox();
    expect(box && box.x >= 0 && box.x + box.width <= width, name).toBeTruthy();
  }
  await axeClean(page);
  // Close, then open again: the same console, with its output (FR-010).
  await page.getByRole("button", { name: say("en", "terminal.close") }).click();
  await expect(page.locator(".terminal-frame")).toHaveCount(0);
  const reopened = Date.now();
  await openFromLayout(page);
  await expect.poll(() => screen(page)).toContain("harbour · service");
  expect(Date.now() - reopened).toBeLessThan(2_000); // US1 scenario 1, the terminal server warm
  // End it: the sheet says so and offers to open a new one (Principle V).
  await page.getByRole("button", { name: say("en", "console.end") }).click();
  await expect(page.getByText(say("en", "console.ended"))).toBeVisible();
  await expect(page.getByRole("button", { name: say("en", "console.open_again") })).toBeVisible();
});

test("touch screens get the key bar on the console too (010 FR-012, 009 FR-011)", async ({ page }) => {
  test.skip(!HAS_TMUX, "the console's terminal needs tmux");
  test.skip(!(await page.evaluate(() => matchMedia("(pointer: coarse)").matches)), "the key bar is for touch screens");
  await signIn(page, "/#/p/harbour");
  await openFromLayout(page);
  await expect.poll(() => screen(page)).toContain("rub (harbour)>");
  await expect(page.getByRole("toolbar", { name: say("en", "terminal.keys") })).toBeVisible();
  // Tab from the key bar completes a command from rub's own definitions (FR-008).
  await page.locator(".xterm-helper-textarea").focus();
  await page.keyboard.type("me");
  await page.getByRole("button", { name: say("en", "terminal.key.tab"), exact: true }).click();
  await expect.poll(() => screen(page)).toContain("rub (harbour)> member");
});

test("the command palette offers the console to the owner (FR-003)", async ({ page }) => {
  await signIn(page, "/#/p/harbour");
  await page.keyboard.press("ControlOrMeta+k");
  await expect(page.getByRole("option", { name: say("en", "console.open") })).toBeVisible();
});

test("a non-owner sees no console and its addresses say nothing (US3, SC-003)", async ({ page }) => {
  await signIn(page, "/#/p/harbour", "brother");
  await openMenu(page);
  await expect(page.locator(".menu-item", { hasText: say("en", "console.title") })).toHaveCount(0);
  await expect(page.locator(".menu-item", { hasText: say("en", "auth.sign_out") })).toBeVisible(); // the menu is open
  for (const path of ["/api/v1/console", "/console/"]) {
    const r = await page.request.get(path);
    expect(r.status(), path).toBe(404);
  }
});

test("Arabic: the console's controls are Arabic and right-to-left; its terminal stays left-to-right (XI)", async ({ page }) => {
  test.skip(!HAS_TMUX, "the console's terminal needs tmux");
  await prefer(page, "ar");
  try {
    await signIn(page, "/#/p/harbour");
    await openMenu(page, "ar");
    await page.locator(".menu-item", { hasText: say("ar", "console.title") }).click();
    await expect(page.getByRole("button", { name: say("ar", "console.end") })).toBeVisible();
    await expect(page.locator(".terminal-host")).toHaveCSS("direction", "ltr");
    await axeClean(page);
  } finally {
    await prefer(page, "en");
  }
});

test("on Overview: Overlay floats over it; Docked covers the main area, the sidebar beside it (010 FR-019, 016 FR-013)", async ({ page }) => {
  test.skip(!HAS_TMUX, "the console's terminal needs tmux");
  test.skip(layoutOf(page) === "phone", "a phone has no Overlay");
  await signIn(page, "/#/");
  await page.evaluate(() => localStorage.setItem("rubban.terminal.place", "overlay"));
  await openFromLayout(page);
  await expect(page.locator("aside.terminal-window")).toBeVisible();
  await expect(page.locator(".terminal-frame")).toBeVisible();
  await page.getByRole("button", { name: say("en", "terminal.close") }).click();
  await page.evaluate(() => localStorage.removeItem("rubban.terminal.place")); // Docked, the default
  for (const where of ["/#/", "/#/p/harbour", "/#/usage"]) {
    await page.goto(where);
    await expect(page.locator(".sidebar")).toBeVisible();
    await openFromLayout(page);
    await expect(page.locator("aside.terminal-drawer")).toBeVisible();
    const covers = await page.evaluate(() => {
      const d = document.querySelector("aside.terminal-drawer")?.getBoundingClientRect();
      const m = document.querySelector(".workspace > .main")?.getBoundingClientRect();
      return !!d && !!m && Math.abs(d.left - m.left) <= 1 && Math.abs(d.right - m.right) <= 1 && d.height >= m.height - 1;
    });
    expect(covers, where).toBe(true);
    await page.getByRole("button", { name: say("en", "terminal.close") }).click();
  }
});

test("Home names no project, even after visiting one (FR-005, review 3)", async ({ page }) => {
  test.skip(!HAS_TMUX, "the console's terminal needs tmux");
  await signIn(page, "/#/p/harbour/t/app");
  await page.goto("/#/");
  await expect(page.locator(".sidebar, .sidebar-open").first()).toBeVisible();
  await openFromLayout(page);
  await expect.poll(() => screen(page), { timeout: 10_000 }).toContain("rub>");
  expect(await screen(page)).not.toContain("(harbour)");
});

test("focus goes back to the account menu's button after a console opened from the menu (XII, review 3)", async ({ page }) => {
  test.skip(!HAS_TMUX, "the console's terminal needs tmux");
  test.skip(layoutOf(page) === "phone", "the phone's account sheet is checked by its own tests");
  await signIn(page, "/#/users");
  const button = page.getByRole("button", { name: say("en", "account.menu") });
  await button.click();
  await page.locator(".menu-item", { hasText: say("en", "console.title") }).click();
  await page.getByRole("button", { name: say("en", "terminal.close") }).click();
  await expect(button).toBeFocused();
});

test("closing a console that replaced a session terminal goes to the thread, not the terminal (review 3)", async ({ page }) => {
  test.skip(!HAS_TMUX, "the terminals need tmux");
  test.skip(layoutOf(page) !== "wide", "the drawer is the wide layout's");
  await signIn(page, "/#/p/harbour/t/studio");
  await page.locator("#open-terminal").click();
  await expect(page).toHaveURL(/\/terminal/);
  await openFromLayout(page);
  await expect(page.getByRole("button", { name: say("en", "console.end") })).toBeVisible();
  await page.getByRole("button", { name: say("en", "terminal.close") }).click();
  await expect(page.locator("aside.terminal-drawer")).toHaveCount(0);
  await expect(page).toHaveURL(/\/harbour\/agents\/studio$/);
});

test("one terminal at a time: the console replaces an open session terminal (review E3)", async ({ page }) => {
  test.skip(!HAS_TMUX, "the terminals need tmux");
  test.skip(layoutOf(page) !== "wide", "the drawer is the wide layout's");
  await signIn(page, "/#/p/harbour/t/studio/terminal");
  await expect(page.locator(".thread-terminal")).toBeVisible();
  await openFromLayout(page);
  await expect(page.getByRole("button", { name: say("en", "console.end") })).toBeVisible();
  await expect(page.locator("aside.terminal-drawer")).toHaveCount(1);
  await expect(page).not.toHaveURL(/\/terminal/);
  // Reached by its address, the terminal's entry became the thread's: Close goes there (review 4).
  await page.getByRole("button", { name: say("en", "terminal.close") }).click();
  await expect(page.locator("aside.terminal-drawer")).toHaveCount(0);
  await expect(page).toHaveURL(/\/harbour\/agents\/studio$/);
});

// Final review 4: the console's history and focus rules (consoleStore.ts, rules 1 to 3).

test("focus goes back to the menu's button after a console that replaced a session terminal closes (rule 3)", async ({ page }) => {
  test.skip(!HAS_TMUX, "the terminals need tmux");
  test.skip(layoutOf(page) !== "wide", "the drawer is the wide layout's");
  await signIn(page, "/#/p/harbour/t/studio");
  await page.locator("#open-terminal").click();
  await expect(page).toHaveURL(/\/terminal/);
  const button = page.getByRole("button", { name: say("en", "account.menu") });
  await button.click();
  await page.locator(".menu-item", { hasText: say("en", "console.title") }).click();
  await expect(page.getByRole("button", { name: say("en", "console.end") })).toBeVisible();
  await page.getByRole("button", { name: say("en", "terminal.close") }).click();
  await expect(page).toHaveURL(/\/harbour\/agents\/studio$/);
  await expect(button).toBeFocused();
});

test("a session terminal opened over the console takes its place: its Close goes to the thread (rule 2)", async ({ page }) => {
  test.skip(!HAS_TMUX, "the terminals need tmux");
  test.skip(layoutOf(page) !== "wide", "the drawer is the wide layout's");
  await signIn(page, "/#/p/harbour/t/studio");
  await openFromLayout(page);
  await expect(page.getByRole("button", { name: say("en", "console.end") })).toBeVisible();
  // The console covers the main area, so the head's switch is reached from the palette.
  await page.keyboard.press("ControlOrMeta+k");
  await page.locator(".palette-option", { hasText: exactTerminal }).first().click();
  await expect(page).toHaveURL(/\/terminal/);
  await expect(page.getByRole("button", { name: say("en", "console.end") })).toHaveCount(0);
  await page.getByRole("button", { name: say("en", "session.conversation"), exact: true }).click();
  await expect(page.locator(".thread-terminal:visible")).toHaveCount(0);
  await expect(page).toHaveURL(/\/harbour\/agents\/studio$/);
});

test("Back and Forward close and reopen it; a reload keeps it; Close leaves no marked entry (rule 1)", async ({ page }) => {
  test.skip(!HAS_TMUX, "the console's terminal needs tmux");
  test.skip(layoutOf(page) !== "wide", "the account menu's entry is the wide layout's");
  await signIn(page, "/#/users");
  const end = page.getByRole("button", { name: say("en", "console.end") });
  await openFromLayout(page);
  await expect(end).toBeVisible();
  await page.goBack();
  await expect(end).toHaveCount(0);
  await expect(page.getByRole("button", { name: say("en", "account.menu") })).toBeFocused();
  await page.goForward();
  await expect(end).toBeVisible();
  await page.reload();
  await expect(end).toBeVisible();
  await page.getByRole("button", { name: say("en", "terminal.close") }).click();
  await expect(end).toHaveCount(0);
  expect(await page.evaluate(() => (history.state as { rubbanConsole?: boolean } | null)?.rubbanConsole ?? false)).toBe(false);
});

test("focus: inside the console when it opens from the menu; left alone when the owner goes elsewhere (rule 3)", async ({ page }) => {
  test.skip(!HAS_TMUX, "the console's terminal needs tmux");
  test.skip(layoutOf(page) !== "wide", "measured where every entry is offered");
  await signIn(page, "/#/");
  await page.getByRole("button", { name: say("en", "account.menu") }).click();
  await page.locator(".menu-item", { hasText: say("en", "console.title") }).click();
  await expect(page.getByRole("button", { name: say("en", "terminal.close") })).toBeFocused();
  // A project link while it is open: the console closes; focus is not pulled back to an entry.
  await page.locator('a[href="/harbour/continue"]').first().click();
  await expect(page.getByRole("button", { name: say("en", "console.end") })).toHaveCount(0);
  await page.waitForTimeout(300);
  await expect(page.getByRole("button", { name: say("en", "account.menu") })).not.toBeFocused();
});
