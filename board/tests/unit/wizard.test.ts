// 012 US2 (T019): the setup wizard's rules. Suggestions are the CLI's (rub init: slugify,
// unique_names, derive_prefix) and FR-010a's root; validation says the CLI's codes; the draft
// kept on this device (FR-008) never holds a password or the setup link's secret, survives a
// reload, and is per user. The fragment of the setup link leaves the address at once.
/// <reference types="node" />
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";

import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import i18next, { type i18n as I18n } from "i18next";
import { createElement as h } from "react";
import { I18nextProvider, initReactI18next } from "react-i18next";
import { afterEach, beforeAll, beforeEach, describe, expect, test, vi } from "vitest";

import { api, ApiError, type Candidate, type ProjectSummary, type ScanResult, type ServerView } from "../../src/api";
import { AgentEditor } from "../../src/app/AgentEditor";
import { LiveContext, type Live } from "../../src/app/live";
import { parse, href } from "../../src/app/router";
import { folderMark, PURGE_KINDS, purgeLines, typedMatches } from "../../src/app/dangerRules";
import {
  ACCESS_MODES,
  ADDRESS_GROUPS,
  blockWarning,
  hostFor,
  hostPort,
  LISTEN_CHOICES,
  listenChoice,
  parsePort,
  savedAddresses,
  PEER_FLAGS,
  PEER_OUTCOMES,
  peerFlags,
  restartedSince,
  SERVER_ERROR_CODES,
} from "../../src/app/serverRules";
import { Setup } from "../../src/app/Setup";
import { setupErrorText } from "../../src/app/setupErrors";
import { setupSecret, takeSetupSecret, forgetSetupSecret } from "../../src/app/setupSecret";
import { ENTRIES_SHOWN, ScanSummary, Wizard } from "../../src/app/Wizard";
import {
  agentProblems,
  clearDraft,
  COUNTED_CODES,
  derivePrefix,
  draftKey,
  dropFolder,
  emptyDraft,
  fromStored,
  KEY_VALUES,
  loadDraft,
  mergeFound,
  onlyInside,
  passwordsMatch,
  projectProblems,
  REFUSAL_CODES,
  requestBody,
  rootChoices,
  routeRefusal,
  saveDraft,
  slugify,
  stepOk,
  suggestRoot,
  tick,
  toStored,
  UNSAFE_REASONS,
  uniqueName,
  untick,
  windowProblem,
  type WizardDraft,
} from "../../src/app/wizardRules";
import { INTERPOLATION } from "../../src/i18n";
import { changesOf, draftOf, liveRefusal, needs, optionChanges, optionsOf } from "../../src/app/agentsRules";
import {
  agentHere,
  dropForLead,
  isLeadFolder,
  keepBoth,
  leadHere,
  keptAtLeadStep,
  leadOverlaps,
  overlapKind,
  unresolvedLeadOverlaps,
  withLeadFolder,
} from "../../src/app/wizardRules";
import type { AgentSettings } from "../../src/api";

const cand = (path: string, name: string, extra: Partial<Candidate> = {}): Candidate => ({
  path,
  name,
  signals: ["git"],
  depth: 1,
  seen_before: false,
  ...extra,
});

/** A Storage held in memory, so each test starts empty and can be made to refuse. */
function memory(refuse = false): Storage {
  const m = new Map<string, string>();
  return {
    get length() {
      return m.size;
    },
    clear: () => m.clear(),
    getItem: (k) => {
      if (refuse) throw new Error("denied");
      return m.get(k) ?? null;
    },
    key: (i) => [...m.keys()][i] ?? null,
    removeItem: (k) => {
      if (refuse) throw new Error("denied");
      m.delete(k);
    },
    setItem: (k, v) => {
      if (refuse) throw new Error("denied");
      m.set(k, v);
    },
  };
}

describe("suggestions (rub init's, FR-010a)", () => {
  test("names: slugify as candidates.slugify", () => {
    expect(slugify("My Web_App")).toBe("my-web-app");
    expect(slugify("--Api--")).toBe("api");
    expect(slugify("")).toBe("member");
    expect(slugify("x".repeat(40))).toHaveLength(32);
    expect(slugify(`${"a".repeat(31)}-b`)).toBe("a".repeat(31)); // trimmed, then no trailing dash
  });

  test("names stay unique and never reserved (unique_names)", () => {
    expect(uniqueName("api", [])).toBe("api");
    expect(uniqueName("api", ["api"])).toBe("api-2");
    expect(uniqueName("api", ["api", "api-2"])).toBe("api-3");
    expect(uniqueName("lead", [])).toBe("lead-2");
    expect(uniqueName("all", [])).toBe("all-2");
    expect(uniqueName("x".repeat(32), ["x".repeat(32)])).toBe(`${"x".repeat(30)}-2`);
  });

  test("prefix: derive_prefix", () => {
    expect(derivePrefix("my-web-app")).toBe("MWA");
    expect(derivePrefix("rubban")).toBe("RU");
    expect(derivePrefix("a-b-c-d-e")).toBe("AB"); // five words: first two letters
    expect(derivePrefix("123")).toBe("T");
    expect(derivePrefix("2-fast")).toBe("FA"); // one word with letters
  });

  test("root: the nearest folder holding every chosen agent", () => {
    expect(suggestRoot([])).toBeNull();
    expect(suggestRoot(["/t/code/a"])).toBe("/t/code/a");
    expect(suggestRoot(["/t/code/a", "/t/code/b"])).toBe("/t/code");
    expect(suggestRoot(["/t/code/a/x", "/t/code/ab"])).toBe("/t/code"); // by parts, not characters
    expect(suggestRoot(["/t/code", "/t/code/a"])).toBe("/t/code");
  });

  test("root choices: the suggestion and the folders above it, within the scan folder", () => {
    expect(rootChoices("/t/code/sub", ["/t/code"])).toEqual(["/t/code/sub", "/t/code"]);
    expect(rootChoices("/t/code/sub", ["/t", "/t/code"])).toEqual(["/t/code/sub", "/t/code", "/t"]);
    expect(rootChoices("/elsewhere", ["/t/code"])).toEqual(["/elsewhere"]);
    expect(rootChoices("/t/codex", ["/t/code"])).toEqual(["/t/codex"]); // not inside by prefix
    expect(rootChoices(null, ["/t"])).toEqual([]);
  });

  test("ticking suggests a unique name, keeps no inherited file, and the project follows", () => {
    let d = emptyDraft();
    d = tick(d, cand("/t/code/a", "api"));
    d = tick(d, cand("/t/code/b", "api", { signals: ["git", "claude_md"], seen_before: true }));
    expect(d.agents.map((a) => a.name)).toEqual(["api", "api-2"]);
    expect(d.agents.every((a) => a.inherit.length === 0 && a.role === "" && a.start_commands.length === 0)).toBe(true);
    expect(d.agents[1]?.detected).toEqual(["git", "claude_md"]);
    expect(d.project).toMatchObject({ root: "/t/code", name: "code", prefix: "CO" });
    expect(tick(d, cand("/t/code/a", "api"))).toBe(d); // ticked once
    d = untick(d, "/t/code/b");
    expect(d.project).toMatchObject({ root: "/t/code/a", name: "a", prefix: "A" });
    // A field the owner set stays as set.
    d = { ...d, project: { ...d.project, name: "mine", name_set: true } };
    d = tick(d, cand("/t/code/c", "web"));
    expect(d.project).toMatchObject({ root: "/t/code", name: "mine", prefix: "MI" });
  });

  test("a rescan's view of a folder replaces the earlier one", () => {
    const a1 = cand("/t/a", "a");
    const a2 = cand("/t/a", "a", { seen_before: true });
    expect(mergeFound([a1, cand("/t/b", "b")], [a2])).toEqual([cand("/t/b", "b"), a2]);
  });
});

