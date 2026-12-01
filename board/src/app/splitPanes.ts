import { useSyncExternalStore } from "react";

// 016: the terminal area as panes, Herdr's way: a binary tree whose leaves are terminals and whose
// splits put two children side by side or one above the other, at a ratio. Per user, project and
// device (this browser's storage, in try/catch). A pane is only a place: each terminal is its
// session's own, and closing a pane leaves the session running (VI). The open session's own
// terminal is always one leaf ("self") and cannot be closed.

export const MAX_PANES = 6;
/** No pane narrower or shorter than this share of its split, whatever the pixels say. */
export const MIN_RATIO = 0.1;

/** What a pane shows. A thread outside any conversation is the lead's room or a member (live.tsx
 *  cardFor); with a ticket it is that agent's launch in that conversation only (tickets.ts
 *  ticketCard). A shell is the owner's partner shell in a member's folder (WorkbenchPanes.tsx), one
 *  per member, opened on a press (stored layouts from before plain shells). A term is a plain shell
 *  of the owner's own, opened at once by a split, in a member's folder or (member null) the lead's;
 *  several may share a folder, so it is known by its card (null until the service gives one). */
export type PaneTarget =
  | { t: "self" }
  | { t: "thread"; thread: string; ticket: string | null }
  | { t: "shell"; member: string }
  | { t: "term"; member: string | null; card: string | null };

export interface PaneLeaf {
  kind: "leaf";
  id: string;
  target: PaneTarget;
}

export interface PaneSplit {
  kind: "split";
  id: string;
  /** "row": side by side (a first, at the inline start); "column": a above b. */
  dir: "row" | "column";
  ratio: number; // a's share, 0..1
  a: PaneNode;
  b: PaneNode;
}

export type PaneNode = PaneLeaf | PaneSplit;

export const SELF: PaneLeaf = { kind: "leaf", id: "self", target: { t: "self" } };

// --- pure operations -------------------------------------------------------------------------------

export function leaves(node: PaneNode): PaneLeaf[] {
  return node.kind === "leaf" ? [node] : [...leaves(node.a), ...leaves(node.b)];
}

export const sameTarget = (x: PaneTarget, y: PaneTarget): boolean =>
  x.t === y.t &&
  (x.t === "self" ||
    (x.t === "thread" && y.t === "thread" && x.thread === y.thread && x.ticket === y.ticket) ||
    (x.t === "shell" && y.t === "shell" && x.member === y.member) ||
    // Two shells in one folder are two panes: only the same running shell is the same target.
    (x.t === "term" && y.t === "term" && x.card !== null && x.card === y.card));

function newId(node: PaneNode): string {
  const used = new Set<string>();
  const walk = (n: PaneNode) => {
    used.add(n.id);
    if (n.kind === "split") {
      walk(n.a);
      walk(n.b);
    }
  };
  walk(node);
  let i = used.size;
  while (used.has(`p${i}`) || used.has(`p${i}l`)) i++;
  return `p${i}`;
}

export const clampRatio = (ratio: number, min = MIN_RATIO): number => {
  const low = Math.min(0.5, Math.max(MIN_RATIO, min));
  return Number.isFinite(ratio) ? Math.min(1 - low, Math.max(low, ratio)) : 0.5;
};

function map(node: PaneNode, fn: (n: PaneNode) => PaneNode | null): PaneNode | null {
  const own = fn(node);
  if (own !== node) return own;
  if (node.kind === "leaf") return node;
  const a = map(node.a, fn);
  const b = map(node.b, fn);
  if (a === null) return b;
  if (b === null) return a;
  return a === node.a && b === node.b ? node : { ...node, a, b };
}

/** ``leafId`` split in two: it stays first (start or top), the new pane second. Unchanged when the
 *  area is full, the leaf is unknown or the target is already shown. */
export function splitLeaf(tree: PaneNode, leafId: string, dir: PaneSplit["dir"], target: PaneTarget): PaneNode {
  const all = leaves(tree);
  if (all.length >= MAX_PANES || target.t === "self" || all.some((l) => sameTarget(l.target, target))) return tree;
  const id = newId(tree);
  const fresh: PaneLeaf = { kind: "leaf", id: `${id}l`, target };
  return (
    map(tree, (n) => (n.kind === "leaf" && n.id === leafId ? { kind: "split", id, dir, ratio: 0.5, a: n, b: fresh } : n)) ?? tree
  );
}

/** ``leafId`` gone, its sibling taking its split's place. The open session's own pane stays. */
export function closeLeaf(tree: PaneNode, leafId: string): PaneNode {
  if (leafId === SELF.id) return tree;
  return map(tree, (n) => (n.kind === "leaf" && n.id === leafId ? null : n)) ?? SELF;
}

