import { Fragment, type ReactNode } from "react";

// Left-to-right island inside any page direction: paths, commands, session and member names,
// numbers with units. <bdi dir="ltr"> keeps them from scrambling surrounding RTL text (XI).
export function Ltr({ value }: { value: string }) {
  return <bdi dir="ltr">{value}</bdi>;
}

// A catalogue sentence with elements in some of its places (006): a name as an LTR island inside
// "Saved by {{user}}". The sentence is the catalogue's own, whole, in the reader's word order; only
// the named values become elements. A value goes in as a marker the catalogue's isolate wraps
// (i18n.ts), and the marker, isolate and all, is replaced by its element.
const MARK = "\ue000"; // a private-use character: never in catalogue text
const SLOT = /\u2068?\ue000([A-Za-z_][A-Za-z0-9_]*)\ue000\u2069?/;

/** The marker to pass to t() for the value named ``name``. */
export function slot(name: string): string {
  return `${MARK}${name}${MARK}`;
}

/** ``text`` (from t() with slot() values) with each marker replaced by its element. */
export function withIslands(text: string, nodes: Record<string, ReactNode>): ReactNode {
  const parts = text.split(SLOT);
  if (parts.length === 1) return text;
  // split() with a capture group: text, name, text, name, …, text.
  return parts.map((part, i) => (i % 2 === 1 ? <Fragment key={i}>{nodes[part] ?? null}</Fragment> : part));
}
