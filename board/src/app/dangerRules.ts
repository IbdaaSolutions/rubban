import type { PurgeCounts, ReadinessFolder } from "../api";

// 012 US6 and US8: the rules of Settings → Readiness and the Danger zone, apart from the views so
// they are tested on their own.

/** The kinds "Delete removed records now" counts, in the order the result lists them. */
export const PURGE_KINDS = ["agents", "projects", "threads", "tickets", "attachments"] as const satisfies readonly (keyof PurgeCounts)[];

/** Whether the owner typed the word the page asked for (FR-033). Exact, after trimming the ends
 *  and composing both the same way (NFC), so a word typed on another keyboard still matches; the
 *  service compares it again with its own copy of the catalogue. */
export function typedMatches(typed: string, word: string): boolean {
  const want = word.normalize("NFC").trim();
  return want !== "" && typed.normalize("NFC").trim() === want;
}

/** What the service said it deleted, per kind, in the listed order. A kind it did not report is
 *  left out, never shown as 0 (Principle V). */
export function purgeLines(deleted: Partial<Record<string, unknown>>): { kind: (typeof PURGE_KINDS)[number]; count: number }[] {
  return PURGE_KINDS.flatMap((kind) => {
    const n = deleted[kind];
    return typeof n === "number" && Number.isFinite(n) && n >= 0 ? [{ kind, count: n }] : [];
  });
}

/** The readiness folders per project, in the service's order (each project's agents, then its
 *  lead). */
export function foldersByProject(folders: readonly ReadinessFolder[]): [string, ReadinessFolder[]][] {
  const out = new Map<string, ReadinessFolder[]>();
  for (const f of folders) out.set(f.project, [...(out.get(f.project) ?? []), f]);
  return [...out];
}

/** How a folder line is marked: "found" when the folder is there and Claude Code ran in it,
 *  "missing" when the folder is not usable, "too_old" (needs one answer) when Claude Code has not
 *  run there yet, else "unknown". The mark and the words say it; the colour only repeats it. */
export function folderMark(f: Pick<ReadinessFolder, "state" | "seen_before">): "found" | "missing" | "too_old" | "unknown" {
  if (f.state !== "present") return f.state === "missing" || f.state === "unreadable" || f.state === "refused" ? "missing" : "unknown";
  if (f.seen_before === "yes") return "found";
  return f.seen_before === "no" ? "too_old" : "unknown";
}
