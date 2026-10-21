import { useTranslation } from "react-i18next";

import type { CardData, ThreadMeta } from "../api";
import { Ltr } from "../components/Ltr";
import { duration, messageTime } from "../components/time";
import { useLive } from "./live";

// A session's facts (005 FR-019): its model and how long this conversation has run, each with
// where it comes from and since when. A value Rubban does not know is a dash with the reason.
// Context, tokens, cost, lines changed and plan usage (008), effort (FR-014: no source) and
// Compact / Restart (006) have no slot until their specs ship (SC-007).
export function StatusBar({ card, meta }: { card: CardData | null; meta: ThreadMeta | undefined }) {
  const { t, i18n } = useTranslation();
  const { serviceNow } = useLive();
  const started = meta?.started_at ? Date.parse(meta.started_at) : NaN;
  const age = Number.isNaN(started) ? null : duration((serviceNow().getTime() - started) / 1000, i18n.language);
  const modelWhy = card?.model ? t("statusbar.model_source") : t("statusbar.model_unknown");
  const ageWhy =
    meta?.started_at && age
      ? t("statusbar.conversation_source", { time: messageTime(meta.started_at, i18n.language) })
      : t("statusbar.conversation_unknown");
  return (
    <dl className="statusbar" aria-label={t("statusbar.label")}>
      <div title={modelWhy}>
        <dt>{t("statusbar.model")}</dt>
        <dd>{card?.model ? <Ltr value={card.model} /> : t("context.unknown")}</dd>
        <dd className="visually-hidden">{modelWhy}</dd>
      </div>
      <div title={ageWhy}>
        <dt>{t("statusbar.conversation")}</dt>
        <dd>{age ?? t("context.unknown")}</dd>
        <dd className="visually-hidden">{ageWhy}</dd>
      </div>
    </dl>
  );
}
