// Shared between playwright.config.ts and the specs: where the demo service says how to reach
// its hook socket (tests/fixtures/board_demo.py, RUBBAN_E2E_INFO).
import { execFileSync, spawn, type ChildProcess } from "node:child_process";
import { readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { isAbsolute, join, relative, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";

import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";

// RUBBAN_E2E_PORT lets a run sit beside a demo already serving on the default port.
export const PORT = Number(process.env.RUBBAN_E2E_PORT ?? 8432);
/** 012: a service with no project at all beside each run's demo (scripts/e2e-empty.mjs), 100
 * ports up so it never meets another run's demo (scripts/e2e.mjs counts up from its base). */
export const EMPTY_PORT = PORT + 100;
export const EMPTY_URL = `http://127.0.0.1:${EMPTY_PORT}`;

/** Whether the demo can serve terminals (tmux on PATH). Terminal tests skip only on this, never
 * because a button failed to show up: that is the regression they exist to catch. */
export const HAS_TMUX = (() => {
  try {
    execFileSync("which", ["tmux"], { stdio: "ignore" });
    return true;
  } catch {
    return false;
  }
})();

/** Whether gh is on PATH: without it PRs & CI says "gh isn't installed" before any remote is looked
 * at, so the "No GitHub remote" check (007 K3) needs it. */
export const HAS_GH = (() => {
  try {
    execFileSync("which", ["gh"], { stdio: "ignore" });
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
/** The catalogue the service serves (RUBBAN_I18N_DIR, as rubban.messages reads it; by default the
 * repository's i18n/), so a test reads the very sentences the board shows. */
const CATALOGUES = (() => {
  const dir = process.env.RUBBAN_I18N_DIR;
  if (dir === undefined || dir === "") return join(REPO, "i18n");
  const at = relative(REPO, resolve(dir));
  // A catalogue outside the repository (a scratch copy, as i18n.spec.ts gives only its own child
  // service) would let B5 pass against sentences no one reviews: refused unless asked for.
  const outside = at === ".." || at.startsWith(`..${sep}`) || isAbsolute(at);
  if (outside && process.env.RUBBAN_I18N_ALLOW_EXTERNAL !== "1")
    throw new Error(
      `RUBBAN_I18N_DIR=${dir} is outside the repository: the end-to-end tests would check the board against a catalogue that is not the repository's. Unset it, or set RUBBAN_I18N_ALLOW_EXTERNAL=1 to run against it on purpose.`,
    );
  if (outside)
    console.warn(`\n*** e2e: RUBBAN_I18N_DIR=${dir} is outside the repository (RUBBAN_I18N_ALLOW_EXTERNAL=1): these results are not the repository's catalogue. ***\n`);
  return dir;
})();
const catalogueFile = (code: string) => join(CATALOGUES, code, "board.json");

type Info = { socket: string; spool: string; tmux: string; tokens: Record<string, string> };
const info = (): Info => JSON.parse(readFileSync(E2E_INFO, "utf-8")) as Info;

/** The folder a demo tmux window's shell is in now (tmux's own report). Partner shells run on a
 * server of their own (the demo's socket name + "-partner", launch/tmux.py partner_socket). */
export function paneFolder(session: string, window: string, partner = false): string {
  return execFileSync("tmux", ["-L", partner ? `${info().tmux}-partner` : info().tmux, "display-message", "-p", "-t", `=${session}:=${window}`, "#{pane_current_path}"], {
    encoding: "utf-8",
  }).trim();
}

/** What a demo session's pane shows now (tmux capture), to check what reached the session. Every
 * window of the member's session: since 011 each thread has its own (named by its conversation),
 * so a thread started on the board is not in the seeded "claude" window. */
export function paneText(member: string): string {
  const session = `=rub_harbour_${member}`;
  const windows = execFileSync("tmux", ["-L", info().tmux, "list-windows", "-t", session, "-F", "#{window_name}"], { encoding: "utf-8" })
    .split("\n")
    .filter(Boolean);
  return windows
    .map((w) => execFileSync("tmux", ["-L", info().tmux, "capture-pane", "-p", "-J", "-t", `${session}:=${w}`], { encoding: "utf-8" }))
    .join("\n");
}

/** Where a demo session's cursor is now (tmux's own report): proves how many keys reached it. */
export function paneCursor(member: string): number {
  return Number(
    execFileSync("tmux", ["-L", info().tmux, "display-message", "-p", "-t", `=rub_harbour_${member}:=claude`, "#{cursor_x}"], {
      encoding: "utf-8",
    }).trim(),
  );
}

/** Whether a demo session's pane is in tmux copy mode now (``#{pane_in_mode}``, 010 FR-020). */
export function paneInMode(member: string): boolean {
  return (
    execFileSync("tmux", ["-L", info().tmux, "display-message", "-p", "-t", `=rub_harbour_${member}:=claude`, "#{pane_in_mode}"], {
      encoding: "utf-8",
    }).trim() === "1"
  );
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
    const label = (JSON.parse(readFileSync(catalogueFile(code), "utf-8")) as { auth: Record<string, string> }).auth[key];
    return label.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  });
  return new RegExp(names.join("|"));
}

/** Sign in through the login form, in whichever language the board shows it. */
export async function signIn(page: Page, path = "/harbour", user = "owner"): Promise<void> {
  await page.goto(path);
  await page.getByLabel(authLabel("username")).fill(user);
  await page.getByLabel(authLabel("password")).fill(PASSWORD);
  await page.locator("form button[type=submit]").click();
  await expect(page.locator(".sidebar, .sidebar-open").first()).toBeVisible();
}

/** Save a user's language preference before the page loads, through the API. */
export async function prefer(page: Page, locale: string, user = "owner"): Promise<void> {
  await page.goto("/");
  const r = await page.request.post("/api/v1/auth/login", { data: { username: user, password: PASSWORD } });
  const { csrf } = (await r.json()) as { csrf: string };
  await page.request.patch("/api/v1/me", { data: { locale, theme: "system", palette: "ember" }, headers: { "x-rubban-csrf": csrf } });
  await page.request.post("/api/v1/auth/logout", { headers: { "x-rubban-csrf": csrf } });
}

/** What a terminal on the page shows, history included. The renderer draws on a canvas, so this
 *  reads xterm's own buffer. */
export function terminalText(page: Page): Promise<string> {
  return page.evaluate(() => {
    type Buffer = { length: number; getLine: (i: number) => { translateToString: (trim: boolean) => string } | undefined };
    const host = document.querySelector(".terminal-host") as (Element & { rubbanTerm?: { buffer: { active: Buffer } } }) | null;
    const buffer = host?.rubbanTerm?.buffer.active;
    if (!buffer) return "";
    return Array.from({ length: buffer.length }, (_, i) => buffer.getLine(i)?.translateToString(true) ?? "").join("\n");
  });
}

/** No horizontal scroll at this width (Constitution XII). */
export async function noOverflow(page: Page): Promise<void> {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
}

/** No WCAG 2.1 AA violations on the page as it stands. */
export async function axeClean(page: Page, exclude?: string): Promise<void> {
  const builder = new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]);
  const results = await (exclude ? builder.exclude(exclude) : builder).analyze();
  expect(results.violations, JSON.stringify(results.violations.map((v) => [v.id, v.nodes[0]?.target]))).toEqual([]);
}

/** The board's layout at this page's width (board/src/app/layout.ts: 48rem and 80rem). */
export function layoutOf(page: Page): "phone" | "split" | "wide" {
  const width = page.viewportSize()?.width ?? 1440;
  return width >= 1280 ? "wide" : width >= 768 ? "split" : "phone";
}

const catalogues = new Map<string, Record<string, unknown>>();

/** A catalogue sentence as the board shows it: each value direction-isolated (i18n.ts). Read
 * from the catalogue, so a test never carries its own copy of a translation. */
export function say(code: string, key: string, values: Record<string, string> = {}): string {
  let cat = catalogues.get(code);
  if (!cat) {
    cat = JSON.parse(readFileSync(catalogueFile(code), "utf-8")) as Record<string, unknown>;
    catalogues.set(code, cat);
  }
  const text = key
    .split(".")
    .reduce<unknown>((o, k) => (o && typeof o === "object" ? (o as Record<string, unknown>)[k] : undefined), cat);
  if (typeof text !== "string") throw new Error(`no ${code} catalogue key ${key}`);
  return text.replace(/\{\{(\w+)\}\}/g, (_, name: string) => iso(values[name] ?? ""));
}

type Card = Record<string, unknown> & { name?: string };

/** Show the board an observed state the demo cannot reach (the live feed's cards, rewritten
 * before the board sees them). Everything else passes through untouched. */
export async function rewriteCards(page: Page, change: (card: Card) => void): Promise<void> {
  await page.routeWebSocket("**/api/v1/live", (ws) => {
    const server = ws.connectToServer();
    ws.onMessage((m) => server.send(m));
    server.onMessage((m) => {
      if (typeof m !== "string") return ws.send(m);
      const data = JSON.parse(m) as { type?: string; cards?: Card[] };
      if (data.type === "cards") for (const c of data.cards ?? []) change(c);
      ws.send(JSON.stringify(data));
    });
  });
}

/** A plural catalogue sentence for `count`, in that language's plural form (i18next's rule). */
export function sayCount(code: string, key: string, count: number, values: Record<string, string> = {}): string {
  return say(code, `${key}_${new Intl.PluralRules(code).select(count)}`, { ...values, count: String(count) });
}

/** Write to a member through the board's API, as the composer would (its CSRF header too), once
 * any turn an earlier test started has ended (a working session refuses a new message). */
export async function compose(page: Page, member: string, text: string): Promise<void> {
  await settled(page, member);
  const me = (await (await page.request.get("/api/v1/me")).json()) as { csrf: string };
  const cards = (await (await page.request.get("/api/v1/cards")).json()) as { cards: { id: string; name: string }[] };
  const card = cards.cards.find((c) => c.name === member);
  expect(card).toBeTruthy();
  const r = await page.request.post(`/api/v1/cards/${card?.id}/compose`, { data: { text }, headers: { "x-rubban-csrf": me.csrf } });
  expect(r.status()).toBeLessThan(300);
}

/** Wait until a member's card is no longer working (its turn has ended). */
export async function settled(page: Page, member: string): Promise<void> {
  await expect
    .poll(async () => {
      const cards = (await (await page.request.get("/api/v1/cards")).json()) as { cards: { name: string; lane: string }[] };
      return cards.cards.find((c) => c.name === member)?.lane;
    }, { timeout: 15_000 })
    .not.toBe("working");
}

// --- 012: a service of its own, with no owner yet (scripts/e2e-empty.mjs --no-owner) -------------

const BOARD = fileURLToPath(new URL("../..", import.meta.url));

export interface Fresh {
  base: string;
  link: string;
  secret: string;
  code: string;
  stop: () => Promise<void>;
}

/** A service with no owner on its own port (each caller its own slot, each size's run its own
 *  ports: PORT is per run, scripts/e2e.mjs), and what it printed: the setup link and the folder
 *  tree to scan ("code" holding alpha, beta and gamma). */
export async function freshService(slot: number): Promise<Fresh> {
  const port = PORT + 300 + 10 * slot;
  const child: ChildProcess = spawn("node", ["scripts/e2e-empty.mjs", String(port), "--no-owner"], {
    cwd: BOARD,
    env: process.env,
    stdio: ["ignore", "pipe", "pipe"],
  });
  let out = "";
  child.stdout?.on("data", (c: Buffer) => (out += c.toString()));
  child.stderr?.on("data", () => undefined); // the service's own log: not needed here
  const stop = () =>
    new Promise<void>((done) => {
      if (child.exitCode !== null) return done();
      child.once("exit", () => done());
      child.kill("SIGTERM");
    });
  const base = `http://127.0.0.1:${port}`;
  await expect.poll(() => /\/-\/setup#\S+/.test(out) && /^E2E_CODE=/m.test(out), { timeout: 30_000 }).toBe(true);
  await expect
    .poll(async () => fetch(`${base}/api/v1/auth/methods`).then((r) => r.status).catch(() => 0), { timeout: 30_000 })
    .toBe(200);
  const link = /(http:\/\/\S+\/-\/setup#\S+)/.exec(out)?.[1] ?? "";
  const code = /^E2E_CODE=(.+)$/m.exec(out)?.[1]?.trim() ?? "";
  expect(link.startsWith(`${base}/-/setup#`)).toBe(true); // the board's own address, the setup path
  return { base, link, secret: link.split("#")[1] ?? "", code, stop };
}

/** A fresh service with its owner signed in on this page, the tree added as a scan folder and a
 *  project `name` whose one agent is alpha, made through the routes the board uses. */
export async function freshProject(page: Page, slot: number, name: string): Promise<Fresh & { folder: string; csrf: string }> {
  const svc = await freshService(slot);
  const owner = await page.request.post(`${svc.base}/api/v1/setup/owner`, { data: { secret: svc.secret, username: "owner", password: PASSWORD } });
  expect(owner.status()).toBe(201);
  const { csrf } = (await owner.json()) as { csrf: string };
  const headers = { "x-rubban-csrf": csrf, origin: svc.base };
  const added = await page.request.post(`${svc.base}/api/v1/scan-folders`, { data: { path: svc.code }, headers });
  expect(added.status()).toBe(201);
  const folder = ((await added.json()) as { path: string }).path;
  const made = await page.request.post(`${svc.base}/api/v1/projects`, {
    headers,
    data: {
      name,
      root: folder,
      prefix: null,
      lead: { enabled: true },
      members: [{ name: "alpha", path: `${folder}/alpha`, role: "", model: null, start_commands: [], inherit: [], detected: ["git"] }],
      tickets: { folder_limit: 3, lead_may_add_agents: false },
      remote_control: false,
    },
  });
  expect(made.status()).toBe(201);
  return { ...svc, folder, csrf };
}
