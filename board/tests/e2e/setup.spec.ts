// 012 US2 (T019; FR-004 to FR-012, research R12): the first start, from the setup link `rub up`
// prints to the owner's own Project. Each test starts its own service with no account at all
// (scripts/e2e-empty.mjs --no-owner): a throwaway config, state and folder tree ("code" holding
// alpha, beta and gamma, each a git folder, and a CLAUDE.md of its own), and the link printed by
// the real setup.issue and setup.link. The link is opened exactly as printed, on a fresh load: the
// secret leaves the address bar at once; the account signs the owner in; the wizard goes from
// readiness to Create at this run's screen size (phone-390 is the 390 x 844 phone), in English
// and in Arabic, with axe AA and no sideways scroll at every step; a reload resumes the wizard
// where it was; the draft never holds the password or the secret; the used link is refused.
import { expect, test, type Page } from "@playwright/test";

import { axeClean, freshService, iso, noOverflow, PASSWORD, say, sayCount, type Fresh } from "./demo";

/** A number as the board writes it in this locale (Constitution XI: from locale data). */
const num = (locale: string, n: number) => new Intl.NumberFormat(locale).format(n);

/** The heading that names the step: "Step n of 7: name". */
const stepHeading = (page: Page, locale: string, n: number, step: string) =>
  page.getByRole("heading", {
    level: 2,
    name: say(locale, "wizard.progress", { n: num(locale, n), count: num(locale, 7), step: say(locale, `wizard.step.${step}`) }),
  });

const next = (page: Page, locale: string) => page.locator(".wizard-nav").getByRole("button", { name: say(locale, "wizard.next") });

/** No sideways scroll anywhere: neither the page nor the wizard's own scrolling body (a long
 *  path that does not wrap scrolls the body, not the page, so the page alone would not show it). */
async function noSidewaysScroll(page: Page): Promise<void> {
  await noOverflow(page);
  const inside = await page.evaluate(() =>
    [...document.querySelectorAll<HTMLElement>(".wizard-body")].map((el) => ({ over: el.scrollWidth - el.clientWidth, at: el.className })),
  );
  for (const box of inside) expect(box.over, `${box.at} scrolls sideways`).toBeLessThanOrEqual(0);
}

async function settled(page: Page): Promise<void> {
  await noSidewaysScroll(page);
  await axeClean(page);
}

/** From 48rem the step strip shows: every step on one line (never the last alone below), and
 *  the wizard's column in the middle of a wide body (never against one edge). */
async function stripAndColumn(page: Page): Promise<void> {
  const strip = page.locator(".wizard-progress");
  if (!(await strip.isVisible())) return; // a phone: the heading says "Step n of 7" instead
  const tops = await page.locator(".wizard-progress-item").evaluateAll((items) => items.map((i) => Math.round(i.getBoundingClientRect().top)));
  expect(new Set(tops).size, `the steps sit on ${new Set(tops).size} lines`).toBe(1);
  const gaps = await page.evaluate(() => {
    const body = document.querySelector(".wizard-body");
    const step = document.querySelector(".wizard-step");
    if (!body || !step) return null;
    const s = step.getBoundingClientRect();
    const left = body.getBoundingClientRect().left + body.clientLeft; // inside the border and any scrollbar
    return { start: s.left - left, end: left + body.clientWidth - s.right };
  });
  if (gaps) expect(Math.abs(gaps.start - gaps.end), JSON.stringify(gaps)).toBeLessThanOrEqual(2);
}

/** A path box reads left to right on every page, wrapped lines starting at its left (XI). */
async function pathsLeftToRight(page: Page): Promise<void> {
  const styles = await page
    .locator(".wizard code.path")
    .evaluateAll((codes) => codes.map((c) => ({ dir: getComputedStyle(c).direction, align: getComputedStyle(c).textAlign })));
  expect(styles.length).toBeGreaterThan(0);
  for (const s of styles) {
    expect(s.dir).toBe("ltr");
    expect(["start", "left"]).toContain(s.align);
  }
}

/** What this browser keeps of the wizard's draft (FR-008). */
const storedDrafts = (page: Page) =>
  page.evaluate(() =>
    Object.keys(localStorage)
      .filter((k) => k.startsWith("rubban.wizard.draft."))
      .map((k) => localStorage.getItem(k) ?? ""),
  );