describe("validation says the CLI's codes (FR-012)", () => {
  test("agent names", () => {
    const a = tick(emptyDraft(), cand("/t/a", "a")).agents[0];
    if (!a) throw new Error("no agent");
    expect(agentProblems({ ...a, name: "Bad Name" }, []).name).toBe("string_pattern_mismatch");
    expect(agentProblems({ ...a, name: "-x" }, []).name).toBe("string_pattern_mismatch");
    expect(agentProblems({ ...a, name: "lead" }, []).name).toBe("member_name_reserved");
    expect(agentProblems({ ...a, name: "web" }, ["web"]).name).toBe("member_names_not_unique");
    expect(agentProblems({ ...a, role: "r".repeat(501) }, []).role).toBe("string_too_long");
    expect(agentProblems({ ...a, role: "r".repeat(500) }, []).role).toBeNull();
  });

  test("side windows, including the permission-bypass refusal", () => {
    expect(windowProblem({ name: "dev", command: "npm run dev" }, [])).toBeNull();
    expect(windowProblem({ name: "1", command: "x" }, [])).toBe("string_pattern_mismatch");
    expect(windowProblem({ name: "wt-x", command: "x" }, [])).toBe("start_command_name_reserved");
    expect(windowProblem({ name: "claude", command: "x" }, [])).toBe("start_command_names_not_unique");
    expect(windowProblem({ name: "dev", command: "x" }, [{ name: "dev", command: "y" }])).toBe("start_command_names_not_unique");
    expect(windowProblem({ name: "dev", command: "" }, [])).toBe("string_too_short");
    for (const cmd of ["claude --dangerously-skip-permissions", "claude --permission-mode bypassPermissions", "claude --dangerously-'skip'-permissions", 'x "bypass_permissions"'])
      expect(windowProblem({ name: "dev", command: cmd }, [])).toBe("start_command_bypass");
  });

  test("project fields, and a project needs an agent or its lead", () => {
    const p = emptyDraft().project;
    expect(projectProblems({ ...p, name: "api", root: "/t" }).name).toBe("project_name_reserved");
    expect(projectProblems({ ...p, name: "Bad", root: "/t" }).name).toBe("string_pattern_mismatch");
    expect(projectProblems({ ...p, name: "ok", root: "/t", prefix: "TOOLONGX" }).prefix).toBe("ticket_prefix_invalid");
    expect(projectProblems({ ...p, name: "ok", root: "/t", prefix: "" }).prefix).toBeNull();
    expect(projectProblems({ ...p, name: "ok", root: "/t", folder_limit: 9 }).folder_limit).toBe("out_of_range");
    expect(projectProblems({ ...p, name: "ok", root: "" }).root).toBe("path_not_absolute");
    const leadOnly: WizardDraft = { ...emptyDraft(), project: { ...p, name: "ok", root: "/t" } };
    expect(stepOk(leadOnly, "create")).toBe(true);
    expect(stepOk({ ...leadOnly, project: { ...leadOnly.project, lead_enabled: false } }, "create")).toBe(false);
  });

  test("the request is the contract's, with confirmed overlaps sent back as given", () => {
    let d = tick(emptyDraft(), cand("/t/code/a", "a"));
    d = { ...d, agents: d.agents.map((a) => ({ ...a, model: "  ", start_commands: [{ name: "dev", command: "npm run dev" }] })) };
    const body = requestBody(d, [{ subject: "a", subject_path: "/t/code/a", project: "p", agent: "lead", path: "/t", kind: "inside" }]);
    expect(body).toEqual({
      name: "a",
      root: "/t/code/a",
      prefix: "A",
      lead: { enabled: true, overlap_confirmed: [{ subject: "a", subject_path: "/t/code/a", project: "p", agent: "lead", path: "/t" }] },
      members: [{ name: "a", path: "/t/code/a", role: "", model: null, start_commands: [{ name: "dev", command: "npm run dev" }], inherit: [], detected: ["git"] }],
      tickets: { folder_limit: 3, lead_may_add_agents: null },
      remote_control: false,
    });
    expect(requestBody(d).lead).toEqual({ enabled: true });
  });
});

