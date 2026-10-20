// Shared between playwright.config.ts and the specs: where the demo service says how to reach
// its hook socket (tests/fixtures/board_demo.py, RUBBAN_E2E_INFO).
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";

// RUBBAN_E2E_PORT lets a run sit beside a demo already serving on the default port.
export const PORT = Number(process.env.RUBBAN_E2E_PORT ?? 8432);

/** Whether the demo can serve terminals (ttyd on PATH). Terminal tests skip only on this, never
 * because a button failed to show up: that is the regression they exist to catch. */
export const HAS_TTYD = (() => {
  try {
    execFileSync("which", ["ttyd"], { stdio: "ignore" });
    return true;
  } catch {
    return false;
  }
})();

/** A value as the board puts it into a sentence: direction-isolated (Constitution XI, i18n.ts). */
export const iso = (value: string): string => `\u2068${value}\u2069`;
// Per port, so two test runs at once never send hook events to each other's demo service.
export const E2E_INFO = join(tmpdir(), `rubban-e2e-info-${PORT}.json`);
export const PYTHON = process.env.RUBBAN_PYTHON ?? "uv run python";
const REPO = fileURLToPath(new URL("../../..", import.meta.url));

type Info = { socket: string; spool: string; tmux: string; tokens: Record<string, string> };
const info = (): Info => JSON.parse(readFileSync(E2E_INFO, "utf-8")) as Info;

/** What a demo session's pane shows now (tmux capture), to check what reached the session. */
export function paneText(member: string): string {
  return execFileSync("tmux", ["-L", info().tmux, "capture-pane", "-p", "-J", "-t", `=rub_harbour_${member}:=claude`], {
    encoding: "utf-8",
  });
}

/** Send one hook event through the real rub-hook forwarder, as Claude Code would. */
export function hook(member: string, payload: Record<string, unknown>): void {
  const { socket, spool, tokens } = info();
  const [cmd, ...pre] = PYTHON.split(" ");
  execFileSync(
    cmd,
    [...pre, "-m", "rubban.hookfwd", "--ws", "harbour", "--member", member, "--socket", socket, "--spool", spool, `--token=${tokens[member] ?? ""}`],
    { cwd: REPO, input: JSON.stringify({ session_id: `demo-${member}`, ...payload }) },
  );
}

export const PASSWORD = "demo-password-123"; // test-only, from tests/fixtures/board_demo.py

/** A sign-in field's label in every language the board may show it in, from the catalogue. */
function authLabel(key: "username" | "password"): RegExp {
  const names = ["en", "ar"].map((code) => {
    const file = new URL(`../../../i18n/${code}/board.json`, import.meta.url);
    const label = (JSON.parse(readFileSync(file, "utf-8")) as { auth: Record<string, string> }).auth[key];
    return label.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  });
  return new RegExp(names.join("|"));
}

/** Sign in through the login form, in whichever language the board shows it. */
export async function signIn(page: Page, path = "/#/p/harbour", user = "owner"): Promise<void> {
  await page.goto(path);
  await page.getByLabel(authLabel("username")).fill(user);
  await page.getByLabel(authLabel("password")).fill(PASSWORD);
  await page.locator("form button[type=submit]").click();
  await expect(page.locator("header.header")).toBeVisible();
}

/** Save a user's language preference before the page loads, through the API. */
export async function prefer(page: Page, locale: string, user = "owner"): Promise<void> {
  await page.goto("/");
  const r = await page.request.post("/api/v1/auth/login", { data: { username: user, password: PASSWORD } });
  const { csrf } = (await r.json()) as { csrf: string };
  await page.request.patch("/api/v1/me", { data: { locale, theme: "system" }, headers: { "x-rubban-csrf": csrf } });
  await page.request.post("/api/v1/auth/logout", { headers: { "x-rubban-csrf": csrf } });
}

/** No horizontal scroll at this width (Constitution XII). */
export async function noOverflow(page: Page): Promise<void> {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
}

/** No WCAG 2.1 AA violations on the page as it stands. */
export async function axeClean(page: Page): Promise<void> {
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
  expect(results.violations, JSON.stringify(results.violations.map((v) => [v.id, v.nodes[0]?.target]))).toEqual([]);
}
