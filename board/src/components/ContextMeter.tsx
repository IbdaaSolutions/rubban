import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";

import type { CardData, CardUsage, UsageMissing } from "../api";
import { useLive } from "../app/live";
import { Ltr, slot, withIslands } from "./Ltr";
import { messageTime, relativeAge } from "./time";
import { countText, FIELD_MISSING_KEY, fieldMissing, linesText, missingKey, moneyText, percentText, tokensText } from "./usage";

// A session's usage facts (008 contracts/board-ui.md): Claude Code's own figures from its
// status-line input, each with its source and age (Constitution V). Unknown is "—" with the
// reason, never 0. A stale sample (research U8a) is drawn in the soft ink and says "as of {{time}}"
// in words, so staleness is never colour alone (XII). Numbers with units are LTR islands (XI).

/** The sample's age now, on the service clock: its age when the card was sent plus since then. */
export function useUsageAge(usage: CardUsage | null | undefined): string | null {
  const { i18n } = useTranslation();
  const { elapsed } = useLive();
  if (!usage || usage.age_seconds === null) return null;
  return relativeAge(usage.age_seconds + elapsed(), i18n.language);
}

/** "61% · 122K of 200K" (or "61%" alone without the window size); null when the share is unknown. */
export function contextText(
  t: (key: string, options?: Record<string, unknown>) => string,
  usage: CardUsage | null | undefined,
  locale: string,
): string | null {
  if (!usage || usage.context_pct === null) return null;
  const pct = percentText(usage.context_pct, locale);
  if (usage.context_tokens === null || usage.context_size === null) return pct;
  return t("usage.context_value", { pct, used: tokensText(usage.context_tokens, locale), size: tokensText(usage.context_size, locale) });
}

/** The same as an element: the catalogue's sentence in the page direction, with only its numbers
 * as LTR islands (XI), so an RTL reader keeps the catalogue's word order ("used of size"). */
export function contextNode(
  t: (key: string, options?: Record<string, unknown>) => string,
  usage: CardUsage | null | undefined,
  locale: string,
): ReactNode {
  if (!usage || usage.context_pct === null) return null;
  const pct = percentText(usage.context_pct, locale);
  if (usage.context_tokens === null || usage.context_size === null) return <Ltr value={pct} />;
  return withIslands(t("usage.context_value", { pct: slot("pct"), used: slot("used"), size: slot("size") }), {
    pct: <Ltr value={pct} />,
    used: <Ltr value={tokensText(usage.context_tokens, locale)} />,
    size: <Ltr value={tokensText(usage.context_size, locale)} />,
  });
}

/** Claude Code's cost estimate ("≈ $3.12"): the catalogue's words in the page direction, the
 * amount an LTR island; null (not shown, or not reported) is "—". */
export function Cost({ usd }: { usd: number | null }) {
  const { t, i18n } = useTranslation();
  if (usd === null) return <>{t("context.unknown")}</>;
  return <>{withIslands(t("usage.cost_value", { amount: slot("amount") }), { amount: <Ltr value={moneyText(usd, i18n.language)} /> })}</>;
}

/** The context meter: a bar with its % as text beside it (never colour alone). `labelled` adds the
 * word "Context" (the tile); the status bar has it as its term. Unknown: "—" with the reason. */
export function ContextMeter({
  usage,
  missing,
  labelled = false,
  compact = false,
}: {
  usage: CardUsage | null | undefined;
  missing: UsageMissing | null | undefined;
  labelled?: boolean;
  compact?: boolean;
}) {
  const { t, i18n } = useTranslation();
  const age = useUsageAge(usage);
  const pct = usage?.context_pct ?? null;
  if (pct === null) {
    const why = t(fieldMissing(usage, missing, null) ?? FIELD_MISSING_KEY);
    return (
      <span className="ctx ctx-unknown" title={why}>
        {labelled && <span className="ctx-label">{t("usage.context")}</span>}
        <span>{t("context.unknown")}</span>
        <span className="visually-hidden">{why}</span>
      </span>
    );
  }
  const full = contextText(t, usage, i18n.language) ?? "";
  const shown = compact ? <Ltr value={percentText(pct, i18n.language)} /> : contextNode(t, usage, i18n.language);
  const source = age ? t("usage.source", { age }) : t("usage.source_no_age");
  const stale = usage?.stale === true;
  return (
    <span className={`ctx${stale ? " is-stale" : ""}`} title={source}>
      {labelled && <span className="ctx-label">{t("usage.context")}</span>}
      <span
        className="ctx-meter"
        role="meter"
        aria-label={t("usage.context")}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct}
        aria-valuetext={full}
      >
        <span className="ctx-fill" style={{ inlineSize: `${Math.max(0, Math.min(100, pct))}%` }} />
      </span>
      <span className="ctx-text" aria-hidden="true">
        {shown}
      </span>
      {stale && usage && <span className="ctx-asof">{t("usage.as_of", { time: messageTime(usage.at, i18n.language) })}</span>}
      <span className="visually-hidden">{source}</span>
    </span>
  );
}

