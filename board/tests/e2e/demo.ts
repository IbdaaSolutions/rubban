// Shared between playwright.config.ts and the specs: where the demo service says how to reach
// its hook socket (tests/fixtures/board_demo.py, RUBBAN_E2E_INFO).
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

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
