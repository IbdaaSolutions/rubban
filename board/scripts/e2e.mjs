// The end-to-end suite, one Playwright run per screen size, all at once. Each run starts its own
// demo service on its own port (RUBBAN_E2E_PORT: its own state folder, tmux servers and hook
// socket), so nothing is shared, and each size's specs keep their order on their own demo (the
// specs that change its state, zz-actions, last). Splitting a size further (Playwright shards)
// was measured to make zz-actions depend on which specs ran before it, so it is not done.
// Arguments go to every run (a spec file, -g; --project picks sizes). Exit status: 0 only when
// every run passed and ran at least one test.
import { spawn } from "node:child_process";
import { readFileSync } from "node:fs";

const BASE_PORT = Number(process.env.RUBBAN_E2E_BASE_PORT ?? 8450);
const config = readFileSync(new URL("../playwright.config.ts", import.meta.url), "utf-8");
const all = [...config.matchAll(/\{ name: "([\w-]+)"/g)].map((m) => m[1]);
const args = process.argv.slice(2);
const picked = args.flatMap((a, i) => (a === "--project" ? [args[i + 1]] : a.startsWith("--project=") ? [a.slice(10)] : []));
const rest = args.filter((a, i) => !(a === "--project" || a.startsWith("--project=") || args[i - 1] === "--project"));
const projects = picked.length ? all.filter((p) => picked.includes(p)) : all;
if (projects.length === 0) {
  console.error(`e2e: no project to run (known: ${all.join(", ")})`);
  process.exit(2);
}

const started = Date.now();
const runs = projects.map(
  (project, i) =>
    new Promise((done) => {
      const child = spawn("npx", ["playwright", "test", `--project=${project}`, "--reporter=line", ...rest], {
        env: { ...process.env, RUBBAN_E2E_PORT: String(BASE_PORT + i) },
        stdio: ["ignore", "pipe", "pipe"],
      });
      let out = "";
      const keep = (chunk) => {
        out += chunk;
        for (const line of String(chunk).split("\n")) if (line.trim()) process.stdout.write(`[${project}] ${line}\n`);
      };
      child.stdout.on("data", keep);
      child.stderr.on("data", keep);
      child.on("close", (code) => {
        const count = (word) => Number(new RegExp(`(\\d+) ${word}`).exec(out)?.[1] ?? 0);
        done({ project, code, passed: count("passed"), failed: count("failed"), flaky: count("flaky"), skipped: count("skipped") });
      });
    }),
);

const results = await Promise.all(runs);
let ok = true;
console.log(`\ne2e: ${projects.length} runs in ${Math.round((Date.now() - started) / 1000)} s`);
for (const r of results) {
  const empty = r.passed + r.failed + r.flaky === 0;
  if (r.code !== 0 || empty) ok = false;
  console.log(`  ${r.code === 0 && !empty ? "ok  " : "FAIL"} ${r.project.padEnd(10)} ${r.passed} passed, ${r.failed} failed, ${r.flaky} flaky, ${r.skipped} skipped${empty ? " (ran nothing)" : ""}`);
}
const sum = (k) => results.reduce((n, r) => n + r[k], 0);
console.log(`  total      ${sum("passed")} passed, ${sum("failed")} failed, ${sum("flaky")} flaky, ${sum("skipped")} skipped`);
process.exit(ok ? 0 : 1);
