// Shared between playwright.config.ts and the specs: where the demo service says how to reach
// its hook socket (tests/fixtures/board_demo.py, RUBBAN_E2E_INFO).
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

export const PORT = 8432;
// Per port, so two test runs at once never send hook events to each other's demo service.
export const E2E_INFO = join(tmpdir(), `rubban-e2e-info-${PORT}.json`);
export const PYTHON = process.env.RUBBAN_PYTHON ?? "uv run python";
const REPO = fileURLToPath(new URL("../../..", import.meta.url));

/** Send one hook event through the real rub-hook forwarder, as Claude Code would. */
export function hook(member: string, payload: Record<string, unknown>): void {
  const { socket, spool } = JSON.parse(readFileSync(E2E_INFO, "utf-8")) as { socket: string; spool: string };
  const [cmd, ...pre] = PYTHON.split(" ");
  execFileSync(
    cmd,
    [...pre, "-m", "rubban.hookfwd", "--ws", "harbour", "--member", member, "--socket", socket, "--spool", spool],
    { cwd: REPO, input: JSON.stringify({ session_id: `demo-${member}`, ...payload }) },
  );
}
