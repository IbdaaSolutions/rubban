// An agent's identity colour (005 FR-013): a small mark beside its name, from a fixed set of
// tokens by workspace order, the Lead its own. Decorative only: it never carries state and is
// never the only way to tell agents apart (the name is always beside it).
const IDENTITIES = 6;

export function identityVar(index: number | "lead"): string {
  return index === "lead" ? "var(--id-lead)" : `var(--id-${(Math.max(0, index) % IDENTITIES) + 1})`;
}

export function Identity({ index }: { index: number | "lead" }) {
  return <span className="identity" style={{ background: identityVar(index) }} aria-hidden="true" />;
}
