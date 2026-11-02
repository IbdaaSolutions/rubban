// 009: the rub console on the board (US1, US3; FR-003, FR-010, FR-011, FR-012). The demo runs
// with the console on (playwright.config.ts --console); its program is the real ``rub console``.
import { expect, type Page, test } from "@playwright/test";

import { axeClean, HAS_TTYD, layoutOf, noOverflow, prefer, say, signIn } from "./demo";

/** Open the console from a place this layout offers it: the footer (wide), More (phone), the
 *  account menu (split; its footer has the entry too, pressed by the wide runs). */
async function openFromLayout(page: Page): Promise<void> {
  const layout = layoutOf(page);
  if (layout === "wide") {
    await page.locator("footer.app-footer").getByRole("button", { name: say("en", "console.title") }).click();
  } else if (layout === "phone") {
    // More, from the bottom tabs: it keeps the project of the page it opens from (no reload).
    await page.locator("nav.bottom-tabs").getByRole("link", { name: say("en", "more.title") }).click();
    await page.getByRole("button", { name: say("en", "console.title") }).click();
  } else {
    await page.getByRole("button", { name: say("en", "account.menu") }).click();
    await page.locator(".menu-item", { hasText: say("en", "console.title") }).click();
  }
}

/** The console's terminal text (ttyd's xterm buffer, same-origin frame). */
async function screen(page: Page): Promise<string> {
  return page.frameLocator("iframe.terminal-frame").locator(".xterm-rows").innerText();
}

test("the owner opens the rub console, runs a command, and is refused anything else (US1, US2)", async ({ page }) => {
  test.skip(!HAS_TTYD, "the console's terminal needs ttyd");
  await signIn(page, "/#/p/harbour");
  const pressed = Date.now();
  await openFromLayout(page);
  const frame = page.frameLocator("iframe.terminal-frame");
  await expect(frame.locator(".xterm-rows")).toContainText("rub (harbour)>", { timeout: 10_000 });
  // The first console starts the terminal server too: the spec allows it longer (US1 scenario 1).
  expect(Date.now() - pressed).toBeLessThan(5_000);
  await frame.locator(".xterm-helper-textarea").focus();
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
  await axeClean(page, "iframe.terminal-frame"); // the terminal's own page is ttyd's
  // Close, then open again: the same console, with its output (FR-010).
  await page.getByRole("button", { name: say("en", "terminal.close") }).click();
  await expect(page.locator("iframe.terminal-frame")).toHaveCount(0);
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
  test.skip(!HAS_TTYD, "the console's terminal needs ttyd");
  test.skip(!(await page.evaluate(() => matchMedia("(pointer: coarse)").matches)), "the key bar is for touch screens");
  await signIn(page, "/#/p/harbour");
  await openFromLayout(page);
  await expect(page.frameLocator("iframe.terminal-frame").locator(".xterm-rows")).toContainText("rub (harbour)>");
  await expect(page.getByRole("toolbar", { name: say("en", "terminal.keys") })).toBeVisible();
  // Tab from the key bar completes a command from rub's own definitions (FR-008).
  await page.frameLocator("iframe.terminal-frame").locator(".xterm-helper-textarea").focus();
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
  await expect(page.getByRole("button", { name: say("en", "console.title") })).toHaveCount(0);
  if (layoutOf(page) === "phone") {
    await page.goto("/#/more");
    await expect(page.getByRole("heading", { name: say("en", "more.title") })).toBeVisible();
    await expect(page.getByRole("button", { name: say("en", "console.title") })).toHaveCount(0);
  }
  for (const path of ["/api/v1/console", "/console/"]) {
    const r = await page.request.get(path);
    expect(r.status(), path).toBe(404);
  }
});

test("Arabic: the console's controls are Arabic and right-to-left; its terminal stays left-to-right (XI)", async ({ page }) => {
  test.skip(!HAS_TTYD, "the console's terminal needs ttyd");
  await prefer(page, "ar");
  try {
    await signIn(page, "/#/p/harbour");
    if (layoutOf(page) === "phone") await page.goto("/#/more");
    else if (layoutOf(page) === "split") await page.getByRole("button", { name: say("ar", "account.menu") }).click();
    if (layoutOf(page) === "split") await page.locator(".menu-item", { hasText: say("ar", "console.title") }).click();
    else {
      const scope = layoutOf(page) === "wide" ? page.locator("footer.app-footer") : page;
      await scope.getByRole("button", { name: say("ar", "console.title") }).click();
    }
    await expect(page.getByRole("button", { name: say("ar", "console.end") })).toBeVisible();
    await expect(page.locator("iframe.terminal-frame")).toHaveCSS("direction", "ltr");
    await axeClean(page, "iframe.terminal-frame");
  } finally {
    await prefer(page, "en");
  }
});