/** One fact of the status bar's list: its term, its value and why (its source and age, or why it
 * is unknown): for assistive tech and the pointer, or on screen where ``shown`` (the phone's
 * status sheet, 010 FR-006, where no pointer can hover). */
export function Fact({ term, why, stale, shown = false, children }: { term: string; why: string; stale: boolean; shown?: boolean; children: ReactNode }) {
  return (
    <div title={shown ? undefined : why} className={stale ? "is-stale" : undefined}>
      <dt>{term}</dt>
      <dd>{children}</dd>
      <dd className={shown ? "fact-why" : "visually-hidden"}>{why}</dd>
    </div>
  );
}

/** The status bar's usage facts (008 US1, US3): effort, context with its meter, lines changed, and
 * cost where the project shows it (card.cost_shown). For a running session only. */
export function UsageFacts({ card, shown = false }: { card: CardData; /** Each source on screen. */ shown?: boolean }) {
  const { t, i18n } = useTranslation();
  const usage = card.usage ?? null;
  const missing = card.usage_missing ?? null;
  const age = useUsageAge(usage);
  const locale = i18n.language;
  const source = age ? t("usage.source", { age }) : t("usage.source_no_age");
  const stale = usage?.stale === true;
  const dash = t("context.unknown");
  const whyOf = (value: unknown, known: string) => {
    const key = fieldMissing(usage, missing, value);
    return key === null ? known : t(key);
  };

  const effort = card.effort ?? usage?.effort ?? null;
  const ctx = contextText(t, usage, locale);
  const added = usage?.lines_added ?? null;
  const removed = usage?.lines_removed ?? null;
  const lines = added !== null && removed !== null ? linesText(added, removed, locale) : null;
  const cost = usage?.cost_usd ?? null;
  return (
    <>
      <Fact term={t("usage.effort")} why={whyOf(effort, source)} stale={stale} shown={shown}>
        {effort ? <Ltr value={effort} /> : dash}
      </Fact>
      <Fact term={t("usage.context")} why={whyOf(ctx, t("usage.context_title", { source }))} stale={stale} shown={shown}>
        {ctx ? <ContextMeter usage={usage} missing={missing} /> : dash}
      </Fact>
      <Fact term={t("usage.lines")} why={whyOf(lines, t("usage.lines_title", { source }))} stale={stale} shown={shown}>
        {lines ? (
          <span className="usage-lines">
            <span aria-hidden="true">
              <Ltr value={lines.added} /> <Ltr value={lines.removed} />
            </span>
            <span className="visually-hidden">
              {t("usage.lines_sr", { added: countText(added ?? 0, locale), removed: countText(removed ?? 0, locale) })}
            </span>
          </span>
        ) : (
          dash
        )}
      </Fact>
      {/* Only where the project shows cost: then a cost Claude Code did not report is "—" with
          why, never hidden and never 0. */}
      {card.cost_shown === true && (
        <Fact term={t("usage.estimate")} why={whyOf(cost, t("usage.cost_title", { source }))} stale={stale} shown={shown}>
          <Cost usd={cost} />
        </Fact>
      )}
      {stale && usage && (
        <div className="is-stale">
          <dt className="visually-hidden">{t("usage.stale_term")}</dt>
          <dd>{t("usage.as_of", { time: messageTime(usage.at, locale) })}</dd>
        </div>
      )}
      {!usage && (
        <div className="statusbar-missing">
          <dt className="visually-hidden">{t("usage.why_unknown")}</dt>
          <dd>{t(missingKey(missing))}</dd>
        </div>
      )}
    </>
  );
}