describe("the draft on this device (FR-008)", () => {
  const SECRET = "s3cr3t-setup-link-fragment-value";
  const PASSWORD = "correct-horse-battery";

  test("never holds a password or the setup secret, whatever reached the object", () => {
    const d = tick(emptyDraft(), cand("/t/a", "a"));
    // Planted: fields that must never be written, at every level of the draft.
    const poisoned = {
      ...d,
      password: PASSWORD,
      secret: SECRET,
      username: "owner",
      project: { ...d.project, password: PASSWORD, secret: SECRET },
      agents: d.agents.map((a) => ({ ...a, password: PASSWORD, link: `/-/setup#${SECRET}` })),
      found: d.found.map((c) => ({ ...c, secret: SECRET })),
    } as unknown as WizardDraft;
    const stored = toStored(poisoned);
    expect(stored).not.toContain(PASSWORD);
    expect(stored).not.toContain(SECRET);
    expect(stored).not.toMatch(/password|secret|username|setup/);
    const storage = memory();
    saveDraft("u1", poisoned, storage);
    for (let i = 0; i < storage.length; i++) {
      const value = storage.getItem(storage.key(i) ?? "") ?? "";
      expect(value).not.toContain(PASSWORD);
      expect(value).not.toContain(SECRET);
    }
  });

  test("resumes after a reload where the owner was, with their choices", () => {
    const storage = memory();
    let d = tick(emptyDraft(), cand("/t/code/a", "a"));
    d = tick(d, cand("/t/code/b", "b"));
    d = { ...d, step: "review", agents: d.agents.map((a) => ({ ...a, role: "front end", inherit: ["/t/code/CLAUDE.md"] })) };
    saveDraft("u1", d, storage);
    const back = loadDraft("u1", storage);
    expect(back).toEqual(d);
    expect(back?.step).toBe("review");
  });

  test("is kept per user, and cleared after Create", () => {
    const storage = memory();
    saveDraft("u1", { ...emptyDraft(), step: "agents" }, storage);
    expect(loadDraft("u2", storage)).toBeNull();
    expect(storage.getItem(draftKey("u1"))).not.toBeNull();
    clearDraft("u1", storage);
    expect(loadDraft("u1", storage)).toBeNull();
  });

  test("a damaged or foreign draft is no draft, and a refusing browser is no crash", () => {
    expect(fromStored("{not json")).toBeNull();
    expect(fromStored(JSON.stringify({ v: 2, step: "create" }))).toBeNull();
    expect(fromStored(JSON.stringify({ v: 1, step: "nowhere" }))?.step).toBe("readiness");
    const refusing = memory(true);
    expect(() => saveDraft("u1", emptyDraft(), refusing)).not.toThrow();
    expect(loadDraft("u1", refusing)).toBeNull();
    expect(() => clearDraft("u1", refusing)).not.toThrow();
  });
});

describe("the owner's password, typed twice (FR-007)", () => {
  it("matches only when exactly the same", () => {
    expect(passwordsMatch("correct horse battery", "correct horse battery")).toBe(true);
    expect(passwordsMatch("correct horse battery", "correct horse batter")).toBe(false);
    expect(passwordsMatch("correct horse battery", "correct horse battery ")).toBe(false); // never trimmed
    expect(passwordsMatch("Secret-password-1", "secret-password-1")).toBe(false);
  });
});

describe("the setup link's address (research R12)", () => {
  beforeEach(() => {
    forgetSetupSecret();
    window.history.replaceState(null, "", "/");
  });

  test("/-/setup is its own place, before any other", () => {
    expect(parse("/-/setup")).toEqual({ name: "setup" });
    expect(parse("/-/setup/")).toEqual({ name: "setup" });
    expect(href({ name: "setup" })).toBe("/-/setup");
    expect(parse("/-/setupx").name).toBe("home");
  });

  test("the secret is read once and leaves the address at once", () => {
    window.history.replaceState(null, "", `/-/setup#${SECRET_IN_LINK}`);
    takeSetupSecret();
    expect(setupSecret()).toBe(SECRET_IN_LINK);
    expect(window.location.hash).toBe("");
    expect(window.location.href).not.toContain(SECRET_IN_LINK);
    expect(window.location.pathname).toBe("/-/setup");
    forgetSetupSecret();
    expect(setupSecret()).toBeNull();
  });

  test("a fragment anywhere else is left alone", () => {
    window.history.replaceState(null, "", "/harbour#/old");
    takeSetupSecret();
    expect(setupSecret()).toBeNull();
    expect(window.location.hash).toBe("#/old");
  });
});

const SECRET_IN_LINK = "AbC-123_xyz";

// --- review fixes of Phase 4 (each fails on the behaviour it replaced) ---------------------------

/** The catalogue the board ships (i18n/), or a scratch copy asked for on purpose, as the
 *  end-to-end tests allow it (RUBBAN_I18N_DIR with RUBBAN_I18N_ALLOW_EXTERNAL=1). */
const CATALOGUES =
  process.env.RUBBAN_I18N_DIR && process.env.RUBBAN_I18N_ALLOW_EXTERNAL === "1" ? process.env.RUBBAN_I18N_DIR : join(process.cwd(), "..", "i18n");
const LOCALES = readdirSync(CATALOGUES).filter((d) => !d.startsWith("_") && statSync(join(CATALOGUES, d)).isDirectory());
const catalogue = (code: string) => JSON.parse(readFileSync(join(CATALOGUES, code, "board.json"), "utf-8")) as object;

async function i18nFor(lng: string, code = "en"): Promise<I18n> {
  const inst = i18next.createInstance();
  await inst.use(initReactI18next).init({
    lng,
    fallbackLng: false,
    resources: { [lng]: { board: catalogue(code) } },
    defaultNS: "board",
    interpolation: INTERPOLATION,
  });
  return inst;
}
let en: I18n;
beforeAll(async () => {
  en = await i18nFor("en");
  await i18next.use(initReactI18next).init({ lng: "en", resources: { en: { board: catalogue("en") } }, defaultNS: "board", interpolation: INTERPOLATION });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  localStorage.clear();
});