test("on a view with no rail: Overlay floats over Home; split's Docked covers the whole workspace (010 FR-019)", async ({ page }) => {
  test.skip(!HAS_TTYD, "the console's terminal needs ttyd");
  test.skip(layoutOf(page) === "phone", "a phone has no Overlay");
  await signIn(page, "/#/");
  await page.evaluate(() => localStorage.setItem("rubban.terminal.place", "overlay"));
  await openFromLayout(page);
  await expect(page.locator("aside.terminal-window")).toBeVisible();
  await expect(page.locator("iframe.terminal-frame")).toBeVisible();
  await page.getByRole("button", { name: say("en", "terminal.close") }).click();
  await page.evaluate(() => localStorage.removeItem("rubban.terminal.place")); // Docked, the default
  if (layoutOf(page) !== "split") return; // the wide drawer: the next test
  await openFromLayout(page);
  await expect(page.locator("aside.terminal-pane")).toBeVisible();
  // It covers Home's one column, not a sliver past the edge (from column 2 it would be 1px wide).
  const covers = await page.evaluate(() => {
    const o = document.querySelector("aside.terminal-pane")?.getBoundingClientRect();
    const m = document.querySelector(".workspace > .main")?.getBoundingClientRect();
    return !!o && !!m && Math.abs(o.left - m.left) <= 1 && Math.abs(o.right - m.right) <= 1;
  });
  expect(covers).toBe(true);
});

test("Docked on a view with no rail: the drawer sits beside Home, not in a strip below it (review 3)", async ({ page }) => {
  test.skip(!HAS_TTYD, "the console's terminal needs ttyd");
  test.skip(layoutOf(page) !== "wide", "the drawer is the wide layout's");
  await signIn(page, "/#/");
  for (const where of ["/#/", "/#/p/harbour", "/#/usage"]) {
    await page.goto(where);
    await expect(page.locator("header.header")).toBeVisible();
    await page.evaluate(() => localStorage.removeItem("rubban.terminal.place")); // Docked, the default
    await openFromLayout(page);
    await expect(page.locator("aside.terminal-drawer")).toBeVisible();
    const side = await page.evaluate(() => {
      const d = document.querySelector("aside.terminal-drawer")?.getBoundingClientRect();
      const m = document.querySelector(".workspace > .main")?.getBoundingClientRect();
      return !!d && !!m && d.left >= m.right - 1 && Math.abs(d.top - m.top) <= 1 && d.height >= m.height - 1;
    });
    expect(side, where).toBe(true);
    await page.getByRole("button", { name: say("en", "terminal.close") }).click();
  }
});

test("Home names no project, even after visiting one (FR-005, review 3)", async ({ page }) => {
  test.skip(!HAS_TTYD, "the console's terminal needs ttyd");
  await signIn(page, "/#/p/harbour/t/app");
  await page.goto("/#/");
  await expect(page.locator("header.header")).toBeVisible();
  await openFromLayout(page);
  await expect.poll(() => screen(page), { timeout: 10_000 }).toContain("rub>");
  expect(await screen(page)).not.toContain("(harbour)");
});

test("focus goes back to the account menu's button after a console opened from the menu (XII, review 3)", async ({ page }) => {
  test.skip(!HAS_TTYD, "the console's terminal needs ttyd");
  test.skip(layoutOf(page) === "phone", "the phone's account sheet is checked by its own tests");
  await signIn(page, "/#/users");
  const button = page.getByRole("button", { name: say("en", "account.menu") });
  await button.click();
  await page.locator(".menu-item", { hasText: say("en", "console.title") }).click();
  await page.getByRole("button", { name: say("en", "terminal.close") }).click();
  await expect(button).toBeFocused();
});

test("closing a console that replaced a session terminal goes to the thread, not the terminal (review 3)", async ({ page }) => {
  test.skip(!HAS_TTYD, "the terminals need ttyd");
  test.skip(layoutOf(page) !== "wide", "the drawer is the wide layout's");
  await signIn(page, "/#/p/harbour/t/studio");
  await page.locator("#open-terminal").click();
  await expect(page).toHaveURL(/\/terminal/);
  await page.locator("footer.app-footer").getByRole("button", { name: say("en", "console.title") }).click();
  await expect(page.getByRole("button", { name: say("en", "console.end") })).toBeVisible();
  await page.getByRole("button", { name: say("en", "terminal.close") }).click();
  await expect(page.locator("aside.terminal-drawer")).toHaveCount(0);
  await expect(page).toHaveURL(/\/harbour\/agents\/studio$/);
});