for (const [slot, locale] of [
  [0, "en"],
  [1, "ar"],
] as const) {
  test.describe(`${locale}: first start`, () => {
    test.use({ locale });
    let svc: Fresh | null = null;
    test.afterEach(async () => {
      await svc?.stop();
      svc = null;
    });

    test(`${locale}: the setup link, the owner account and the whole wizard to a new project (US2)`, async ({ page, browser }) => {
      test.setTimeout(180_000);
      const errors: string[] = [];
      page.on("pageerror", (e) => errors.push(e.message));
      await page.emulateMedia({ reducedMotion: "reduce" });
      svc = await freshService(slot);
      const { base, link, secret, code } = svc;
      const name = `wiz-${locale}`;

      // --- the link, exactly as printed, on a fresh load: the secret leaves the address at once.
      await page.goto(link);
      await expect(page.getByRole("heading", { level: 2, name: say(locale, "setup.title") })).toBeVisible();
      expect(page.url()).toBe(`${base}/-/setup`);
      expect(await page.evaluate(() => window.location.href)).not.toContain(secret);
      expect(await page.evaluate(() => window.location.hash)).toBe("");
      await expect(page.locator("html")).toHaveAttribute("lang", locale);
      await expect(page.locator("html")).toHaveAttribute("dir", locale === "ar" ? "rtl" : "ltr");
      await expect(page.getByText(sayCount(locale, "setup.password_hint", 12))).toBeVisible();
      await settled(page);
      await page.getByLabel(say(locale, "auth.username")).fill("owner");
      await page.getByLabel(say(locale, "auth.password"), { exact: true }).fill(PASSWORD);
      // Typed again: a mismatch is refused at the box, in words, with focus there, and sent nowhere.
      const confirmBox = page.getByLabel(say(locale, "auth.confirm_password"), { exact: true });
      await confirmBox.fill(`${PASSWORD}x`);
      await page.getByRole("button", { name: say(locale, "setup.create") }).click();
      await expect(confirmBox).toBeFocused();
      await expect(confirmBox).toHaveAttribute("aria-invalid", "true");
      await expect(confirmBox).toHaveAccessibleDescription(say(locale, "auth.password_mismatch"));
      await expect(page).toHaveURL(`${base}/-/setup`);
      await confirmBox.fill(PASSWORD);
      await expect(confirmBox).not.toHaveAttribute("aria-invalid", "true");
      await page.getByRole("button", { name: say(locale, "setup.create") }).click();

      // --- signed in, at the wizard (FR-007a).
      await expect(page).toHaveURL(`${base}/-/new-project`);
      await expect(page.getByRole("heading", { level: 1, name: say(locale, "home.add_project") })).toBeVisible();
      await expect(stepHeading(page, locale, 1, "readiness")).toBeVisible();
      await expect(page.getByText(say(locale, "wizard.readiness.check.listen"))).toBeVisible({ timeout: 15_000 });
      await expect(page.locator(".readiness-line")).toHaveCount(3); // the board, claude, tmux: each said
      await settled(page);

      // --- folders: typed once, here only (FR-004); looked inside; browsed without typing.
      await next(page, locale).click();
      await expect(stepHeading(page, locale, 2, "folders")).toBeVisible();
      await expect(page.getByText(say(locale, "wizard.folders.none"))).toBeVisible();
      await page.getByLabel(say(locale, "wizard.folders.add_label")).fill(code);
      await page.getByRole("button", { name: say(locale, "wizard.folders.add") }).click();
      const folder = page.locator("li.scan-folder");
      await expect(folder).toHaveCount(1);
      const stored = ((await (await page.request.get(`${base}/api/v1/scan-folders`)).json()) as { path: string }[])[0]?.path ?? "";
      await expect(page.getByRole("status").filter({ hasText: say(locale, "wizard.folders.added", { path: stored }) })).toBeVisible();
      await folder.getByRole("button", { name: say(locale, "wizard.folders.browse") }).click();
      const picker = folder.locator(".folder-picker");
      await expect(picker.getByRole("button", { name: "alpha" })).toBeVisible();
      await expect(picker.getByRole("button", { name: say(locale, "folder_picker.up") })).toBeDisabled(); // never above it
      await settled(page);
      await picker.getByRole("button", { name: say(locale, "action.cancel") }).click();
      await folder.getByRole("button", { name: say(locale, "wizard.folders.scan") }).click();
      await expect(folder.locator(".scan-summary")).toContainText(iso(stored));
      // A deep path with a long name and nowhere to break it (scripts/e2e-empty.mjs): wrapped in
      // the sentences and boxes that show it, never scrolling the page or the wizard sideways.
      expect(stored.length).toBeGreaterThan(100);
      await settled(page);
      await pathsLeftToRight(page);
      await stripAndColumn(page);

      // --- agents: tick two of the three.
      await next(page, locale).click();
      await expect(stepHeading(page, locale, 3, "agents")).toBeVisible();
      for (const n of ["alpha", "beta", "gamma"]) await expect(page.getByRole("checkbox", { name: n, exact: true })).not.toBeChecked();
      await page.getByRole("checkbox", { name: "alpha", exact: true }).check();
      await page.getByRole("checkbox", { name: "beta", exact: true }).check();
      await expect(page.getByText(sayCount(locale, "wizard.agents.chosen", 2))).toBeVisible();
      // gamma as the lead's folder, without ticking it as an agent first (a folder is one or the other).
      const row = (n: string) => page.locator("li.candidate").filter({ has: page.getByRole("checkbox", { name: n, exact: true }) });
      await row("gamma").getByRole("button", { name: say(locale, "wizard.agents.use_as_lead") }).click();
      await expect(row("gamma").getByText(say(locale, "wizard.agents.lead_mark"))).toBeVisible();
      await expect(page.getByRole("checkbox", { name: "gamma", exact: true })).not.toBeChecked();
      await expect(page.locator(".candidate-lead-mark")).toHaveCount(1); // at most one
      await settled(page);

      // --- a reload resumes here, with the choices (FR-008, US2 scenario 9).
      await page.reload();
      await expect(stepHeading(page, locale, 3, "agents")).toBeVisible();
      await expect(page.getByRole("checkbox", { name: "alpha", exact: true })).toBeChecked();
      await expect(page.getByRole("checkbox", { name: "beta", exact: true })).toBeChecked();
      await expect(page.getByRole("checkbox", { name: "gamma", exact: true })).not.toBeChecked();
      await expect(row("gamma").getByText(say(locale, "wizard.agents.lead_mark"))).toBeVisible();
      await expect(row("gamma").getByRole("button", { name: say(locale, "wizard.agents.use_as_agent") })).toBeVisible();

      // --- review each agent: the inherited CLAUDE.md is not kept unless ticked (FR-013); a side
      // window that skips permission prompts is refused as the CLI refuses it (FR-012).
      await next(page, locale).click();
      await expect(stepHeading(page, locale, 4, "review")).toBeVisible();
      const alpha = page.locator("section.agent-editor", { has: page.getByRole("heading", { level: 3, name: "alpha" }) });
      // The tree's own CLAUDE.md, above alpha (the host's user-level files may be listed beside it).
      const parentFile = alpha.locator("li.inherited-item", { has: page.locator("code", { hasText: `${stored}/CLAUDE.md` }) });
      const keep = parentFile.getByRole("checkbox", {
        name: `${say(locale, "agent_editor.keep", { kind: say(locale, "inherited_kind.claude_md") })} ${stored}/CLAUDE.md`,
      });
      await expect(keep).toBeVisible();
      await expect(keep).not.toBeChecked();
      await expect(parentFile.getByText(say(locale, "agent_editor.state_excluded"))).toBeVisible();
      await expect(parentFile.getByText(say(locale, "agent_editor.origin_parent", { path: stored }))).toBeVisible();
      await noSidewaysScroll(page); // "From <long path>" and the path box wrap (step 4)
      await pathsLeftToRight(page);
      await alpha.getByLabel(say(locale, "agent_editor.role")).fill("Front end");
      await alpha.getByRole("button", { name: say(locale, "agent_editor.window_add") }).click();
      await alpha.getByLabel(say(locale, "agent_editor.window_name")).fill("dev");
      await alpha.getByLabel(say(locale, "agent_editor.window_command")).fill("claude --dangerously-skip-permissions");
      await expect(alpha.getByText(say(locale, "errors.start_command_bypass"))).toBeVisible();
      await expect(next(page, locale)).toBeDisabled();
      await expect(page.getByText(say(locale, "wizard.fix_agents"))).toBeVisible();
      await settled(page);
      await alpha.getByRole("button", { name: say(locale, "agent_editor.window_remove") }).click();
      await expect(next(page, locale)).toBeEnabled();
      // Nothing secret is ever in the draft this browser keeps.
      const drafts = await storedDrafts(page);
      expect(drafts).toHaveLength(1);
      for (const d of drafts) {
        expect(d).not.toContain(PASSWORD);
        expect(d).not.toContain(secret);
      }

      // --- the lead (US7, T024): Rubban's own folder by default; a folder I choose, picked inside
      // the scan folder, that is also alpha's folder: warned (FR-037), Next waits for an answer;
      // pick another reopens the picker, keep both lets the owner on. Then back to Rubban's own.
      await next(page, locale).click();
      await expect(stepHeading(page, locale, 5, "lead")).toBeVisible();
      await expect(page.getByRole("checkbox", { name: say(locale, "wizard.lead.enabled") })).toBeChecked();
      // Opens with gamma chosen at the agents step, as if picked here: no overlap with any agent.
      await expect(page.getByRole("radio", { name: say(locale, "wizard.lead.where_chosen") })).toBeChecked();
      const at = page.locator("section.wizard-fact", { has: page.getByRole("heading", { level: 3, name: say(locale, "wizard.lead.chosen_at") }) });
      await expect(at.locator("code.path")).toHaveText(`${stored}/gamma`);
      await expect(page.locator(".overlap-note")).toHaveCount(0);
      await expect(next(page, locale)).toBeEnabled();
      const own = page.getByRole("radio", { name: say(locale, "wizard.lead.where_rubban") });
      await own.check();
      await expect(own).toBeChecked();
      await expect(page.getByText(say(locale, "wizard.lead.folder_rubban"))).toBeVisible();
      await page.getByRole("radio", { name: say(locale, "wizard.lead.where_chosen") }).check();
      const leadPick = page.locator(".wizard-step li.scan-folder");
      await leadPick.getByRole("button", { name: say(locale, "wizard.folders.browse") }).click();
      await leadPick.locator(".folder-picker").getByRole("button", { name: "alpha" }).click();
      await leadPick.locator(".folder-picker").getByRole("button", { name: say(locale, "wizard.lead.use_folder") }).click();
      const warning = page.locator(".overlap-note");
      await expect(warning).toContainText(say(locale, "overlap.kind.same", { agent: "alpha" }));
      await expect(warning.getByText(say(locale, "overlap.same_means"))).toBeVisible();
      await expect(next(page, locale)).toBeDisabled();
      await settled(page);
      await warning.getByRole("button", { name: say(locale, "overlap.pick_another") }).click();
      await expect(page.locator(".wizard-step li.scan-folder").first()).toBeVisible();
      await page.getByRole("button", { name: say(locale, "action.cancel") }).last().click();
      await page.locator(".overlap-note").getByRole("button", { name: say(locale, "overlap.keep_both") }).click();
      await expect(page.locator(".overlap-note")).toHaveCount(0);
      await expect(next(page, locale)).toBeEnabled();
      await own.check();
      await expect(own).toBeChecked();

      // --- the project: suggested from the agents (FR-010a), then named.
      await next(page, locale).click();
      await expect(stepHeading(page, locale, 6, "project")).toBeVisible();
      const nameBox = page.getByLabel(say(locale, "wizard.project.name"));
      await expect(nameBox).toHaveValue("code");
      // The project folder: each choice whole (the folders differ at their end), the suggestion chosen.
      const roots = page.getByRole("group", { name: say(locale, "wizard.project.root") });
      await expect(roots.getByRole("radio", { name: stored, exact: true })).toBeChecked();
      const prefixBox = page.getByLabel(say(locale, "wizard.project.prefix"));
      await expect(prefixBox).toHaveValue("CO");
      await nameBox.fill("api");
      await expect(page.getByText(say(locale, "errors.project_name_reserved"))).toBeVisible();
      await expect(next(page, locale)).toBeDisabled();
      await nameBox.fill(name);
      await expect(prefixBox).toHaveValue(locale === "en" ? "WE" : "WA");
      await expect(page.getByLabel(say(locale, "settings_project.folder_limit"))).toHaveValue("3");
      // A checkbox beside a label of several lines sits on the label's first line.
      const rc = page.locator("label.filter-toggle", { has: page.getByRole("checkbox", { name: say(locale, "settings_project.remote_control_label") }) });
      const offset = await rc.evaluate((label) => {
        const box = label.querySelector("input")?.getBoundingClientRect();
        const text = label.querySelector("span");
        if (!box || !text) return null;
        const range = document.createRange();
        range.selectNodeContents(text);
        const first = range.getClientRects()[0];
        return first ? Math.abs(box.top + box.height / 2 - (first.top + first.height / 2)) : null;
      });
      expect(offset).not.toBeNull();
      expect(offset ?? 99).toBeLessThanOrEqual(3);
      await settled(page);
      await stripAndColumn(page);

      // --- create: the summary, then the file (FR-009).
      await next(page, locale).click();
      await expect(stepHeading(page, locale, 7, "create")).toBeVisible();
      await expect(page.locator(".wizard-agent-summary > li")).toHaveCount(2);
      await settled(page);
      await pathsLeftToRight(page);
      await stripAndColumn(page);
      await page.getByRole("button", { name: say(locale, "wizard.create.go") }).click();
      await expect(page.getByRole("heading", { level: 2, name: say(locale, "wizard.done.title", { name }) })).toBeVisible();
      await expect(page.getByRole("button", { name: say(locale, "wizard.done.start") })).toBeVisible(); // start now, or later
      await settled(page);
      expect(await storedDrafts(page)).toEqual([]); // the draft goes once the project exists
      const projects = ((await (await page.request.get(`${base}/api/v1/projects`)).json()) as { projects: { project: string; state: string }[] }).projects;
      expect(projects).toEqual([expect.objectContaining({ project: name, state: "stopped" })]);
      const detail = (await (await page.request.get(`${base}/api/v1/projects/${name}`)).json()) as { members: { name: string; role: string }[] };
      expect(detail.members.map((m) => [m.name, m.role])).toEqual([
        ["alpha", "Front end"],
        ["beta", ""],
      ]);
      await page.getByRole("link", { name: say(locale, "sidebar.overview") }).last().click();
      await expect(page.locator("li.project-card .status")).toContainText(say(locale, "home.state.stopped"));

      // --- the used link: refused, says how to get a new one, creates nothing (US2 scenario 2).
      const other = await browser.newContext({ locale, viewport: page.viewportSize() });
      const again = await other.newPage();
      await again.goto(link);
      expect(again.url()).toBe(`${base}/-/setup`);
      await again.getByLabel(say(locale, "auth.username")).fill("second");
      await again.getByLabel(say(locale, "auth.password"), { exact: true }).fill(PASSWORD);
      await again.getByLabel(say(locale, "auth.confirm_password"), { exact: true }).fill(PASSWORD);
      await again.getByRole("button", { name: say(locale, "setup.create") }).click();
      const refusal = again.getByRole("alert");
      const [before] = say(locale, "errors.setup_invalid", { command: "\u0000" }).split(iso("\u0000"));
      await expect(refusal).toContainText((before ?? "").trim());
      await expect(refusal.locator("code bdi[dir=ltr]")).toHaveText("rub up"); // a command: an LTR island
      await expect(refusal.getByRole("link", { name: say(locale, "auth.sign_in") })).toBeVisible(); // or sign in
      await expect(again.getByLabel(say(locale, "auth.password"), { exact: true })).toHaveCount(0); // no form to try again
      await noOverflow(again);
      await axeClean(again);
      // Opened without its secret, the page says the same at once.
      await again.goto(`${base}/-/setup`);
      await expect(again.getByRole("alert").locator("code bdi[dir=ltr]")).toHaveText("rub up");
      await other.close();
      const users = (await (await page.request.get(`${base}/api/v1/users`)).json()) as { users: { username: string }[] };
      expect(users.users.map((u) => u.username)).toEqual(["owner"]);
      expect(errors).toEqual([]);
    });
  });
}
