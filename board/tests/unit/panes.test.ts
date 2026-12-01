import { describe, expect, test } from "vitest";

import { clampRatio, closeLeaf, leaves, MAX_PANES, type PaneNode, prune, readTree, rects, sameTarget, SELF, setRatio, setTarget, splitLeaf } from "../../src/app/splitPanes";

const thread = (name: string) => ({ t: "thread" as const, thread: name, ticket: null });

describe("terminal panes (016)", () => {
  test("split, close and resize keep one open session, no twin, at most six, and a usable size", () => {
    let tree: PaneNode = SELF;
    tree = splitLeaf(tree, SELF.id, "row", thread("api"));
    tree = splitLeaf(tree, SELF.id, "column", { t: "thread", thread: "api", ticket: "t-1" });
    expect(leaves(tree).map((l) => l.target)).toEqual([{ t: "self" }, { t: "thread", thread: "api", ticket: "t-1" }, thread("api")]);
    expect(splitLeaf(tree, SELF.id, "row", thread("api"))).toBe(tree); // already shown
    for (const name of ["a", "b", "c", "d"]) tree = splitLeaf(tree, leaves(tree).at(-1)?.id ?? "", "row", thread(name));
    expect(leaves(tree)).toHaveLength(MAX_PANES);
    expect(new Set(leaves(tree).map((l) => l.id)).size).toBe(MAX_PANES);

    expect(closeLeaf(tree, SELF.id)).toBe(tree); // the open session's own pane stays
    for (const leaf of leaves(tree).slice(1)) tree = closeLeaf(tree, leaf.id);
    expect(tree).toEqual(SELF);

    tree = splitLeaf(SELF, SELF.id, "row", thread("api"));
    const id = tree.kind === "split" ? tree.id : "";
    expect(clampRatio(0.01)).toBe(0.1);
    expect(clampRatio(Number.NaN)).toBe(0.5);
    const moved = setRatio(tree, id, 0.99);
    expect(moved.kind === "split" && moved.ratio).toBe(0.9);
    const placed = rects(setRatio(tree, id, 0.25));
    expect(placed.leaves.get(SELF.id)).toEqual({ x: 0, y: 0, w: 0.25, h: 1 });
    expect(placed.leaves.get(leaves(tree)[1]?.id ?? "")).toEqual({ x: 0.25, y: 0, w: 0.75, h: 1 });

    // A pane unseen while its session is the open one survives a close of another, done on what is
    // stored by the shown pane's id (TerminalPanes.tsx).
    let stored: PaneNode = SELF;
    for (const name of ["api", "web"]) stored = splitLeaf(stored, leaves(stored).at(-1)?.id ?? "", "row", thread(name));
    const shown = prune(stored, (l) => l.target.t !== "thread" || l.target.thread !== "api");
    const web = leaves(shown).find((l) => l.target.t === "thread" && l.target.thread === "web")?.id ?? "";
    stored = closeLeaf(stored, web);
    expect(leaves(stored).map((l) => l.target)).toEqual([{ t: "self" }, thread("api")]);
  });

  test("what was stored reads back: 016's old list in its old places, today's tree as written, anything else as one pane", () => {
    const three = readTree(["room", "api", "web"]);
    const at = rects(three).leaves;
    expect(leaves(three).map((l) => l.target)).toEqual([{ t: "self" }, thread("room"), thread("api"), thread("web")]);
    expect(at.get(SELF.id)).toEqual({ x: 0, y: 0, w: 0.5, h: 0.5 });
    expect(rects(readTree(["api"])).leaves.get(SELF.id)).toEqual({ x: 0, y: 0, w: 0.5, h: 1 });
    expect(leaves(readTree(["api", "api"])).map((l) => l.target)).toEqual([{ t: "self" }, thread("api")]); // no twin
    // A repeated id gets a fresh one, so no two panes share a key.
    const leaf = (id: string, name: string) => ({ kind: "leaf", id, target: thread(name) });
    const twice = readTree({ kind: "split", id: "x", dir: "row", ratio: 0.5, a: SELF, b: { kind: "split", id: "x", dir: "column", ratio: 0.5, a: leaf("y", "api"), b: leaf("y", "web") } });
    const ids: string[] = [];
    const walk = (n: PaneNode): void => {
      ids.push(n.id);
      if (n.kind === "split") [n.a, n.b].forEach(walk);
    };
    walk(twice);
    expect(leaves(twice)).toHaveLength(3);
    expect(new Set(ids).size).toBe(ids.length);

    const now = splitLeaf(SELF, SELF.id, "column", { t: "shell", member: "api" });
    expect(readTree(JSON.parse(JSON.stringify(now)))).toEqual(now);
    expect(readTree({ kind: "leaf", id: "x", target: thread("api") })).toEqual(SELF); // no open session
    expect(readTree("nonsense")).toEqual(SELF);
    expect(readTree(null)).toEqual(SELF);
  });

  test("plain shells: several in one folder, known by their card once given, and read back as stored", () => {
    const term = (member: string | null, card: string | null) => ({ t: "term" as const, member, card });
    let tree = splitLeaf(SELF, SELF.id, "row", term(null, null));
    tree = splitLeaf(tree, SELF.id, "column", term(null, null)); // a second shell in the same folder
    expect(leaves(tree)).toHaveLength(3);
    const second = leaves(tree)[1]?.id ?? "";
    tree = setTarget(tree, second, term(null, "c-1"));
    expect(splitLeaf(tree, SELF.id, "row", term("api", "c-1"))).toBe(tree); // the same running shell
    expect(sameTarget(term("api", "c-2"), term("api", "c-3"))).toBe(false);
    expect(readTree(JSON.parse(JSON.stringify(tree)))).toEqual(tree);
    const bad = { kind: "split", id: "s", dir: "row", ratio: 0.5, a: SELF, b: { kind: "leaf", id: "x", target: { t: "term", member: 3, card: null } } };
    expect(readTree(bad)).toEqual(SELF);
  });
});