test("one terminal drawer at a time: the console replaces an open session terminal (review E3)", async ({ page }) => {
  test.skip(!HAS_TTYD, "the terminals need ttyd");
  test.skip(layoutOf(page) !== "wide", "the drawer is the wide layout's");
  await signIn(page, "/#/p/harbour/t/studio/terminal");
  await expect(page.locator("aside.terminal-drawer")).toHaveCount(1);
  await page.locator("footer.app-footer").getByRole("button", { name: say("en", "console.title") }).click();
  await expect(page.getByRole("button", { name: say("en", "console.end") })).toBeVisible();
  await expect(page.locator("aside.terminal-drawer")).toHaveCount(1);
  await expect(page).not.toHaveURL(/\/terminal/);
  // Reached by its address, the terminal's entry became the thread's: Close goes there (review 4).
  await page.getByRole("button", { name: say("en", "terminal.close") }).click();
  await expect(page.locator("aside.terminal-drawer")).toHaveCount(0);
  await expect(page).toHaveURL(/\/harbour\/agents\/studio$/);
});

// Final review 4: the console's history and focus rules (consoleStore.ts, rules 1 to 3).
const footerEntry = (page: Page) => page.locator("footer.app-footer").getByRole("button", { name: say("en", "console.title") });

test("focus goes back to the menu's button after a console that replaced a session terminal closes (rule 3)", async ({ page }) => {
  test.skip(!HAS_TTYD, "the terminals need ttyd");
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
  test.skip(!HAS_TTYD, "the terminals need ttyd");
  test.skip(layoutOf(page) !== "wide", "the drawer is the wide layout's");
  await signIn(page, "/#/p/harbour/t/studio");
  await footerEntry(page).click();
  await expect(page.getByRole("button", { name: say("en", "console.end") })).toBeVisible();
  await page.locator("#open-terminal").click();
  await expect(page).toHaveURL(/\/terminal/);
  await expect(page.getByRole("button", { name: say("en", "console.end") })).toHaveCount(0);
  await page.getByRole("button", { name: say("en", "terminal.close") }).click();
  await expect(page.locator("aside.terminal-drawer")).toHaveCount(0);
  await expect(page).toHaveURL(/\/harbour\/agents\/studio$/);
});

test("Back and Forward close and reopen it; a reload keeps it; Close leaves no marked entry (rule 1)", async ({ page }) => {
  test.skip(!HAS_TTYD, "the console's terminal needs ttyd");
  test.skip(layoutOf(page) !== "wide", "the footer entry is the wide layout's");
  await signIn(page, "/#/users");
  const end = page.getByRole("button", { name: say("en", "console.end") });
  await footerEntry(page).click();
  await expect(end).toBeVisible();
  await page.goBack();
  await expect(end).toHaveCount(0);
  await expect(footerEntry(page)).toBeFocused();
  await page.goForward();
  await expect(end).toBeVisible();
  await page.reload();
  await expect(end).toBeVisible();
  await page.getByRole("button", { name: say("en", "terminal.close") }).click();
  await expect(end).toHaveCount(0);
  expect(await page.evaluate(() => (history.state as { rubbanConsole?: boolean } | null)?.rubbanConsole ?? false)).toBe(false);
});

test("focus: inside the console when it opens from the menu; left alone when the owner goes elsewhere (rule 3)", async ({ page }) => {
  test.skip(!HAS_TTYD, "the console's terminal needs ttyd");
  test.skip(layoutOf(page) !== "wide", "measured where every entry is offered");
  await signIn(page, "/#/");
  await page.getByRole("button", { name: say("en", "account.menu") }).click();
  await page.locator(".menu-item", { hasText: say("en", "console.title") }).click();
  await expect(page.getByRole("button", { name: say("en", "terminal.close") })).toBeFocused();
  // A project link while it is open: the console closes; focus is not pulled back to an entry.
  await page.locator('a[href="/harbour/continue"]').first().click();
  await expect(page.getByRole("button", { name: say("en", "console.end") })).toHaveCount(0);
  await page.waitForTimeout(300);
  await expect(footerEntry(page)).not.toBeFocused();
  await expect(page.getByRole("button", { name: say("en", "account.menu") })).not.toBeFocused();
});