/** ``leafId`` showing ``target`` instead (a plain shell's card once given, or a fresh one). */
export function setTarget(tree: PaneNode, leafId: string, target: PaneTarget): PaneNode {
  if (leafId === SELF.id || target.t === "self") return tree;
  return map(tree, (n) => (n.kind === "leaf" && n.id === leafId ? { ...n, target } : n)) ?? tree;
}

export function setRatio(tree: PaneNode, splitId: string, ratio: number, min = MIN_RATIO): PaneNode {
  return map(tree, (n) => (n.kind === "split" && n.id === splitId ? { ...n, ratio: clampRatio(ratio, min) } : n)) ?? tree;
}

/** Leaves shown at once along ``dir``: how many minimum widths (or heights) a node needs. */
export function span(node: PaneNode, dir: PaneSplit["dir"]): number {
  if (node.kind === "leaf") return 1;
  return node.dir === dir ? span(node.a, dir) + span(node.b, dir) : Math.max(span(node.a, dir), span(node.b, dir));
}

/** The tree with only the leaves ``keep`` accepts (self always), for showing; what is stored keeps
 *  them all, so a pane hidden while its session is the open one comes back when it is not. */
export function prune(tree: PaneNode, keep: (leaf: PaneLeaf) => boolean): PaneNode {
  return map(tree, (n) => (n.kind === "leaf" && n.target.t !== "self" && !keep(n) ? null : n)) ?? SELF;
}

export interface PaneRect {
  x: number; // from the inline start, 0..1
  y: number; // from the top, 0..1
  w: number;
  h: number;
}

/** Where each leaf and each split lies in the area, as shares of it. */
export function rects(tree: PaneNode): { leaves: Map<string, PaneRect>; splits: { split: PaneSplit; rect: PaneRect }[] } {
  const out = new Map<string, PaneRect>();
  const splits: { split: PaneSplit; rect: PaneRect }[] = [];
  const walk = (n: PaneNode, r: PaneRect) => {
    if (n.kind === "leaf") {
      out.set(n.id, r);
      return;
    }
    splits.push({ split: n, rect: r });
    if (n.dir === "row") {
      walk(n.a, { ...r, w: r.w * n.ratio });
      walk(n.b, { ...r, x: r.x + r.w * n.ratio, w: r.w * (1 - n.ratio) });
    } else {
      walk(n.a, { ...r, h: r.h * n.ratio });
      walk(n.b, { ...r, y: r.y + r.h * n.ratio, h: r.h * (1 - n.ratio) });
    }
  };
  walk(tree, { x: 0, y: 0, w: 1, h: 1 });
  return { leaves: out, splits };
}

// --- what is stored ------------------------------------------------------------------------------

function parseTarget(v: unknown): PaneTarget | null {
  if (typeof v !== "object" || v === null) return null;
  const o = v as Record<string, unknown>;
  if (o.t === "self") return { t: "self" };
  if (o.t === "thread" && typeof o.thread === "string")
    return { t: "thread", thread: o.thread, ticket: typeof o.ticket === "string" ? o.ticket : null };
  if (o.t === "shell" && typeof o.member === "string") return { t: "shell", member: o.member };
  if (o.t === "term" && (typeof o.member === "string" || o.member === null) && (typeof o.card === "string" || o.card === null))
    return { t: "term", member: o.member, card: o.card };
  return null;
}

function parseNode(v: unknown, depth: number): PaneNode | null {
  if (depth > MAX_PANES || typeof v !== "object" || v === null) return null;
  const o = v as Record<string, unknown>;
  if (typeof o.id !== "string") return null;
  if (o.kind === "leaf") {
    const target = parseTarget(o.target);
    return target ? { kind: "leaf", id: target.t === "self" ? SELF.id : o.id, target } : null;
  }
  if (o.kind === "split" && (o.dir === "row" || o.dir === "column") && typeof o.ratio === "number") {
    const a = parseNode(o.a, depth + 1);
    const b = parseNode(o.b, depth + 1);
    if (!a || !b) return a ?? b;
    return { kind: "split", id: o.id, dir: o.dir, ratio: clampRatio(o.ratio), a, b };
  }
  return null;
}

/** A tree as one may keep it: exactly one self leaf (else the open session alone), at most
 *  MAX_PANES leaves, no target twice, and every id once (a repeated id gets a fresh one). */
