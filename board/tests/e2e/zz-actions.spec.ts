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
  await signIn(page, "/#/t/site");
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
  await signIn(page, "/#/t/billing");
  const card = page.getByRole("region", { name: /Rate limit reached/ }); // said plainly
  await card.getByRole("button", { name: "Send it again" }).click();
  await expect(page.locator(".thread-result, .action-result").first()).toHaveText("Sent again.");
  const log = page.getByRole("log", { name: `Conversation with ${iso("billing")}` });
  await expect(log.locator(".message-agent").last()).toContainText("Re-run the invoice export", { timeout: 20_000 });
});