describe("every catalogue key built at runtime exists, in every locale (XI)", () => {
  test.each(LOCALES)("%s: the wizard's key families and refusal codes", async (code) => {
    const inst = await i18nFor(code, code);
    const missing: string[] = [];
    const has = (key: string, count?: number) => {
      // Every plural form the locale has (Arabic has six), not only the one English uses.
      const counts = count === undefined ? [undefined] : [0, 1, 2, 3, 11, 100];
      for (const n of counts) if (!inst.exists(key, n === undefined ? {} : { count: n })) missing.push(n === undefined ? key : `${key} (count ${n})`);
    };
    for (const [family, values] of Object.entries(KEY_VALUES)) for (const v of values) has(`${family}.${v}`);
    for (const c of REFUSAL_CODES) has(`errors.${c}`);
    for (const c of COUNTED_CODES) has(`errors.${c}`, 1);
    for (const r of UNSAFE_REASONS) has(`errors.unsafe_location_reason.${r}`);
    // Chosen in code (a ternary's second branch, a notice built after a refusal): no literal scan
    // of t("…") calls reaches them all.
    for (const k of ["wizard.scan.show_entries", "wizard.scan.hide_entries", "wizard.create.outside_scan_folders", "wizard.create.path_changed_agent", "wizard.review.refused"]) has(k);
    for (const k of ["wizard.scan.found", "wizard.scan.entries_count", "wizard.agents.dropped", "wizard.agents.chosen", "wizard.folders.found_total"]) has(k, 1);
    expect(missing).toEqual([]);
  });

  test("the check itself fails on a key that is not there", async () => {
    const inst = await i18nFor("en");
    expect(inst.exists("wizard.readiness.mode.no_such_mode")).toBe(false);
    expect(inst.exists("errors.unsafe_location_reason.no_such_reason")).toBe(false);
  });
});

describe("no two source files differ only in case (W5: a case-insensitive disk finds the wrong one)", () => {
  const names = (dir: string): string[] =>
    readdirSync(dir).flatMap((n) => (statSync(join(dir, n)).isDirectory() ? names(join(dir, n)) : [join(dir, n)]));
  const pairs = (files: string[]) => {
    const seen = new Map<string, string>();
    const out: string[] = [];
    for (const f of files) {
      const k = f.replace(/\.(tsx?|mjs|js|css)$/, "").toLowerCase(); // an import names neither case nor extension
      const other = seen.get(k);
      if (other) out.push(`${other} ~ ${f}`);
      else seen.set(k, f);
    }
    return out;
  };
  test("board/src, board/tests and board/scripts", () => {
    const root = process.cwd();
    const files = ["src", "tests", "scripts"].flatMap((d) => names(join(root, d))).map((f) => relative(root, f));
    expect(pairs(files)).toEqual([]);
  });
  test("the check finds a planted pair", () => {
    expect(pairs(["src/app/wizard.ts", "src/app/Wizard.tsx"])).toHaveLength(1);
  });
});

/** A draft with agents a (in /t/code/a) and b (in /t/code/b), at a step. */
function twoAgents(step: WizardDraft["step"] = "create"): WizardDraft {
  let d = emptyDraft();
  d = { ...d, found: [cand("/t/code/a", "a"), cand("/t/code/b", "b"), cand("/u/c", "c")] };
  d = tick(d, cand("/t/code/a", "a"));
  d = tick(d, cand("/t/code/b", "b"));
  return { ...d, step };
}

describe("a scan folder removed takes what is inside it (E2)", () => {
  test("candidates and agents only in it leave the draft; one still inside another folder stays", () => {
    const d = twoAgents("folders");
    const r = onlyInside(d, ["/u"]);
    expect(r.dropped.map((a) => a.name)).toEqual(["a", "b"]);
    expect(r.draft.agents).toEqual([]);
    expect(r.draft.found.map((c) => c.path)).toEqual(["/u/c"]);
    expect(r.draft.project.root).toBe(""); // the suggestion follows the agents
    // Nested scan folders: removing /t/code keeps what /t still holds.
    expect(onlyInside(d, ["/t", "/u"]).draft).toBe(d);
    expect(onlyInside(d, ["/t/code/a", "/u"]).draft.agents.map((a) => a.name)).toEqual(["a"]);
    expect(onlyInside(d, ["/t/cod"]).dropped).toHaveLength(2); // by path parts, never by prefix
  });

  test("an agent whose folder is gone is unticked and no longer offered (W3)", () => {
    const d = dropFolder(twoAgents(), "/t/code/b");
    expect(d.agents.map((a) => a.name)).toEqual(["a"]);
    expect(d.found.map((c) => c.path)).not.toContain("/t/code/b");
  });
});