function tidy(tree: PaneNode): PaneNode {
  if (leaves(tree).filter((l) => l.target.t === "self").length !== 1) return SELF;
  const seen: PaneLeaf[] = [];
  const kept = prune(tree, (l) => {
    const ok = seen.length < MAX_PANES - 1 && !seen.some((s) => sameTarget(s.target, l.target));
    if (ok) seen.push(l);
    return ok;
  });
  const used = new Set<string>([SELF.id]);
  const all: string[] = [];
  const collect = (n: PaneNode) => {
    all.push(n.id);
    if (n.kind === "split") {
      collect(n.a);
      collect(n.b);
    }
  };
  collect(kept);
  let next = 0;
  const fresh = (suffix: string) => {
    while (all.includes(`r${next}`) || all.includes(`r${next}l`) || used.has(`r${next}${suffix}`)) next++;
    return `r${next++}${suffix}`;
  };
  const reId = (n: PaneNode): PaneNode => {
    if (n.kind === "leaf") {
      if (n.target.t === "self") return n;
      const id = used.has(n.id) ? fresh("l") : n.id;
      used.add(id);
      return id === n.id ? n : { ...n, id };
    }
    const id = used.has(n.id) ? fresh("") : n.id;
    used.add(id);
    const a = reId(n.a);
    const b = reId(n.b);
    return id === n.id && a === n.a && b === n.b ? n : { ...n, id, a, b };
  };
  return reId(kept);
}

/** A stored value as a tree: today's form, or 016's first form (a list of up to three thread names
 *  shown beside the open one, laid out by count) in the same places. Anything else: the open
 *  session alone. Either way through tidy(). */
export function readTree(saved: unknown): PaneNode {
  if (Array.isArray(saved)) {
    const names = saved.filter((x): x is string => typeof x === "string").slice(0, 3);
    const leaf = (i: number): PaneLeaf => ({ kind: "leaf", id: `m${i}`, target: { t: "thread", thread: names[i] ?? "", ticket: null } });
    const row = (id: string, a: PaneNode, b: PaneNode): PaneSplit => ({ kind: "split", id, dir: "row", ratio: 0.5, a, b });
    const column = (a: PaneNode, b: PaneNode): PaneSplit => ({ kind: "split", id: "s0", dir: "column", ratio: 0.5, a, b });
    if (names.length === 1) return tidy(row("s0", SELF, leaf(0)));
    if (names.length === 2) return tidy(column(SELF, row("s1", leaf(0), leaf(1))));
    if (names.length === 3) return tidy(column(row("s1", SELF, leaf(0)), row("s2", leaf(1), leaf(2))));
    return SELF;
  }
  const tree = parseNode(saved, 0);
  return tree ? tidy(tree) : SELF;
}

// Per signed-in user and project, as lastTicketKey (tickets.ts): a second person on this browser
// never gets the first one's panes. The first form was per project only: taken over once.
const KEY = (user: string, project: string) => `rubban.panes.${user}.${project}`;
const OLD_KEY = (project: string) => `rubban.split.${project}`;
const memory = new Map<string, PaneNode>();
const listeners = new Set<() => void>();
const notifyAll = () => listeners.forEach((notify) => notify());

// Another tab changed a layout: read it again from storage.
let watching = false;
function watchOtherTabs(): void {
  if (watching || typeof window === "undefined") return;
  watching = true;
  window.addEventListener("storage", (e) => {
    if (e.key === null) memory.clear();
    else if (memory.has(e.key)) memory.delete(e.key);
    else return;
    notifyAll();
  });
}

function read(user: string, project: string): PaneNode {
  const key = KEY(user, project);
  const held = memory.get(key);
  if (held) return held;
  let tree: PaneNode = SELF;
  try {
    const now = window.localStorage.getItem(key);
    const old = now === null ? window.localStorage.getItem(OLD_KEY(project)) : null;
    tree = readTree(JSON.parse(now ?? old ?? "null"));
    if (old !== null) {
      window.localStorage.setItem(key, JSON.stringify(tree));
      window.localStorage.removeItem(OLD_KEY(project));
    }
  } catch {
    // storage may be off, or the value not ours: the open session alone
  }
  memory.set(key, tree);
  return tree;
}

export function writeTree(user: string, project: string, tree: PaneNode): void {
  if (read(user, project) === tree) return;
  const key = KEY(user, project);
  memory.set(key, tree);
  try {
    window.localStorage.setItem(key, JSON.stringify(tree));
  } catch {
    // not remembered on this device; it still applies now
  }
  notifyAll();
}

export function usePaneTree(user: string, project: string | null): PaneNode {
  return useSyncExternalStore(
    (notify) => {
      watchOtherTabs();
      listeners.add(notify);
      return () => listeners.delete(notify);
    },
    () => (project ? read(user, project) : SELF),
  );
}

export function changeTree(user: string, project: string, change: (tree: PaneNode) => PaneNode): void {
  writeTree(user, project, change(read(user, project)));
}