describe("where a refusal of Create sends the owner (E2, W2, W3)", () => {
  const d = twoAgents();
  test("an agent's validation refusal names the agent and its field", () => {
    expect(routeRefusal("member_name_reserved", { loc: "members.1.name", member: "b" }, d)).toEqual({ to: "review", agent: d.agents[1], field: "name" });
    expect(routeRefusal("string_too_long", { loc: "members.0.role" }, d)).toEqual({ to: "review", agent: d.agents[0], field: "role" });
    // The name as sent wins over the index (the list may have changed since).
    expect(routeRefusal("string_pattern_mismatch", { loc: "members.0.start_commands.0.name", member: "b" }, d)).toEqual({
      to: "review",
      agent: d.agents[1],
      field: "start_commands",
    });
    expect(routeRefusal("member_names_not_unique", {}, d)).toEqual({ to: "review", agent: null, field: null });
  });
  test("a project field, by code or by loc", () => {
    expect(routeRefusal("name_taken", { name: "code" }, d)).toEqual({ to: "project", field: "name" });
    expect(routeRefusal("prefix_taken", {}, d)).toEqual({ to: "project", field: "prefix" });
    expect(routeRefusal("string_pattern_mismatch", { loc: "name" }, d)).toEqual({ to: "project", field: "name" });
    expect(routeRefusal("ticket_prefix_invalid", { loc: "tickets.prefix" }, d)).toEqual({ to: "project", field: "prefix" });
  });
  test("path_changed: the root at its field; an agent's folder unticks it on the agents step", () => {
    expect(routeRefusal("path_changed", { path: d.project.root }, d)).toEqual({ to: "project", field: "root" });
    expect(routeRefusal("path_changed", { path: "/t/code/b", member: "b" }, d)).toEqual({ to: "agents", why: "gone", agent: d.agents[1], path: "/t/code/b" });
    expect(routeRefusal("path_changed", { path: "/t/code/a" }, d)).toMatchObject({ to: "agents", why: "gone", agent: d.agents[0] });
    expect(routeRefusal("path_changed", { path: "/elsewhere" }, d)).toEqual({ to: "here" });
  });
  test("outside_scan_folders goes to the agents step; anything else stays on Create", () => {
    expect(routeRefusal("outside_scan_folders", {}, d)).toEqual({ to: "agents", why: "outside" });
    expect(routeRefusal("resetting", {}, d)).toEqual({ to: "here" });
  });
});

describe("project name collisions show at the field (review: step 6)", () => {
  test("a name a visible project has is refused before Create", () => {
    const p = { ...emptyDraft().project, name: "alpha", root: "/t" };
    expect(projectProblems(p, ["alpha"]).name).toBe("name_taken");
    expect(projectProblems(p, ["beta"]).name).toBeNull();
    expect(stepOk({ ...emptyDraft(), project: p }, "project", ["alpha"])).toBe(false);
  });
});

describe("unsafe_location says its reason", () => {
  test("each known reason its own sentence; an unknown one the general sentence", () => {
    const t = en.t.bind(en) as unknown as (k: string, o?: Record<string, unknown>) => string;
    const text = setupErrorText(t, new ApiError(409, "unsafe_location", { reason: "wrong_owner", path: "/x" }));
    expect(text).toBe(en.t("errors.unsafe_location_reason.wrong_owner", { path: "/x" }));
    expect(text).not.toBe(en.t("errors.unsafe_location", { path: "/x" }));
    expect(setupErrorText(t, new ApiError(409, "unsafe_location", { reason: "new_reason", path: "/x" }))).toBe(en.t("errors.unsafe_location", { path: "/x" }));
  });
});

// --- the components (rendered with the real catalogue) ----------------------------------------

const live = (projects: ProjectSummary[] = []): Live =>
  ({
    cards: [],
    workspace: null,
    threads: {},
    online: true,
    elapsed: () => 0,
    summaryAge: () => 0,
    drafts: new Map(),
    setDraft: () => undefined,
    threadMeta: {},
    revision: 0,
    serviceNow: () => new Date(),
    projects,
    spacesRevision: null,
    project: null,
    view: () => undefined,
    changed: null,
    summaryRevision: 0,
    plan: null,
    ticket: null,
  }) as unknown as Live;

function wizardAt(draft: WizardDraft, inst: I18n = en) {
  saveDraft("owner", draft);
  return render(h(I18nextProvider, { i18n: inst }, h(LiveContext.Provider, { value: live() }, h(Wizard, { user: "owner" }))));
}

describe("the wizard after Create is refused", () => {
  beforeEach(() => {
    vi.spyOn(api, "scanFolders").mockResolvedValue([{ path: "/t" }]);
    vi.spyOn(api, "inherited").mockResolvedValue([]);
  });

  test("an agent's refusal names it on the review step and focuses its field (W2)", async () => {
    vi.spyOn(api, "createProject").mockRejectedValue(new ApiError(400, "member_name_reserved", { loc: "members.1.name", member: "b" }));
    wizardAt(twoAgents());
    fireEvent.click(await screen.findByRole("button", { name: en.t("wizard.create.go") }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain(en.t("wizard.review.refused", { agent: "b" }));
    expect(alert.textContent).toContain(en.t("errors.member_name_reserved"));
    const b = screen.getByRole("region", { name: "b" });
    await waitFor(() => expect(document.activeElement).toBe(within(b).getByLabelText(en.t("agent_editor.name"))));
  });

  test("an agent's folder gone: unticked, on the agents step, named (W3)", async () => {
    vi.spyOn(api, "createProject").mockRejectedValue(new ApiError(409, "path_changed", { path: "/t/code/b", member: "b" }));
    wizardAt(twoAgents());
    fireEvent.click(await screen.findByRole("button", { name: en.t("wizard.create.go") }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain(en.t("wizard.create.path_changed_agent", { agent: "b", path: "/t/code/b" }));
    expect(screen.getByRole("heading", { level: 2 }).textContent).toContain(en.t("wizard.step.agents"));
    expect(screen.queryByRole("checkbox", { name: "b" })).toBeNull(); // no longer offered
    expect(screen.getByRole("checkbox", { name: "a" })).toHaveProperty("checked", true);
  });

  test("outside the scan folders: back to the agents step, and agents outside them dropped (E2)", async () => {
    vi.spyOn(api, "createProject").mockRejectedValue(new ApiError(403, "outside_scan_folders"));
    const folders = vi.spyOn(api, "scanFolders").mockResolvedValueOnce([{ path: "/t" }]).mockResolvedValue([{ path: "/t/code/a" }]);
    wizardAt(twoAgents());
    fireEvent.click(await screen.findByRole("button", { name: en.t("wizard.create.go") }));
    expect((await screen.findByRole("alert")).textContent).toContain(en.t("wizard.create.outside_scan_folders"));
    await waitFor(() => expect(folders).toHaveBeenCalledTimes(2));
    expect(await screen.findByText(en.t("wizard.agents.dropped", { count: 1 }))).toBeTruthy();
    expect(screen.queryByRole("checkbox", { name: "b" })).toBeNull();
  });
});

describe("the wizard and the scan folders (E2)", () => {
  test("a reloaded draft holding a folder that is no longer a scan folder drops its agents", async () => {
    vi.spyOn(api, "scanFolders").mockResolvedValue([{ path: "/u" }]);
    wizardAt(twoAgents("agents"));
    expect(await screen.findByText(en.t("wizard.agents.dropped", { count: 2 }))).toBeTruthy();
    expect(screen.queryByRole("checkbox", { name: "a" })).toBeNull();
    expect(screen.getByRole("checkbox", { name: "c" })).toHaveProperty("checked", false);
    await waitFor(() => expect(loadDraft("owner")?.agents).toEqual([]));
  });

  test("removing a scan folder unticks the agents inside it", async () => {
    const list = vi.spyOn(api, "scanFolders").mockResolvedValue([{ path: "/t" }, { path: "/u" }]);
    vi.spyOn(api, "removeScanFolder").mockImplementation(async () => {
      list.mockResolvedValue([{ path: "/u" }]);
      return {};
    });
    wizardAt(twoAgents("folders"));
    const t = await screen.findByRole("listitem", { name: (_, el) => el.querySelector("code")?.textContent === "/t" });
    fireEvent.click(within(t).getByRole("button", { name: en.t("wizard.folders.remove") }));
    fireEvent.click(within(t).getByRole("button", { name: en.t("wizard.folders.remove") }));
    expect(await screen.findByText(en.t("wizard.agents.dropped", { count: 2 }))).toBeTruthy();
    await waitFor(() => expect(loadDraft("owner")?.agents).toEqual([]));
    expect(loadDraft("owner")?.found.map((c) => c.path)).toEqual(["/u/c"]);
  });
});

describe("numbers in sentences are in the reader's digits (W6)", () => {
  test("the step heading and a side window's name", async () => {
    vi.spyOn(api, "scanFolders").mockResolvedValue([{ path: "/t" }]);
    vi.spyOn(api, "inherited").mockResolvedValue([]);
    // A locale whose digits are not Latin (from locale data, never a check of the code).
    const lng = "ar-EG";
    const digits = (n: number) => new Intl.NumberFormat(lng).format(n);
    expect(digits(4)).not.toBe("4");
    const inst = await i18nFor(lng);
    const d = twoAgents("review");
    wizardAt({ ...d, agents: d.agents.map((a) => ({ ...a, start_commands: [{ name: "dev", command: "npm run dev" }] })) }, inst);
    const heading = await screen.findByRole("heading", { level: 2 });
    expect(heading.textContent).toBe(inst.t("wizard.progress", { n: digits(4), count: digits(7), step: inst.t("wizard.step.review") }));
    expect(screen.getAllByRole("group", { name: inst.t("agent_editor.window_label", { n: digits(1) }) })).toHaveLength(2);
  });
});

describe("a long list of unreadable folders is counted, then shown on request", () => {
  const result = (n: number): ScanResult => ({
    folder: "/t",
    status: "complete",
    entries: Array.from({ length: n }, (_, i) => ({ path: `/t/x${i}`, state: "refused" as const })),
    candidates: [],
  });
  test("over the limit: a count and a toggle; at the limit: listed", () => {
    render(h(I18nextProvider, { i18n: en }, h(ScanSummary, { result: result(40) })));
    expect(screen.queryAllByRole("listitem")).toHaveLength(0);
    expect(screen.getByText(en.t("wizard.scan.entries_count", { count: 40 }))).toBeTruthy();
    const toggle = screen.getByRole("button", { name: en.t("wizard.scan.show_entries") });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(toggle);
    expect(screen.getAllByRole("listitem")).toHaveLength(40);
    expect(screen.getByRole("button", { name: en.t("wizard.scan.hide_entries") }).getAttribute("aria-expanded")).toBe("true");
    cleanup();
    render(h(I18nextProvider, { i18n: en }, h(ScanSummary, { result: result(ENTRIES_SHOWN) })));
    expect(screen.getAllByRole("listitem")).toHaveLength(ENTRIES_SHOWN);
    expect(screen.queryByRole("button")).toBeNull();
  });
});

describe("an agent editor takes the focus it is given (W2)", () => {
  test("the refused field, else its heading", () => {
    vi.spyOn(api, "inherited").mockResolvedValue([]);
    const a = tick(emptyDraft(), cand("/t/a", "a")).agents[0];
    if (!a) throw new Error("no agent");
    const editor = (focus: string | null) => h(I18nextProvider, { i18n: en }, h(AgentEditor, { agent: a, otherNames: [], onChange: () => undefined, focus }));
    const { rerender } = render(editor("role"));
    expect(document.activeElement).toBe(screen.getByLabelText(en.t("agent_editor.role")));
    rerender(editor("start_commands"));
    expect(document.activeElement).toBe(screen.getByRole("heading", { level: 3, name: "a" }));
  });
});

describe("the setup page signs in before it moves on (no sign-in form in between)", () => {
  test("onSignedIn is awaited before the address changes", async () => {
    window.history.replaceState(null, "", `/-/setup#${SECRET_IN_LINK}`);
    takeSetupSecret();
    vi.spyOn(api, "setupOwner").mockResolvedValue({ csrf: "c" } as Awaited<ReturnType<typeof api.setupOwner>>);
    const at: string[] = [];
    let release: () => void = () => undefined;
    const signedIn = vi.fn(() => {
      at.push(window.location.pathname);
      return new Promise<void>((done) => (release = done));
    });
    render(h(I18nextProvider, { i18n: en }, h(Setup, { onSignedIn: signedIn })));
    fireEvent.change(screen.getByLabelText(en.t("auth.username")), { target: { value: "owner" } });
    fireEvent.change(screen.getByLabelText(en.t("auth.password")), { target: { value: "a-long-password" } });
    fireEvent.change(screen.getByLabelText(en.t("auth.confirm_password")), { target: { value: "a-long-password" } });
    fireEvent.submit(screen.getByRole("button", { name: en.t("setup.create") }).closest("form") as HTMLFormElement);
    await waitFor(() => expect(signedIn).toHaveBeenCalled());
    expect(api.setupOwner).toHaveBeenCalledWith(SECRET_IN_LINK, "owner", "a-long-password"); // the confirmation is never sent
    expect(at).toEqual(["/-/setup"]); // still the setup page while the board learns who signed in
    expect(window.location.pathname).toBe("/-/setup");
    await act(async () => release());
    expect(window.location.pathname).toBe("/-/new-project");
    forgetSetupSecret();
  });
});


// --- 012 T024 / T029: the lead's folder and the Agents page's rules -----------------------------

describe("012 lead folder and agents", () => {
  const two = () => tick(tick(emptyDraft(), cand("/c/app/web", "web")), cand("/c/app/api", "api"));

  test("an overlap with the lead blocks Next until keep both, drop the agent or another folder; Create sends the folder", () => {
    expect(overlapKind("/c/app-2", "/c/app")).toBeNull(); // by path parts, never by prefix
    const d = { ...withLeadFolder(two(), "/c/app/web"), project: { ...withLeadFolder(two(), "/c/app/web").project, name: "app" } };
    expect(leadOverlaps(d).map((o) => o.kind)).toEqual(["same"]);
    expect(stepOk(d, "lead")).toBe(false);
    expect(stepOk(dropForLead(d, "/c/app/web"), "lead")).toBe(true);
    const kept = keepBoth(d, "/c/app/web");
    expect(unresolvedLeadOverlaps(kept)).toEqual([]);
    expect(requestBody(kept).lead).toEqual({ enabled: true, folder: "/c/app/web", inherit: [] });
    const item = { subject: "lead", subject_path: "/c/app/web", project: "app", agent: "web", path: "/c/app/web" };
    expect(keptAtLeadStep([item], kept)).toBe(true);
    expect(keptAtLeadStep([item, { ...item, project: "other" }], kept)).toBe(false);
    expect(withLeadFolder(kept, "/c/x").project.lead_kept).toEqual([]);
  });

  test("a found folder used as the lead's folder is no agent, survives a reload, and is sent as lead.folder", () => {
    const repo = cand("/c/app", "app");
    // Ticked first, then made the lead's folder: unticked, so "same folder as an agent" never arises.
    let d = leadHere(tick(two(), repo), "/c/app");
    expect(d.agents.map((a) => a.path)).toEqual(["/c/app/web", "/c/app/api"]);
    expect(isLeadFolder(d, "/c/app")).toBe(true);
    expect(leadOverlaps(d).map((o) => o.kind)).toEqual(["around", "around"]); // the agents inside it, still warned
    expect(leadOverlaps(d).some((o) => o.kind === "same")).toBe(false);
    expect(fromStored(toStored(d))).toEqual(d);
    // At most one: another folder moves the lead; ticking the lead's folder makes it an agent instead.
    expect(isLeadFolder(leadHere(d, "/c/app/web"), "/c/app")).toBe(false);
    expect(leadHere(d, "/c/app/web").agents.map((a) => a.path)).toEqual(["/c/app/api"]);
    const back = agentHere(d, repo);
    expect(back.project.lead_folder).toBeNull();
    expect(back.agents.map((a) => a.path)).toContain("/c/app");
    d = keepBoth(keepBoth(d, "/c/app/web"), "/c/app/api");
    const body = requestBody(d);
    expect(body.lead).toEqual({ enabled: true, folder: "/c/app", inherit: [] });
    expect(body.members.map((m) => m.path)).toEqual(["/c/app/web", "/c/app/api"]);
    // Defensive: a draft holding the lead's folder as an agent too, never answered, sends it once.
    const both: WizardDraft = { ...d, agents: [...d.agents, ...tick(emptyDraft(), repo).agents] };
    expect(requestBody(both).members.map((m) => m.path)).toEqual(["/c/app/web", "/c/app/api"]);
  });

  test("an agent edit sends only what changed; agent_live names the threads to stop", () => {
    const saved: AgentSettings = {
      id: "m1",
      name: "web",
      path: "/c/web",
      role: "Front end",
      model: null,
      start_commands: [],
      inherit: ["/c/CLAUDE.md"],
      brief: false,
      worktrees: false,
      remote_control: null,
      archived_at: null,
      live: [],
      observation: { state: "missing", signals_changed: true, undecided: ["/c/CLAUDE.md"], seen_before: "no", observed_at: null },
    };
    const d = draftOf(saved);
    expect(changesOf(saved, d)).toEqual({});
    expect(changesOf(saved, { ...d, role: "UI", model: " opus " })).toEqual({ role: "UI", model: "opus" });
    expect(needs(saved.observation)).toEqual({ relocate: true, decide: true, refresh: true });
    // Edit covers brief, separate copies and Remote Control too: only what changed is sent.
    expect(optionChanges(saved, optionsOf(saved))).toEqual({});
    expect(optionChanges(saved, { ...optionsOf(saved), worktrees: !saved.worktrees, remote_control: null })).toEqual({ worktrees: !saved.worktrees, ...(saved.remote_control === null ? {} : { remote_control: null }) });
    expect(liveRefusal({ threads: [{ conversation: "c1", ref: "HA-1" }], side_windows: ["dev"], starting: true })).toEqual({
      threads: [{ conversation: "c1", ref: "HA-1" }],
      side_windows: ["dev"],
      requests: 0,
      starting: true,
    });
  });
});

describe("012 Settings → Readiness and the danger zone (US6, US8)", () => {
  test("the typed word must be the page's word; counts are what the service reported; folder marks", () => {
    expect(typedMatches(" reset ", "reset")).toBe(true);
    expect(typedMatches("rese", "reset")).toBe(false);
    expect(typedMatches("", "")).toBe(false); // no word in the catalogue: never confirmed
    expect(typedMatches("e\u0301", "\u00e9")).toBe(true); // composed the same way
    expect(purgeLines({ threads: 3, agents: 1, tickets: "2", projects: 0 })).toEqual([
      { kind: "agents", count: 1 },
      { kind: "projects", count: 0 },
      { kind: "threads", count: 3 },
    ]); // a kind not reported (or not a number) is left out, never shown as 0
    expect(folderMark({ state: "present", seen_before: "yes" })).toBe("found");
    expect(folderMark({ state: "present", seen_before: "no" })).toBe("too_old");
    expect(folderMark({ state: "refused", seen_before: "yes" })).toBe("missing");
    expect(folderMark({ state: "present", seen_before: "maybe" })).toBe("unknown");
    expect(parse("/-/readiness")).toEqual({ name: "readiness" });
    expect(href({ name: "danger" })).toBe("/-/danger");
  });

  // 015 US3/US4: Server settings' rules. Ports in any digits; IPv6 in brackets; a peer that sends
  // proxy headers untrusted is flagged; blocking a trusted proxy or this page's own connection warns.
  test("server settings: listen choice, port, flags and block warnings", () => {
    expect(parse("/-/server")).toEqual({ name: "server" });
    expect(href({ name: "server" })).toBe("/-/server");
    expect(listenChoice("127.0.0.1")).toBe("local");
    expect(listenChoice(["192.0.2.5"])).toBe("chosen");
    // One saved LAN address is a choice, so editing only the port keeps it.
    expect(listenChoice("192.0.2.5")).toBe("chosen");
    expect(savedAddresses("192.0.2.5")).toEqual(["192.0.2.5"]);
    const candidates = [{ interface: "en0", address: "192.0.2.5" }, { interface: "en1", address: "198.51.100.4" }];
    expect(hostFor("chosen", ["198.51.100.4", "192.0.2.5"], candidates)).toEqual(["192.0.2.5", "198.51.100.4"]);
    expect(hostFor("private", [], candidates)).toBe("private");
    expect(parsePort("\u0668\u0664\u0662\u0660")).toBe(8420);
    expect(parsePort("70000")).toBeNull();
    expect(parsePort("80a")).toBeNull();
    expect(hostPort("2001:db8::1", 8420)).toBe("[2001:db8::1]:8420");
    const peer = { peer: "192.0.2.9", requests: 3, refused: 0, first_seen: 1, last_seen: 2, forwarded: true, claimed_host: null, claimed_proto: null, claimed_for: null, trusted: false, blocked: false, local: false, outcome: "served" };
    const you = { peer: "192.0.2.2", via_proxy: true, local: false };
    expect(peerFlags(peer, you)).toEqual(["untrusted_forwarded"]);
    const view: ServerView = { version: "0.1.0", started_at: 1762171200.5, peer_limit: 100, listen: { now: [], saved: { host: "127.0.0.1", port: 8420 }, missing: [], restart_needed: false, candidates }, access: { mode: "any", public_url: "", require_https: false }, trusted_proxies: ["192.0.2.2"], blocked: [], tickets: { lead_may_add_agents: false }, you, peers: [peer] };
    expect(blockWarning("192.0.2.2", view)).toBe("proxy");
    expect(blockWarning("192.0.2.9", view)).toBeNull();
    expect(blockWarning("192.0.2.2", { ...view, trusted_proxies: [] })).toBeNull();
    // A restart is known from the server's start time changing, never from how long it has been.
    expect(restartedSince(view.started_at, view)).toBe(false);
    expect(restartedSince(view.started_at, { ...view, started_at: view.started_at + 5 })).toBe(true);
    expect(restartedSince(null, view)).toBe(false);
  });

  test.each(LOCALES)("%s: every key the pages build at runtime exists", async (code) => {
    const inst = await i18nFor(code, code);
    const missing: string[] = [];
    const has = (key: string, count?: number) => {
      const counts = count === undefined ? [undefined] : [0, 1, 2, 3, 11, 100];
      for (const n of counts) if (!inst.exists(key, n === undefined ? {} : { count: n })) missing.push(n === undefined ? key : `${key} (count ${n})`);
    };
    for (const s of ["present", "missing", "unreadable", "refused", "unknown"]) has(`readiness.state.${s}`);
    for (const s of ["yes", "no", "unknown"]) has(`readiness.seen.${s}`);
    for (const s of ["filesystem", "claude_project_history"]) has(`readiness.from.${s}`);
    for (const a of ["purge", "reset"]) for (const k of ["title", "deletes", "keeps", "go", "working"]) has(`danger.${a}.${k}`);
    has("danger.confirm_word");
    for (const k of PURGE_KINDS) has(`danger.purge.count.${k}`, 1);
    for (const k of ["bad_password", "bad_confirm", "resetting", "reset_blocked_unknown"]) has(`errors.${k}`);
    has("errors.reset_blocked", 1);
    for (const p of ["stopping", "deleting"]) has(`reset_state.phase.${p}`);
    for (const p of ["interrupted", "finished"]) has(`reset_state.after_start.${p}`);
    // 015 Server settings.
    for (const c of LISTEN_CHOICES) for (const k of [c, `${c}_hint`]) has(`server.listen.choice.${k}`);
    for (const m of ACCESS_MODES) for (const k of [m, `${m}_hint`]) has(`server.access.mode.${k}`);
    for (const f of PEER_FLAGS) has(`server.peers.flag.${f}`);
    for (const o of PEER_OUTCOMES) has(`server.peers.result.${o}`);
    for (const c of SERVER_ERROR_CODES) has(`server.errors.${c}`);
    for (const g of ADDRESS_GROUPS) for (const k of ["title", "empty"]) has(`server.${g}.${k}`);
    expect(missing).toEqual([]);
  });
});
